import ctypes
import struct
import sys
import time
from pathlib import Path
import numpy as np
import sdl2
from unicorn.unicorn import Uc
from unicorn import UC_ARCH_M68K, UC_MODE_BIG_ENDIAN, UC_HOOK_MEM_READ,UC_HOOK_MEM_WRITE, UC_HOOK_INTR, UC_HOOK_MEM_UNMAPPED, UC_PROT_ALL
from unicorn.m68k_const import UC_M68K_REG_A7, UC_M68K_REG_PC, UC_M68K_REG_SR


from unicorn.m68k_const import (
    UC_M68K_REG_D0, UC_M68K_REG_D1, UC_M68K_REG_D2, UC_M68K_REG_D3,
    UC_M68K_REG_D4, UC_M68K_REG_D5, UC_M68K_REG_D6, UC_M68K_REG_D7,
    UC_M68K_REG_A0, UC_M68K_REG_A1, UC_M68K_REG_A2, UC_M68K_REG_A3,
    UC_M68K_REG_A4, UC_M68K_REG_A5, UC_M68K_REG_A6, UC_M68K_REG_A7,
    UC_M68K_REG_PC, UC_M68K_REG_SR,
)

M68K_REGS_16 = (
    UC_M68K_REG_D0, UC_M68K_REG_D1, UC_M68K_REG_D2, UC_M68K_REG_D3,
    UC_M68K_REG_D4, UC_M68K_REG_D5, UC_M68K_REG_D6, UC_M68K_REG_D7,
    UC_M68K_REG_A0, UC_M68K_REG_A1, UC_M68K_REG_A2, UC_M68K_REG_A3,
    UC_M68K_REG_A4, UC_M68K_REG_A5, UC_M68K_REG_A6, UC_M68K_REG_A7,
)

from .bus import GenesisBus, MemoryRegion
from .vdp import VDPDevice


class RAMDevice:
    def __init__(self, size: int = 0x10000) -> None:
        self.mem = bytearray(size)

    def read8(self, offset: int) -> int:
        return self.mem[offset & 0xFFFF]

    def write8(self, offset: int, value: int) -> None:
        self.mem[offset & 0xFFFF] = value & 0xFF

    def read16(self, offset: int) -> int:
        o = offset & 0xFFFF
        return (self.mem[o] << 8) | self.mem[(o + 1) & 0xFFFF]

    def write16(self, offset: int, value: int) -> None:
        o = offset & 0xFFFF
        self.mem[o] = (value >> 8) & 0xFF
        self.mem[(o + 1) & 0xFFFF] = value & 0xFF

class StubDevice:
    """Handles Z80 RAM, Z80 Bus Request ($A11100), TMSS ($A14000), and Joypad/Version I/O ($A10001)."""
    def __init__(self, default_val: int = 0x00) -> None:
        self.default_val = default_val
        self.mem = bytearray(0x10000)

    def read8(self, offset: int) -> int:
        offset &= 0xFFFF
        if offset == 0x01:  # $A10001 Version register (NTSC USA, no TMSS lock)
            return 0xA0
        if offset in (0x03, 0x05, 0x07):  # Controller data ports (no buttons pressed)
            return 0x7F
        if offset in (0x0100, 0x1100):  # $A11100 Z80 Bus Request status (0 = bus granted to 68K!)
            return 0x00
        return self.mem[offset]

    def write8(self, offset: int, value: int) -> None:
        offset &= 0xFFFF
        if offset in (0x0100, 0x1100):  # Z80 Bus Request latch (always granted immediately)
            self.mem[offset] = 0x00
            return
        self.mem[offset] = value & 0xFF
        

    def read16(self, offset: int) -> int:
        return (self.read8(offset) << 8) | self.read8(offset + 1)

    def write16(self, offset: int, value: int) -> None:
        self.write8(offset, (value >> 8) & 0xFF)
        self.write8(offset + 1, value & 0xFF)


class ROMDevice(StubDevice):
    def __init__(self, rom_bytes: bytes) -> None:
        super().__init__()
        self.rom = rom_bytes

    def read8(self, offset: int) -> int:
        return self.rom[offset] if offset < len(self.rom) else 0xFF


def dispatch_m68k_vector(uc: Uc, bus: GenesisBus, vector_num: int, new_mask: int | None = None) -> None:
    """Pushes SR & PC onto the 68000 stack and jumps to vector_num * 4."""
    sr = int(uc.reg_read(UC_M68K_REG_SR))
    pc = int(uc.reg_read(UC_M68K_REG_PC)) & 0x00FFFFFF
    sp = (int(uc.reg_read(UC_M68K_REG_A7)) - 6) & 0xFFFFFFFF
    sp_24 = sp & 0x00FFFFFF
    uc.reg_write(UC_M68K_REG_A7, sp)

    # Push 16-bit SR at SP and 32-bit PC at SP+2 (mirrors to Work RAM)
    frame_bytes = struct.pack(">HI", sr & 0xFFFF, pc)
    uc.mem_write(sp_24, frame_bytes)
    if sp != sp_24:
        uc.mem_write(sp, frame_bytes)  # Sync 0xFFFFxxxx mirror for RTE

    bus.write16(sp_24, sr & 0xFFFF)
    bus.write16((sp_24 + 2) & 0x00FFFFFF, (pc >> 16) & 0xFFFF)
    bus.write16((sp_24 + 4) & 0x00FFFFFF, pc & 0xFFFF)

    # Enter Supervisor mode (bit 13), optionally update interrupt mask
    updated_sr = sr | 0x2000
    if new_mask is not None:
        updated_sr = (updated_sr & ~0x0700) | ((new_mask & 0x07) << 8)
    uc.reg_write(UC_M68K_REG_SR, updated_sr)

    vec_addr = (vector_num & 0xFF) * 4
    handler_pc = ((bus.read16(vec_addr) << 16) | bus.read16(vec_addr + 2)) & 0x00FFFFFF
    uc.reg_write(UC_M68K_REG_PC, handler_pc)

def hook_cpu_exception(uc: Uc, intno: int, user_data: GenesisBus) -> None:
    fault_pc = int(uc.reg_read(UC_M68K_REG_PC)) & 0xFFFFFF

    if intno == 4:
        opcode = user_data.read16(fault_pc)

        # Emulate missing Unicorn opcode: MOVEM.W (An)+, <reg_list> (0x4C98..0x4C9F)
        if (opcode & 0xFFF8) == 0x4C98:
            an_idx = opcode & 0x07
            an_reg = M68K_REGS_16[8 + an_idx]
            reg_mask = user_data.read16((fault_pc + 2) & 0xFFFFFF)
            addr = int(uc.reg_read(an_reg)) & 0xFFFFFF

            for bit in range(16):
                if (reg_mask >> bit) & 1:
                    word = user_data.read16(addr)
                    # M68K hardware rule: MOVEM.W sign-extends each 16-bit word to 32 bits
                    val32 = (word | 0xFFFF0000) if (word & 0x8000) else word
                    if bit != (8 + an_idx):
                        uc.reg_write(M68K_REGS_16[bit], val32)
                    addr = (addr + 2) & 0xFFFFFF

            uc.reg_write(an_reg, addr)
            uc.reg_write(UC_M68K_REG_PC, (fault_pc + 4) & 0xFFFFFF)
            uc.emu_stop()  # Required so Unicorn resumes cleanly at the updated PC!
            return

        header = bytes(user_data.read8(0x100 + i) for i in range(16))
        sp = int(uc.reg_read(UC_M68K_REG_A7))
        code_dump = " ".join(f"{user_data.read16((fault_pc - 8 + i * 2) & 0xFFFFFF):04X}" for i in range(10))
        stack_dump = " ".join(f"{user_data.read16((sp + i * 2) & 0xFFFFFF):04X}" for i in range(8))
        caller_dump = " ".join(f"{user_data.read16(0x000340 + i * 2):04X}" for i in range(22))
        sub_dump = " ".join(f"{user_data.read16(0x000368 + i * 2):04X}" for i in range(20))
        vint_dump = " ".join(f"{user_data.read16(0x000208 + i * 2):04X}" for i in range(16))
        print(f"  VInt[0x000208..0x000226]: {vint_dump}")
        print(f"  Sub[0x000368..0x00038E]: {sub_dump}")
        print(f"  Caller[0x000340..0x00036A]: {caller_dump}")
        print(f"[Crash Dump] PC=0x{fault_pc:06X} SP=0x{sp:08X}")
        print(f"  Code[-8..+10]: {code_dump}")
        print(f"  Stack[SP..+14]: {stack_dump}")

        raise RuntimeError(
            f"[68K Exception] Vector #{intno} at PC=0x{fault_pc:06X} | Opcode=0x{opcode:04X} | Header={header!r}"
        )

    if intno in (2, 3):
        raise RuntimeError(f"[68K Fault] Vector #{intno} at PC=0x{fault_pc:06X}")

    # Advance PC past 2-byte TRAP #n instructions (Vectors 32..47) before pushing return PC
    if 32 <= intno <= 47:
        uc.reg_write(UC_M68K_REG_PC, (fault_pc + 2) & 0xFFFFFF)

    dispatch_m68k_vector(uc, user_data, intno)
    uc.emu_stop()  # Required so Unicorn jumps to the vector handler on next emu_start!



def trigger_m68k_irq(mu: Uc, bus: GenesisBus, level: int) -> None:
    """Pushes SR then PC onto the 68000 stack and jumps to the autovector (24 + level)."""
    sr = int(mu.reg_read(UC_M68K_REG_SR))
    current_mask = (sr >> 8) & 0x07
    if level < 7 and level <= current_mask:
        return  # Masked by 68000 interrupt priority level

    pc = int(mu.reg_read(UC_M68K_REG_PC)) & 0x00FFFFFF
    sp = (int(mu.reg_read(UC_M68K_REG_A7)) - 6) & 0xFFFFFFFF
    sp_24 = sp & 0x00FFFFFF
    mu.reg_write(UC_M68K_REG_A7, sp)

    # Authentic M68K exception frame: 16-bit SR at SP, 32-bit PC at SP+2
    frame_bytes = struct.pack(">HI", sr & 0xFFFF, pc)
    mu.mem_write(sp_24, frame_bytes)
    if sp != sp_24:
        mu.mem_write(sp, frame_bytes)  # Sync 0xFFFFxxxx mirror for RTE

    bus.write16(sp_24, sr & 0xFFFF)
    bus.write16((sp_24 + 2) & 0x00FFFFFF, (pc >> 16) & 0xFFFF)
    bus.write16((sp_24 + 4) & 0x00FFFFFF, pc & 0xFFFF)

    # Set Supervisor bit (bit 13) and raise interrupt mask to `level`
    new_sr = ((sr | 0x2000) & ~0x0700) | ((level & 0x07) << 8)
    mu.reg_write(UC_M68K_REG_SR, new_sr)

    # Fetch autovector from ROM vector table ($60 + level * 4)
    vec_addr = (24 + level) * 4
    handler_pc = ((bus.read16(vec_addr) << 16) | bus.read16(vec_addr + 2)) & 0x00FFFFFF
    mu.reg_write(UC_M68K_REG_PC, handler_pc)

def load_genesis_rom(rom_path: str) -> bytes:
    raw = Path(rom_path).read_bytes()
    print(f"Loaded ROM: {len(raw)} bytes (mod 1024 = {len(raw) % 1024})")
    if len(raw) % 1024 == 512:
        print("Detected 512-byte SMD header -> de-interleaving to linear .bin...")
        body = raw[512:]
        linear = bytearray(len(body))
        for b in range(len(body) // 16384):
            src = body[b * 16384 : (b + 1) * 16384]
            dst = b * 16384
            linear[dst + 1 : dst + 16384 : 2] = src[:8192]
            linear[dst     : dst + 16384 : 2] = src[8192:]
        return bytes(linear)
    return raw


def boot_rom(rom_path: str) -> None:
    rom_data = load_genesis_rom(rom_path)
    padded_rom = rom_data.ljust(0x400000, b"\xFF")

    rom_dev = ROMDevice(padded_rom)
    ram_dev = RAMDevice(0x10000)
    io_dev = StubDevice(0xFF)
    z80_dev = StubDevice(0x00)

    bus = GenesisBus(rom=rom_dev, work_ram=ram_dev, vdp=None, io_ports=io_dev, z80=z80_dev)  # type: ignore[arg-type]
    vdp = VDPDevice(bus)
    next(r for r in bus.regions if r.name == "VDP").device = vdp

    # Map Z80 Bus Request/Reset ($A11100-$A112FF) and TMSS ($A14000-$A14003)
    #bus.regions.append(MemoryRegion("IO_Z80_CTRL", 0xA10020, 0xA1FFFF, z80_dev, mask=0x00FFFF))

    mu = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)

    from unicorn.m68k_const import UC_CPU_M68K_M68000
    mu = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)
    mu.ctl_set_cpu_model(UC_CPU_M68K_M68000)

    # Map ROM ($000000-$3FFFFF), I/O+VDP ($A00000-$DFFFFF), and Work RAM ($E00000-$FFFFFF)
    mu.mem_map(0x000000, 0x400000)
    mu.mem_write(0x000000, padded_rom)
    mu.mem_map(0xA00000, 0x400000)

    
    
    wram_buf = (ctypes.c_uint8 * 0x10000)()
    wram_ptr = ctypes.addressof(wram_buf)
    for base in range(0xE00000, 0x1000000, 0x10000):
        mu.mem_map_ptr(base, 0x10000, 7, wram_ptr) # 7 = UC_PROT_ALL (Read + Write + Exec)
    mu.mem_map_ptr(0xFFFF0000, 0x10000, 7, wram_ptr)
    ram_dev.mem = memoryview(wram_buf).cast("B")  # type: ignore[assignment]

    def hook_io_read(uc: Uc, access: int, addr: int, size: int, value: int, user_data: object) -> None:
        addr &= 0xFFFFFF
        #if int(uc.reg_read(UC_M68K_REG_PC)) == 0x000CF2:
            #print(f"[0x000CF2 IO Read] addr=0x{addr:06X} size={size} -> val=0x{bus.read8(addr):02X}")
        if size == 1:
            val = bus.read8(addr) & 0xFF
            uc.mem_write(addr, bytes([val]))  # <-- Change bus.read8(addr) to val here
        elif size == 2:
            val = bus.read16(addr) & 0xFFFF
            uc.mem_write(addr, struct.pack(">H", val))
        elif size == 4:
            hi = bus.read16(addr) & 0xFFFF
            lo = bus.read16((addr + 2) & 0xFFFFFF) & 0xFFFF
            val = (hi << 16) | lo
            uc.mem_write(addr, struct.pack(">I", val))
        else:
            return

    def hook_io_write(uc: Uc, access: int, addr: int, size: int, value: int, user_data: object) -> None:
        addr &= 0xFFFFFF
        if size == 1:
            #bus.write8(addr, value)
            bus.write8(addr, value & 0xFF)
        elif size == 2:
            #bus.write16(addr, value)
            bus.write16(addr, value & 0xFFFF)
        else:
            bus.write16(addr, (value >> 16) & 0xFFFF)
            #bus.write16(addr + 2, value & 0xFFFF)
            bus.write16((addr + 2) & 0xFFFFFF, value & 0xFFFF)

    mu.hook_add(UC_HOOK_MEM_READ, hook_io_read, begin=0xA00000, end=0xDFFFFF)
    mu.hook_add(UC_HOOK_MEM_WRITE, hook_io_write, begin=0xA00000, end=0xDFFFFF)
    mu.hook_add(UC_HOOK_INTR, hook_cpu_exception, user_data=bus)

    def hook_unmapped(uc: Uc, access: int, addr: int, size: int, value: int, user_data: object) -> bool:
        fault_pc = int(uc.reg_read(UC_M68K_REG_PC))
        print(f"[Unmapped 32-bit Access] PC=0x{fault_pc:06X} addr=0x{addr:08X} size={size} val=0x{value:X}")
        return False

    mu.hook_add(UC_HOOK_MEM_UNMAPPED, hook_unmapped)

    # Load Initial SSP ($000000) and Reset Vector PC ($000004)
    initial_sp, reset_pc = struct.unpack(">II", padded_rom[:8])
    initial_sp = (initial_sp & 0x00FFFFFF) or 0x00FFFFFE
    mu.reg_write(UC_M68K_REG_A7, initial_sp)
    mu.reg_write(UC_M68K_REG_SR, 0x2700)

    pc = reset_pc
    cycles_per_line = 488

    # Initialize SDL2 Window & Streaming RGB24 Texture
    sdl2.SDL_Init(sdl2.SDL_INIT_VIDEO)
    window = sdl2.SDL_CreateWindow(
        b"Sega Genesis Emulator (SDL2)",
        sdl2.SDL_WINDOWPOS_CENTERED,
        sdl2.SDL_WINDOWPOS_CENTERED,
        640, 448,
        sdl2.SDL_WINDOW_SHOWN | sdl2.SDL_WINDOW_RESIZABLE,
    )
    renderer = sdl2.SDL_CreateRenderer(window, -1, sdl2.SDL_RENDERER_ACCELERATED | sdl2.SDL_RENDERER_PRESENTVSYNC)
    texture = sdl2.SDL_CreateTexture(renderer, sdl2.SDL_PIXELFORMAT_RGB24, sdl2.SDL_TEXTUREACCESS_STREAMING, 320, 240)

    event = sdl2.SDL_Event()
    running = True
    frame_count = 0

    try:
        while running:
            frame_start = time.perf_counter()
            while sdl2.SDL_PollEvent(ctypes.byref(event)) != 0:
                if event.type == sdl2.SDL_QUIT or (
                    event.type == sdl2.SDL_KEYDOWN and event.key.keysym.sym == sdl2.SDLK_ESCAPE
                ):
                    running = False

            insns_per_line = 45
            for line in range(262):
                mu.emu_start(pc, 0xFFFFFFFF, count=insns_per_line)
                pc = int(mu.reg_read(UC_M68K_REG_PC)) & 0x00FFFFFF
                irq = vdp.step_scanline(line)
                if irq is not None:
                    trigger_m68k_irq(mu, bus, irq)
                    pc = int(mu.reg_read(UC_M68K_REG_PC)) & 0x00FFFFFF
            frame_count += 1
            if frame_count % 60 == 0:
                sr = int(mu.reg_read(UC_M68K_REG_SR))
                sp = int(mu.reg_read(UC_M68K_REG_A7))
                vint_vec = (bus.read16(0x78) << 16) | bus.read16(0x7A)
                vram_nonzero = int(np.count_nonzero(vdp.vram.buf))
                cram_nonzero = int(np.count_nonzero(vdp.cram.buf))
                print(
                    f"[Frame {frame_count}] PC=0x{pc:06X} | Disp={vdp.regs.display_enable} "
                    f"VIntEn={vdp.regs.vint_enable} PlaneA=0x{vdp.regs.plane_a_addr:04X} "
                    f"VRAM_nz={vram_nonzero} CRAM_nz={cram_nonzero}"
                    f"[Frame {frame_count}] PC=0x{pc:06X} (op=0x{bus.read16(pc):04X}) SR=0x{sr:04X} SP=0x{sp:08X} "
                    f"VIntVec=0x{vint_vec:06X} | Disp={vdp.regs.display_enable} "
                    f"VIntEn={vdp.regs.vint_enable} VRAM_nz={vram_nonzero} CRAM_nz={cram_nonzero}"
                    )

            h, w = vdp.regs.screen_height, vdp.regs.screen_width
            fb = np.ascontiguousarray(vdp.renderer.framebuffer[:h, :w])
            sdl2.SDL_RenderSetLogicalSize(renderer, w, h)
            sdl2.SDL_UpdateTexture(texture, None, fb.ctypes.data_as(ctypes.c_void_p), w * 3)
            sdl2.SDL_RenderClear(renderer)
            sdl2.SDL_RenderCopy(renderer, texture, None, None)
            sdl2.SDL_RenderPresent(renderer)

            target_dt = 1.0 / 60.0
            elapsed = time.perf_counter() - frame_start
            if elapsed < target_dt:
                time.sleep(target_dt - elapsed)
    finally:
        sdl2.SDL_DestroyTexture(texture)
        sdl2.SDL_DestroyRenderer(renderer)
        sdl2.SDL_DestroyWindow(window)
        sdl2.SDL_Quit()


if __name__ == "__main__":
    rom_file = sys.argv[1] if len(sys.argv) > 1 else "240pSuite.bin"
    boot_rom(rom_file)