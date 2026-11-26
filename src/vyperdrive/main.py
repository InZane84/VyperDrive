import sys
import time
from .bus import MegaDriveBus
from .m68k import M68K
from .vdp import VDP


class MegaDriveEmulator:

    def __init__(self, rom_path: str):
        with open(rom_path, "rb") as f:
            rom_bytes = f.read()

        self.vdp = VDP()
        self.bus = MegaDriveBus(rom_bytes, self.vdp)
        self.cpu = M68K(self.bus)
        self.cpu.reset()

        print(f"Loaded ROM: {rom_bytes[0x150:0x180].decode('ascii', errors='ignore').strip()}")
        print(f"Initial SP: 0x{self.cpu.a[7]:08X} | Initial PC: 0x{self.cpu.pc:08X}")

    def run_frame(self):
        CYCLES_PER_LINE = 488

        # 1. Active Display (Scanlines 0 - 223)
        for line in range(224):
            target_cycles = self.cpu.cycles + CYCLES_PER_LINE
            self.cpu.step_slice(target_cycles)

            # H-Blank IRQ (Level 4) if enabled in VDP Reg 0 (bit 4)
            if self.vdp.regs[0] & 0x10:
                self.cpu.trigger_interrupt(4)

        # 2. Enter V-Blank (Scanline 224)
        self.vdp.status |= 0x0080  # Set V-Blank flag
        # V-Blank IRQ (Level 6) if enabled in VDP Reg 1 (bit 5)
        if self.vdp.regs[1] & 0x20:
            self.cpu.trigger_interrupt(6)

        # 3. V-Blank Period (Scanlines 224 - 261)
        for line in range(224, 262):
            target_cycles = self.cpu.cycles + CYCLES_PER_LINE
            self.cpu.step_slice(target_cycles)

        # 4. Render Frame (Dispatches to Neural VDP if attached)
        frame_rgb = self.vdp.render_frame()
        return frame_rgb


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python main.py <path_to_rom.bin>")
        sys.exit(1)

    emu = MegaDriveEmulator(sys.argv[1])
    for frame_num in range(60):
        t0 = time.perf_counter()
        frame = emu.run_frame()
        dt = (time.perf_counter() - t0) * 1000
        if frame_num % 30 == 0 or frame_num == 119:
            vram_used = np.count_nonzero(emu.vdp.vram)
            cram_used = np.count_nonzero(emu.vdp.cram)
            print(
                f"Frame {frame_num:03d} | PC: 0x{emu.cpu.pc:06X} | "
                f"VRAM bytes: {vram_used} | CRAM bytes: {cram_used} | Time: {dt:.2f} ms"
            )
