"""Z80 Sound Coprocessor + YM2612 (OPN2) FM Synthesizer for Sega Genesis."""

from __future__ import annotations

from typing import Any

import numpy as np
import ymfm
import z80
from numpy.typing import NDArray


class GenesisSoundSystem:
    """Emulates the Genesis Z80 sound CPU, 9-bit 68K bank window, and YM2612 FM chip."""

    YM2612_CLOCK = 7_670_453

    def __init__(self, bus: Any, psg: Any, sample_rate: int = 44_100) -> None:
        self.bus = bus
        self.psg = psg
        self.sample_rate = sample_rate

        # 8 KB Z80 Work RAM ($0000-$1FFF on Z80, $A00000-$A01FFF on 68K)
        self.z80_ram = bytearray(0x2000)
        self.bus_req = 1  # 1 = 68K owns Z80 bus (Z80 paused), 0 = Z80 running
        self.reset = 0    # 0 = Z80 held in reset, 1 = Z80 reset released
        self._z80_int_pending = False

        # 9-bit serial bank register ($6000 on Z80) selecting 32 KB window in 68K space
        self.bank_reg = 0

        # YM2612 FM Synthesizer (native rate = 53,267 Hz -> ~888 stereo samples per NTSC frame)
        self.ym = ymfm.YM2612(self.YM2612_CLOCK)
        self.ym.reset()
        self._samples_per_sec = float(self.ym.sample_rate)
        self._sample_accum = 0.0
        self._frame_chunks: list[NDArray[np.int32]] = []
        self._one_sample_buf = np.zeros((1, 2), dtype=np.int32)

        # Initialize native C++ Z80 CPU
        self.cpu = z80.Z80Machine()
        self.cpu.set_memory_block(0x0000, self.z80_ram)
        self.cpu.mark_addrs(0x2000, 0xE000, self.cpu.READ_MARK | self.cpu.WRITE_MARK)
        self.cpu.set_read_callback(self._z80_read)
        self.cpu.set_write_callback(self._z80_write)
        self.cpu.set_input_callback(lambda port: 0xFF)
        self.cpu.set_output_callback(lambda port, val: None)
        self.reset_z80()

    def reset_z80(self) -> None:
        self.cpu.pc = 0x0000
        self.cpu.sp = 0x2000
        self.cpu.af = 0x0000
        self.cpu.iff1 = 0
        self.cpu.iff2 = 0
        self.cpu.halted = False
        self._z80_int_pending = False
        self.bank_reg = 0
        self.ym.reset()

    # ------------------------------------------------------------------
    # Z80 Memory Map ($2000-$FFFF; $0000-$1FFF runs natively in C++)
    # ------------------------------------------------------------------
    def _z80_read(self, addr: int) -> int:
        addr &= 0xFFFF
        if addr < 0x4000:
            return self.z80_ram[addr & 0x1FFF]
        if addr < 0x6000:
            return self.ym.read_status() & 0xFF
        if addr >= 0x8000:
            m68k_addr = ((self.bank_reg & 0x1FF) << 15) | (addr & 0x7FFF)
            return self.bus.read8(m68k_addr) & 0xFF
        return 0xFF

    def _z80_write(self, addr: int, val: int) -> None:
        addr &= 0xFFFF
        val &= 0xFF
        if addr < 0x4000:
            self.z80_ram[addr & 0x1FFF] = val
        elif addr < 0x6000:
            self.ym.write(addr & 0x03, val)
        elif addr < 0x6100:
            self.bank_reg = ((self.bank_reg >> 1) | ((val & 0x01) << 8)) & 0x1FF
        elif addr == 0x7F11:
            if self.psg is not None:
                self.psg.write(val)
        elif addr >= 0x8000:
            m68k_addr = ((self.bank_reg & 0x1FF) << 15) | (addr & 0x7FFF)
            self.bus.write8(m68k_addr, val)

    # ------------------------------------------------------------------
    # 68000 Bus Interface ($A00000-$A0FFFF -> offset 0x0000..0xFFFF)
    # ------------------------------------------------------------------
    def read8(self, offset: int) -> int:
        offset &= 0xFFFF
        if offset == 0x1100:
            return 0x00 if (self.bus_req or not self.reset) else 0x01
        if offset == 0x1200:
            return 0x01 if self.reset else 0x00
        if offset < 0x4000:
            return self.z80_ram[offset & 0x1FFF]
        if 0x4000 <= offset < 0x6000:
            return self.ym.read_status() & 0xFF
        return 0xFF

    def write8(self, offset: int, value: int) -> None:
        offset &= 0xFFFF
        value &= 0xFF
        if offset == 0x1100:
            self.bus_req = value & 0x01
            return
        if offset == 0x1200:
            new_reset = value & 0x01
            if not self.reset and new_reset:
                self.reset_z80()
            self.reset = new_reset
            return
        if offset < 0x4000:
            self.z80_ram[offset & 0x1FFF] = value
        elif 0x4000 <= offset < 0x6000:
            self.ym.write(offset & 0x03, value)
        elif offset == 0x7F11:
            if self.psg is not None:
                self.psg.write(value)

    def read16(self, offset: int) -> int:
        return (self.read8(offset) << 8) | self.read8(offset + 1)

    def write16(self, offset: int, value: int) -> None:
        self.write8(offset, (value >> 8) & 0xFF)
        self.write8(offset + 1, value & 0xFF)

    # ------------------------------------------------------------------
    # Per-Scanline Sub-Stepping (Accurate Timers, DAC Drums & Mid-Frame FM)
    # ------------------------------------------------------------------
    def step_scanline(self, line: int) -> None:
        """Sub-steps Z80 (~228 T-states) and YM2612 (~3.38 samples) across 1 scanline."""
        if line == 224:
            self._z80_int_pending = True
        elif line == 225:
            self._z80_int_pending = False

        # Sub-step 4x per scanline (~57 T-states & ~0.85 YM2612 samples per slice)
        sub_samples = (self._samples_per_sec / (60.0 * 262.0)) * 0.25
        for _ in range(4):
            if self.bus_req == 0 and self.reset == 1:
                if self._z80_int_pending and self.cpu.iff1:
                    self.cpu.on_handle_active_int()
                    self._z80_int_pending = False
                self.cpu.ticks_to_stop = 57
                self.cpu.run()

            self._sample_accum += sub_samples
            n_samp = int(self._sample_accum)
            if n_samp > 0:
                self._sample_accum -= n_samp
                if n_samp == 1:
                    self.ym.generate_into(self._one_sample_buf)
                    self._frame_chunks.append(self._one_sample_buf.copy())
                else:
                    chunk = np.zeros((n_samp, 2), dtype=np.int32)
                    self.ym.generate_into(chunk)
                    self._frame_chunks.append(chunk)

    def generate_stereo_samples(self, num_samples: int = 735) -> NDArray[np.int16]:
        """Drains accumulated frame FM + DAC audio and resamples to `(num_samples, 2)` stereo int16."""
        if not self._frame_chunks:
            return np.zeros((num_samples, 2), dtype=np.int16)

        native = np.concatenate(self._frame_chunks, axis=0)
        self._frame_chunks.clear()

        src_len = len(native)
        if src_len == num_samples:
            resampled = native.astype(np.float32)
        else:
            src_x = np.arange(src_len, dtype=np.float32)
            dst_x = np.linspace(0, src_len - 1, num_samples, dtype=np.float32)
            left = np.interp(dst_x, src_x, native[:, 0].astype(np.float32))
            right = np.interp(dst_x, src_x, native[:, 1].astype(np.float32))
            resampled = np.column_stack((left, right))

        # Apply 0.75 headroom scaling to prevent clipping when mixed with PSG
        return np.clip(resampled * 0.75, -32768, 32767).astype(np.int16)