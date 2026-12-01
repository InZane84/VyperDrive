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



"""Z80 Sound Coprocessor + YM2612 (OPN2) FM Synthesizer for Sega Genesis."""

from __future__ import annotations

from typing import Any

import numpy as np
import ymfm
import z80
from numpy.typing import NDArray


class GenesisSoundSystem:
    """Emulates the Genesis Z80 sound CPU, 9-bit 68K bank window, and YM2612 FM + Timers."""

    YM2612_CLOCK = 7_670_453

    def __init__(self, bus: Any, psg: Any, output_rate: int = 48_000) -> None:
        self.bus = bus
        self.psg = psg
        #self.sample_rate = sample_rate
        self.samples_per_frame = output_rate // 60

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

        # YM2612 Hardware Timer A & Timer B state (required by Konami/Capcom Z80 drivers)
        self._ym_addr0 = 0
        self._timer_a_val = 0
        self._timer_b_val = 0
        self._timer_ctrl = 0
        self._timer_a_cnt = 0
        self._timer_b_cnt = 0
        self._timer_status = 0

        # First-order DC-blocking high-pass filter state (eliminates DAC/FM DC offset buzz)
        self._hp_prev_in = np.zeros(2, dtype=np.float32)
        self._hp_prev_out = np.zeros(2, dtype=np.float32)
        # Model 1 low-pass
        self._lp_prev_out = np.zeros(2, dtype=np.float32)

        # Initialize native C++ Z80 CPU with live memory callbacks across all 64 KB
        self.cpu = z80.Z80Machine()
        self.cpu.mark_addrs(0x0000, 0x10000, self.cpu.READ_MARK | self.cpu.WRITE_MARK)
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
        self._ym_addr0 = 0
        self._timer_a_val = 0
        self._timer_b_val = 0
        self._timer_ctrl = 0
        self._timer_a_cnt = 0
        self._timer_b_cnt = 0
        self._timer_status = 0
        self._hp_prev_in.fill(0.0)
        self._hp_prev_out.fill(0.0)
        self._lp_prev_out.fill(0.0)
        self.ym.reset()

# ------------------------------------------------------------------
    # YM2612 Register & Status Wrapper (Adds Hardware Timer A / Timer B)
    # ------------------------------------------------------------------
    def _ym_read_status(self) -> int:
        # Bit 7 = Busy (0 when ready), Bit 1 = Timer B overflow, Bit 0 = Timer A overflow
        return (self.ym.read_status() & 0xFC) | (self._timer_status & 0x03)

    def _ym_write(self, port: int, val: int) -> None:
        port &= 0x03
        val &= 0xFF
        if port == 0:
            self._ym_addr0 = val
        elif port == 1:
            reg = self._ym_addr0
            if reg == 0x24:
                self._timer_a_val = (self._timer_a_val & 0x003) | (val << 2)
            elif reg == 0x25:
                self._timer_a_val = (self._timer_a_val & 0x3FC) | (val & 0x03)
            elif reg == 0x26:
                self._timer_b_val = val
            elif reg == 0x27:
                if val & 0x10:
                    self._timer_status &= ~0x01
                if val & 0x20:
                    self._timer_status &= ~0x02
                if (val & 0x01) and not (self._timer_ctrl & 0x01):
                    self._timer_a_cnt = 1024 - self._timer_a_val
                if (val & 0x02) and not (self._timer_ctrl & 0x02):
                    self._timer_b_cnt = (256 - self._timer_b_val) * 16
                self._timer_ctrl = val
        self.ym.write(port, val)

    def _tick_timers(self, samples: int) -> None:
        if self._timer_ctrl & 0x01:
            self._timer_a_cnt -= samples
            while self._timer_a_cnt <= 0:
                if self._timer_ctrl & 0x04:
                    self._timer_status |= 0x01
                self._timer_a_cnt += max(1, 1024 - self._timer_a_val)

        if self._timer_ctrl & 0x02:
            self._timer_b_cnt -= samples
            while self._timer_b_cnt <= 0:
                if self._timer_ctrl & 0x08:
                    self._timer_status |= 0x02
                self._timer_b_cnt += max(16, (256 - self._timer_b_val) * 16)

    # ------------------------------------------------------------------
    # Z80 Memory Map ($0000-$FFFF)
    # ------------------------------------------------------------------
    def _z80_read(self, addr: int) -> int:
        addr &= 0xFFFF
        if addr < 0x4000:
            return self.z80_ram[addr & 0x1FFF]
        if addr < 0x6000:
            return self._ym_read_status()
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
            self._ym_write(addr & 0x03, val)
        elif addr < 0x6100:
            self.bank_reg = ((self.bank_reg >> 1) | ((val & 0x01) << 8)) & 0x1FF
        elif 0x7F00 <= addr < 0x8000:
            if 0x7F10 <= addr <= 0x7F17 and self.psg is not None:
                self.psg.write(val)
            else:
                self.bus.write8(0xC00000 | (addr & 0xFF), val)
        elif addr >= 0x8000:
            m68k_addr = ((self.bank_reg & 0x1FF) << 15) | (addr & 0x7FFF)
            self.bus.write8(m68k_addr, val)

    # ------------------------------------------------------------------
    # 68000 Bus Interface ($A00000-$A0FFFF -> offset 0x0000..0xFFFF)
    # ------------------------------------------------------------------
    def read8(self, offset: int) -> int:
        offset &= 0xFFFF
        if offset < 0x4000:
            return self.z80_ram[offset & 0x1FFF]
        if 0x4000 <= offset < 0x6000:
            return self._ym_read_status()
        return 0xFF

    def write8(self, offset: int, value: int) -> None:
        offset &= 0xFFFF
        value &= 0xFF
        if offset < 0x4000:
            self.z80_ram[offset & 0x1FFF] = value
        elif 0x4000 <= offset < 0x6000:
            self._ym_write(offset & 0x03, value)
        elif 0x6000 <= offset < 0x6100:
            self.bank_reg = ((self.bank_reg >> 1) | ((value & 0x01) << 8)) & 0x1FF
        elif 0x7F11 <= offset <= 0x7F17 and (offset & 1):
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

        sub_samples = (self._samples_per_sec / (60.0 * 262.0)) * 0.25
        for _ in range(4):
            if self.bus_req == 0 and self.reset == 1:
                if self._z80_int_pending and self.cpu.iff1:
                    self.cpu.halted = False
                    self.cpu.on_handle_active_int()
                    self.cpu.iff1 = 0
                    self.cpu.iff2 = 0
                    self._z80_int_pending = False
                self.cpu.ticks_to_stop = 57
                self.cpu.run()

            self._sample_accum += sub_samples
            n_samp = int(self._sample_accum)
            if n_samp > 0:
                self._sample_accum -= n_samp
                self._tick_timers(n_samp)
                if n_samp == 1:
                    self.ym.generate_into(self._one_sample_buf)
                    self._frame_chunks.append(self._one_sample_buf.copy())
                else:
                    chunk = np.zeros((n_samp, 2), dtype=np.int32)
                    self.ym.generate_into(chunk)
                    self._frame_chunks.append(chunk)

    def generate_stereo_samples(self, num_samples: int | None = None) -> NDArray[np.int16]:
        """Drains accumulated frame FM + DAC audio, removes DC offset, and resamples."""
        if num_samples is None:
            num_samples = self.samples_per_frame
        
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

        # First-order DC-blocking high-pass filter (y[n] = x[n] - x[n-1] + 0.996 * y[n-1])
        lp_alpha = np.float32(0.271)
        filtered = np.empty_like(resampled)
        prev_in = self._hp_prev_in
        prev_out = self._hp_prev_out
        lp_out = self._lp_prev_out
        
        for i in range(num_samples):
            cur_in = resampled[i]
            prev_out = cur_in - prev_in + 0.996 * prev_out
            prev_in = cur_in
            lp_out = lp_out + lp_alpha * (prev_out - lp_out)
            filtered[i] = lp_out
        
        self._hp_prev_in = prev_in
        self._hp_prev_out = prev_out
        self._lp_prev_out = lp_out


        return np.clip(filtered * 0.75, -32768, 32767).astype(np.int16)