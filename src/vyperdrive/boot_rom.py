import sys, array
import time
from pathlib import Path

import machine68k
from vyperdrive.bus import GenesisBus
from vyperdrive.vdp import VDPDevice


# uv run python -m vyperdrive.boot_rom ~/emu/Columns\ 3\ \(U\).md

# ---------------------------------------------------------------------------
# 1. Lightweight BusDevice wrappers for GenesisBus
# ---------------------------------------------------------------------------
class ROMDevice:
    def __init__(self, rom_bytes: bytes) -> None:
        # Pad to 4 MB so out-of-range reads return 0xFF cleanly
        self.data = bytearray(0x400000)
        self.data[:] = b"\xFF" * 0x400000
        self.data[: len(rom_bytes)] = rom_bytes

    def read8(self, offset: int) -> int:
        return self.data[offset]

    def write8(self, offset: int, value: int) -> None:
        pass  # Ignore writes to ROM

    def read16(self, offset: int) -> int:
        return (self.data[offset] << 8) | self.data[offset + 1]

    def write16(self, offset: int, value: int) -> None:
        pass


class WorkRAMDevice:
    def __init__(self) -> None:
        self.ram = bytearray(0x10000)

    def read8(self, offset: int) -> int:
        return self.ram[offset & 0xFFFF]

    def write8(self, offset: int, value: int) -> None:
        self.ram[offset & 0xFFFF] = value & 0xFF

    def read16(self, offset: int) -> int:
        o = offset & 0xFFFE
        return (self.ram[o] << 8) | self.ram[o + 1]

    def write16(self, offset: int, value: int) -> None:
        o = offset & 0xFFFE
        self.ram[o] = (value >> 8) & 0xFF
        self.ram[o + 1] = value & 0xFF


class IOPortsDevice:
    def __init__(self) -> None:
        self.pad1_state = 0xFF  # Active low (all unpressed)
        self.pad1_th = 0x40

    def read8(self, offset: int) -> int:
        reg = offset & 0x1F
        if reg in (0x00, 0x01):
            return 0xA0  # Overseas NTSC, no expansion
        if reg in (0x02, 0x03):
            s = self.pad1_state
            if self.pad1_th & 0x40:
                return 0x40 | (s & 0x3F)
            return ((s >> 2) & 0x30) | (s & 0x03)
        return 0x00

    def write8(self, offset: int, value: int) -> None:
        if (offset & 0x1F) in (0x02, 0x03):
            self.pad1_th = value & 0x40

    def read16(self, offset: int) -> int:
        return (self.read8(offset) << 8) | self.read8(offset + 1)

    def write16(self, offset: int, value: int) -> None:
        self.write8(offset, (value >> 8) & 0xFF)
        self.write8(offset + 1, value & 0xFF)


class Z80StubDevice:
    def __init__(self) -> None:
        self.z80_ram = bytearray(0x2000)
        self.bus_req = 0
        self.reset = 0

    def read8(self, offset: int) -> int:
        if offset == 0x1100:
            return 0x00 if self.bus_req else 0x01
        if 0x4000 <= offset <= 0x4003:
            return 0x00  # YM2612 ready
        return self.z80_ram[offset & 0x1FFF]

    def write8(self, offset: int, value: int) -> None:
        if offset == 0x1100:
            self.bus_req = value & 0x01
        elif offset == 0x1200:
            self.reset = value & 0x01
        else:
            self.z80_ram[offset & 0x1FFF] = value & 0xFF

    def read16(self, offset: int) -> int:
        return (self.read8(offset) << 8) | self.read8(offset + 1)

    def write16(self, offset: int, value: int) -> None:
        self.write8(offset, (value >> 8) & 0xFF)
        self.write8(offset + 1, value & 0xFF)


# ---------------------------------------------------------------------------
# 2. Custom Memory Bridge for machine68k -> GenesisBus
# ---------------------------------------------------------------------------
def bind_genesis_bus(mem: machine68k.Memory, bus: GenesisBus, rom_data: bytes) -> None:
    """Backs ROM (0x00-0x3F) and Work RAM (0xFF) with native C memory,
    protects ROM from writes, and routes I/O, Z80, VDP, and RAM mirrors."""
    # 1. Load 4 MiB ROM image into native C memory at 0x000000 (0x00 - 0x3F)
    rom_words = array.array("H", rom_data)
    #if sys.byteorder == "little":
    #    rom_words.byteswap()
    mem.w_block(0x000000, rom_data)
    #mem.w_block(0x000000, rom_words.tobytes())

    # 2. Read-only write handler for ROM (0x000000 - 0x3FFFFF -> pages 0x00..0x3F = 64 pages)
    mem.set_special_range_write_funcs(
        0x00,
        64,
        w8=lambda addr, val: None,
        w16=lambda addr, val: None,
        w32=lambda addr, val: None,
    )

    # 3. Route Z80, I/O, and VDP (0xA00000 - 0xDFFFFF -> pages 0xA0..0xDF = 64 pages)
    mem.set_special_range_read_funcs(
        0x40,
        160,
        r8=bus.read8,
        r16=bus.read16,
        r32=lambda addr: (bus.read16(addr) << 16) | bus.read16(addr + 2),
    )
    mem.set_special_range_write_funcs(
        0x40,
        160,
        w8=bus.write8,
        w16=bus.write16,
        w32=lambda addr, val: (
            bus.write16(addr, (val >> 16) & 0xFFFF),
            bus.write16(addr + 2, val & 0xFFFF),
        )[-1],
    )

    # 4. Mirror 0xE00000 - 0xFEFFFF (pages 0xE0..0xFE = 31 pages) into 0xFF0000 native RAM
    mem.set_special_range_read_funcs(
        0xE0,
        31,
        r8=lambda addr: mem.r8(0xFF0000 | (addr & 0xFFFF)),
        r16=lambda addr: mem.r16(0xFF0000 | (addr & 0xFFFF)),
        r32=lambda addr: mem.r32(0xFF0000 | (addr & 0xFFFF)),
    )
    mem.set_special_range_write_funcs(
        0xE0,
        31,
        w8=lambda addr, val: mem.w8(0xFF0000 | (addr & 0xFFFF), val),
        w16=lambda addr, val: mem.w16(0xFF0000 | (addr & 0xFFFF), val),
        w32=lambda addr, val: mem.w32(0xFF0000 | (addr & 0xFFFF), val),
    )


def trigger_m68k_irq(cpu: machine68k.CPU, mem: machine68k.Memory, level: int) -> bool:
    """Emulates an M68000 autovectored hardware interrupt (levels 1-7)."""
    sr = cpu.r_sr()
    mask = (sr >> 8) & 0x07
    if level != 7 and level <= mask:
        return False

    pc = cpu.r_pc()

    # Enter supervisor mode (updates active SP to ISP if currently in user mode)
    new_sr = (sr & 0x78FF) | 0x2000 | ((level & 0x07) << 8)
    cpu.w_sr(new_sr)

    # Push 32-bit PC and 16-bit original SR onto supervisor stack
    sp = (cpu.r_sp() - 6) & 0xFFFFFFFF
    cpu.w_sp(sp)
    mem.w16(sp, sr & 0xFFFF)
    mem.w16(sp + 2, (pc >> 16) & 0xFFFF)
    mem.w16(sp + 4, pc & 0xFFFF)

    # Fetch autovector (vectors 25..31 -> addresses 0x0064..0x007C)
    vec_addr = (24 + level) * 4
    cpu.w_pc(mem.r32(vec_addr))
    return True

# ---------------------------------------------------------------------------
# 3. Main Headless Boot Loop
# ---------------------------------------------------------------------------
# def run_headless(rom_path: str, max_frames: int |)
def run_headless(rom_path: str, max_frames: int | None= None) -> None:
    rom_bytes = Path(rom_path).read_bytes()

    rom = ROMDevice(rom_bytes)
    work_ram = WorkRAMDevice()
    io_ports = IOPortsDevice()
    z80 = Z80StubDevice()

    # Allocate 16384 KiB (16 MiB) native C memory for full 24-bit M68000 space
    mach = machine68k.Machine(machine68k.CPUType.M68000, 16384)
    cpu = mach.cpu
    mem = mach.mem

    # VDP DMA reads directly from machine68k Memory so 0xFF0000 Work RAM is visible
    class BusProxy:
        def read16(self, raw_addr: int) -> int:
            return mem.r16(raw_addr & 0xFFFFFF)

    proxy = BusProxy()
    vdp = VDPDevice(bus=proxy)
    bus = GenesisBus(rom=rom, work_ram=work_ram, vdp=vdp, io_ports=io_ports, z80=z80)

    bind_genesis_bus(mem, bus, bytes(rom.data))
    cpu.pulse_reset()

    initial_sp = mem.r32(0x000000)
    initial_pc = mem.r32(0x000004)
    print(f"Booting {Path(rom_path).name} | Initial SP=0x{initial_sp:08X} PC=0x{initial_pc:08X}")

    window_start = time.perf_counter()

    frame = 1
    while max_frames is None or frame <= max_frames:
        # NTSC frame = 262 scanlines, ~488 68K cycles per scanline (7.67 MHz / 60 Hz / 262)
        for line in range(262):
            vdp.h_counter = 0
            irq = vdp.step_scanline(line)
            if irq is not None:
                cpu.set_irq(irq)

            mach.execute(488)

            if irq is not None:
                cpu.set_irq(0)

        # Print instantaneous FPS every 60 frames (1 simulated second)
        if frame % 60 == 0:
            now = time.perf_counter()
            fps = 60.0 / (now - window_start)
            window_start = now

            pc = cpu.r_pc()
            sr = cpu.r_sr()
            disp = "ON" if vdp.regs.display_enable else "OFF"
            vint = "ON" if vdp.regs.vint_enable else "OFF"
            print(
                f"Frame {frame:4d} ({fps:5.1f} FPS) | PC=0x{pc:06X} SR=0x{sr:04X} | "
                f"Display={disp} V-Int={vint} PlaneA=0x{vdp.regs.plane_a_addr:04X}"
            )
        frame +=1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python -m vyperdrive.boot_rom <path_to_rom.md>")
        sys.exit(1)
    max_frames = int(sys.argv[2]) if len(sys.argv) > 2 else None
    run_headless(sys.argv[1], max_frames=max_frames)