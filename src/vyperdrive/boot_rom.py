import sys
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
def bind_genesis_bus(
    mem: machine68k.Memory,
    bus: GenesisBus,
    rom_data: bytes,
    work_ram: WorkRAMDevice,
) -> None:
    """Binds the full 24-bit address space of machine68k with O(1) ROM/RAM fast-paths."""
    wram = work_ram.ram
    r8_tbl: list = [None] * 256
    r16_tbl: list = [None] * 256
    w8_tbl: list = [None] * 256
    w16_tbl: list = [None] * 256

    rom_r8 = rom_data.__getitem__
    rom_r16 = lambda addr: (rom_data[addr] << 8) | rom_data[addr + 1]
    noop_w = lambda addr, val: None

    wram_r8 = lambda addr: wram[addr & 0xFFFF]
    wram_r16 = lambda addr: (wram[addr & 0xFFFF] << 8) | wram[(addr + 1) & 0xFFFF]
    wram_w8 = lambda addr, val: wram.__setitem__(addr & 0xFFFF, val & 0xFF)
    wram_w16 = lambda addr, val: (
        wram.__setitem__(addr & 0xFFFF, (val >> 8) & 0xFF),
        wram.__setitem__((addr + 1) & 0xFFFF, val & 0xFF),
    )

    for p_idx in range(0x00, 0x40):
        r8_tbl[p_idx], r16_tbl[p_idx], w8_tbl[p_idx], w16_tbl[p_idx] = rom_r8, rom_r16, noop_w, noop_w
    for p_idx in range(0x40, 0xE0):
        r8_tbl[p_idx], r16_tbl[p_idx], w8_tbl[p_idx], w16_tbl[p_idx] = bus.read8, bus.read16, bus.write8, bus.write16
    for p_idx in range(0xE0, 0x100):
        r8_tbl[p_idx], r16_tbl[p_idx], w8_tbl[p_idx], w16_tbl[p_idx] = wram_r8, wram_r16, wram_w8, wram_w16

    mem.set_special_range_read_funcs(
        0x00,
        256,
        r8=lambda addr: r8_tbl[addr >> 16](addr),
        r16=lambda addr: r16_tbl[addr >> 16](addr),
        r32=lambda addr: (r16_tbl[addr >> 16](addr) << 16) | r16_tbl[(addr + 2) >> 16](addr + 2),
    )
    mem.set_special_range_write_funcs(
        0x00,
        256,
        w8=lambda addr, val: w8_tbl[addr >> 16](addr, val),
        w16=lambda addr, val: w16_tbl[addr >> 16](addr, val),
        w32=lambda addr, val: (
            w16_tbl[addr >> 16](addr, (val >> 16) & 0xFFFF),
            w16_tbl[(addr + 2) >> 16](addr + 2, val & 0xFFFF),
        )[-1],
    )


def trigger_m68k_irq(cpu: machine68k.CPU, bus: GenesisBus, level: int) -> bool:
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
    #bus.write16(sp, (sr >> 16) & 0xFFFF)  # unused, placeholder
    bus.write16(sp, sr & 0xFFFF)
    bus.write16(sp + 2, (pc >> 16) & 0xFFFF)
    bus.write16(sp + 4, pc & 0xFFFF)

    # Fetch autovector (vectors 25..31 -> addresses 0x0064..0x007C)
    vec_addr = (24 + level) * 4
    handler_pc = (bus.read16(vec_addr) << 16) | bus.read16(vec_addr + 2)
    cpu.w_pc(handler_pc)
    return True

# ---------------------------------------------------------------------------
# 3. Main Headless Boot Loop
# ---------------------------------------------------------------------------
def run_headless(rom_path: str, max_frames: int = 600) -> None:
    rom_bytes = Path(rom_path).read_bytes()

    rom = ROMDevice(rom_bytes)
    work_ram = WorkRAMDevice()
    io_ports = IOPortsDevice()
    z80 = Z80StubDevice()

    # Create VDP with a temporary bus proxy, then wire the real GenesisBus
    class BusProxy:
        bus: GenesisBus

        def read16(self, raw_addr: int) -> int:
            return self.bus.read16(raw_addr)

    proxy = BusProxy()
    vdp = VDPDevice(bus=proxy)
    bus = GenesisBus(rom=rom, work_ram=work_ram, vdp=vdp, io_ports=io_ports, z80=z80)
    proxy.bus = bus

    # Initialize Musashi M68000 core
    #bind_genesis_bus(WorkRAMDevice, bus)
    
    mach = machine68k.Machine(machine68k.CPUType.M68000, 0)
    cpu = mach.cpu
    bind_genesis_bus(mach.mem, bus, bytes(rom.data), work_ram)
    cpu.pulse_reset()

    initial_sp = (bus.read16(0x000000) << 16) | bus.read16(0x000002)
    initial_pc = (bus.read16(0x000004) << 16) | bus.read16(0x000006)
    print(f"Booting {Path(rom_path).name} | Initial SP=0x{initial_sp:08X} PC=0x{initial_pc:08X}")

    start_time = time.perf_counter()

    for frame in range(1, max_frames + 1):
        # NTSC frame = 262 scanlines, ~488 68K cycles per scanline (7.67 MHz / 60 Hz / 262)
        for line in range(262):
            vdp.h_counter = 0
            irq = vdp.step_scanline(line, render=False)
            if irq is not None:
                trigger_m68k_irq(cpu, bus, irq)

            mach.execute(488)

            # Clear IRQ line once acknowledged so it doesn't re-fire endlessly
            #if irq is not None:
            #    cpu.set_irq(0)

        # Print telemetry every 60 frames (1 simulated second)
        if frame % 60 == 0:
            pc = cpu.r_pc()
            sr = cpu.r_sr()
            disp = "ON" if vdp.regs.display_enable else "OFF"
            vint = "ON" if vdp.regs.vint_enable else "OFF"
            elapsed = time.perf_counter() - start_time
            fps = frame / elapsed
            print(
                f"Frame {frame:4d} ({fps:5.1f} FPS) | PC=0x{pc:06X} SR=0x{sr:04X} | "
                f"Display={disp} V-Int={vint} PlaneA=0x{vdp.regs.plane_a_addr:04X}"
            )


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python -m vyperdrive.boot_rom <path_to_rom.md>")
        sys.exit(1)
    run_headless(sys.argv[1])