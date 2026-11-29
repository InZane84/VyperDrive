# SPDX-FileCopyrightText: 2026 <InZane>
# SPDX-License-Identifier: GPL-2.0-only
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; version 2 of the License.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program; if not, write to the Free Software Foundation, Inc.,
# 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.


import sys
import time
from .bus import MegaDriveBus
from .m68k import M68K
from .vdp_gemini import VDP


class MegaDriveEmulator:

    def __init__(self, rom_path: str):
        with open(rom_path, "rb") as f:
            rom_bytes = f.read()

        

        self.vdp = VDP()
        self.bus = MegaDriveBus(rom_bytes, self.vdp)
        self.cpu = M68K(self.bus)
        self.bus.cpu = self.cpu
        self.cpu.reset()


        print(f"Loaded ROM: {rom_bytes[0x150:0x180].decode('ascii', errors='ignore').strip()}")
        print(f"Initial SP: 0x{self.cpu.a[7]:08X} | Initial PC: 0x{self.cpu.pc:08X}")

        # Print boot instructions at Initial PC so we can see what it's polling
        boot_words = [f"{self.bus.read16(self.cpu.pc + i*2):04X}" for i in range(16)]
        print(f"Boot code @ 0x{self.cpu.pc:06X}: {' '.join(boot_words)}")


    def run_frame(self):
        CYCLES_PER_LINE = 488
        scanlines_seen = []

        # Exit V-Blank at start of active display (Scanline 0)
        self.vdp.exit_vblank()


        # 1. Active Display (Scanlines 0 - 223)
        h_counter = int(self.vdp.regs[10])
        for line in range(224):
            self.vdp.v_counter = line

            scanlines_seen.append(self.vdp.v_counter)

            target_cycles = self.cpu.cycles + CYCLES_PER_LINE
            self.cpu.step_slice(target_cycles)

            h_counter -= 1
            if h_counter < 0:
                h_counter = int(self.vdp.regs[10])
                # H-Blank IRQ (Level 4) if enabled in VDP Reg 0 (bit 4)
                if self.vdp.regs[0] & 0x10:
                    self.cpu.trigger_interrupt(4)

        # 2. Enter V-Blank (Scanline 224) - expose V-Blank status bit (0x0008) for 1 scanline before IRQ
        self.vdp.v_counter = 224

        scanlines_seen.append(self.vdp.v_counter)

        self.vdp.enter_vblank()
        target_cycles = self.cpu.cycles + CYCLES_PER_LINE
        self.cpu.step_slice(target_cycles)

        # V-Blank IRQ (Level 6) if enabled in VDP Reg 1 (bit 5)
        if self.vdp.regs[1] & 0x20:
            self.cpu.trigger_interrupt(6)

        # 3. Remaining V-Blank Period (Scanlines 225 - 261)
        for line in range(225, 262):
            self.vdp.v_counter = line

            scanlines_seen.append(self.vdp.v_counter)

            target_cycles = self.cpu.cycles + CYCLES_PER_LINE
            self.cpu.step_slice(target_cycles)

        # 4. Render Frame (Dispatches to Neural VDP if attached)
        frame_rgb = self.vdp.render_frame()

        # TEST 28: Verify complete scanline progression
        assert len(scanlines_seen) == 262, (
            f"Expected 262 scanlines, got {len(scanlines_seen)}"
        )

        assert scanlines_seen == list(range(262)), (
            f"Incorrect scanline progression: {scanlines_seen}"
        )

        assert scanlines_seen[223] == 223
        assert scanlines_seen[224] == 224
        assert scanlines_seen[261] == 261

        print("\nTEST 28: V COUNTER SCANLINE PROGRESSION")
        print(f"Total scanlines: {len(scanlines_seen)}")
        print(f"First scanline:  {scanlines_seen[0]}")
        print(f"Last active:     {scanlines_seen[223]}")
        print(f"VBlank begins:   {scanlines_seen[224]}")
        print(f"Last scanline:   {scanlines_seen[261]}")
        print("TEST 28 PASSED")

        return frame_rgb


if __name__ == "__main__":
    import numpy as np
    from vyperdrive.display import VyperDisplay
    if len(sys.argv) < 2:
        print("Usage: python main.py <path_to_rom.bin>")
        sys.exit(1)

    emu = MegaDriveEmulator(sys.argv[1])
    display = VyperDisplay()
    frame_num = 0
    try:
        while display.poll_events(emu.bus):
            t0 = time.perf_counter()
            frame = emu.run_frame()
            display.update(frame, emu.vdp.vram, emu.vdp.cram)
            dt = (time.perf_counter() - t0) * 1000

            if frame_num % 60 == 0:
                vram_used = np.count_nonzero(emu.vdp.vram)
                cram_used = np.count_nonzero(emu.vdp.cram)
                print(
                    f"Frame {frame_num:04d} | PC: 0x{emu.cpu.pc:06X} | "
                    f"VRAM: {vram_used} B | CRAM: {cram_used} B | Frame Time: {dt:.2f} ms"
                    f"D0: 0x{emu.cpu.d[0]:08X} | SR: 0x{emu.cpu.sr:04X} | "
                    f"VDP_ST: 0x{emu.vdp.status:04X} | VRAM: {vram_used} B"
                )

                if frame_num == 0:
                    loop_ops = [f"{emu.bus.read16(emu.cpu.pc + i * 2):04X}" for i in range(8)]
                    print(f"Loop @ 0x{emu.cpu.pc:06X}: {' '.join(loop_ops)}")
                    print(f"VDP Regs: {[hex(int(r)) for r in emu.vdp.regs[:16]]}")
                if frame_num == 600:
                    loop_ops = [f"{emu.bus.read16(emu.cpu.pc + i * 2):04X}" for i in range(8)]
                    print(f"Loop @ 0x{emu.cpu.pc:06X}: {' '.join(loop_ops)}")
                    print(f"VDP Regs: {[hex(int(r)) for r in emu.vdp.regs[:24]]}")
                    print(f"D0: 0x{emu.cpu.d[0]:08X} | A1: 0x{emu.cpu.a[1]:08X} | A3: 0x{emu.cpu.a[3]:08X}")

                    pre_ops = [f"{emu.bus.read16(emu.cpu.pc - 24 + i * 2):04X}" for i in range(16)]
                    print(f"Code @ 0x{emu.cpu.pc - 24:06X}: {' '.join(pre_ops)}")
                    #print(f"VDP Regs: {[hex(int(r)) for r in emu.vdp.regs[:24]]}")
                    #print(f"D0: 0x{emu.cpu.d:08X} | A1: 0x{emu.cpu.a:08X} | A3: 0x{emu.cpu.a:08X}")
                if frame_num == 240:
                    print(f"VDP Regs: {[hex(int(r)) for r in emu.vdp.regs[:24]]}")
                    pa_base = (int(emu.vdp.regs[2]) & 0x38) << 10

                    # H-SCROLL TABLE DIAGNOSTIC
                    hscroll_base = (int(emu.vdp.regs[13]) & 0x3F) << 10

                    print(f"\nH-SCROLL TABLE @ 0x{hscroll_base:04X}")

                    for y in range(16):
                        addr = (hscroll_base + y * 4) & 0xFFFF
                        # read raw bytes
                        raw = emu.vdp.vram[addr:addr + 4]
                        # decode two big-endian words
                        pa = (int(raw[0]) >> 8) | int(raw[1])
                        pb = (int(raw[0]) << 8) | int(raw[3])

                        print(
                            f"Line {y:02d}: "
                            f"RAW={raw.tobytes().hex(' ').upper()} | "
                            f"PA=0x{pa:04x} | "
                            f"PB=0x{pb:04x}"
                        )

                    pb_base = (int(emu.vdp.regs[4]) & 0x07) << 13
                    pa_sample = [f"{(emu.vdp.vram[pa_base+i*2]<<8)|emu.vdp.vram[pa_base+i*2+1]:04X}" for i in range(32)]
                    pb_sample = [f"{(emu.vdp.vram[pb_base+i*2]<<8)|emu.vdp.vram[pb_base+i*2+1]:04X}" for i in range(32)]
                    t0_sample = [f"{emu.vdp.vram[0x0E00+i]:02X}" for i in range(64)]
                    print(f"PA[0..31] @ 0x{pa_base:04X}: {' '.join(pa_sample)}")
                    print(f"PB[0..31] @ 0x{pb_base:04X}: {' '.join(pb_sample)}")
                    print(f"Tile 0x70..0x71 @ 0x0E00: {' '.join(t0_sample)}")

            frame_num += 1
    finally:
        display.close()