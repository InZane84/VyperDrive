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


from __future__ import annotations
from pathlib import Path
from vyperdrive import vdp

pkg_dir = Path(vdp.__file__).resolve().parent

psg_code = """SN76489 Programmable Sound Generator (PSG) for Sega Genesis."""



import numpy as np
from numpy.typing import NDArray

# NTSC Color Subcarrier / 32 = 3,579,545 Hz / 32 = 111,860.78 Hz
PSG_CLOCK_HZ = 3_579_545.0 / 32.0
DEFAULT_SAMPLE_RATE = 44_100

# 4-bit logarithmic attenuation table (~2 dB per step; 0xF = silent)
_VOL_TABLE = np.array(
    [int(round(8191.0 * (10.0 ** (-0.1 * i)))) if i < 15 else 0 for i in range(16)],
    dtype=np.float32,
)


class SN76489:
    """Sample-accurate, single-pass vectorized SN76489 PSG for Sega Mega Drive."""

    def __init__(self, sample_rate: int = 48_000) -> None:
        self.sample_rate = sample_rate
        self.tone_regs = [0, 0, 0]
        self.noise_reg = 0
        self.vol_regs = [0x0F] * 4

        self._latched_chan = 0
        self._latched_is_vol = False

        self._tone_phase = [0.0, 0.0, 0.0]
        self._noise_phase = 0.0
        self._lfsr = 0x8000
        self.write_count = 0

        # Event log: list of (sample_index_in_frame, register_byte)
        self._events: list[tuple[int, int]] = []
        self._current_sample_offset = 0

    def set_scanline(self, line: int, samples_per_frame: int = 800) -> None:
        """Lightweight integer update (no NumPy calls) to timestamp mid-frame writes."""
        self._current_sample_offset = (line * samples_per_frame) // 262

    def write(self, val: int) -> None:
        """Queues a register write at the current sample offset."""
        val &= 0xFF
        self.write_count += 1
        self._events.append((self._current_sample_offset, val))

    def _apply_write(self, val: int) -> None:
        if val & 0x80:
            self._latched_chan = (val >> 5) & 0x03
            self._latched_is_vol = bool((val >> 4) & 0x01)
            data = val & 0x0F
            if self._latched_is_vol:
                self.vol_regs[self._latched_chan] = data
            elif self._latched_chan < 3:
                self.tone_regs[self._latched_chan] = (self.tone_regs[self._latched_chan] & 0x3F0) | data
            else:
                self.noise_reg = data & 0x07
                self._lfsr = 0x8000
        else:
            data = val & 0x3F
            if self._latched_is_vol:
                self.vol_regs[self._latched_chan] = data & 0x0F
            elif self._latched_chan < 3:
                self.tone_regs[self._latched_chan] = (self.tone_regs[self._latched_chan] & 0x00F) | (data << 4)
            else:
                self.noise_reg = data & 0x07
                self._lfsr = 0x8000

    def generate_samples(self, num_samples: int = 800) -> NDArray[np.int16]:
        """Synthesizes the full frame in slices split only when PSG registers actually change."""
        if not self._events:
            self._current_sample_offset = 0
            return self._synthesize_chunk(num_samples)

        out = np.empty(num_samples, dtype=np.int16)
        cursor = 0

        for event_idx, val in self._events:
            target = min(max(event_idx, cursor), num_samples)
            if target > cursor:
                out[cursor:target] = self._synthesize_chunk(target - cursor)
                cursor = target
            self._apply_write(val)

        if cursor < num_samples:
            out[cursor:num_samples] = self._synthesize_chunk(num_samples - cursor)

        self._events.clear()
        self._current_sample_offset = 0
        return out

    def _synthesize_chunk(self, num_samples: int) -> NDArray[np.int16]:
        """Synthesizes `num_samples` of signed 16-bit mono PCM audio at `self.sample_rate`."""
        mix = np.zeros(num_samples, dtype=np.float32)
        idx = np.arange(num_samples, dtype=np.float32)

        for ch in range(3):
            vol = _VOL_TABLE[self.vol_regs[ch]]
            period = self.tone_regs[ch]
            if vol == 0.0:
                continue
            if period == 0:
                period = 1024
            elif period == 1:
                continue

            cycles_per_sample = PSG_CLOCK_HZ / (2.0 * period * self.sample_rate)
            phases = self._tone_phase[ch] + idx * cycles_per_sample
            self._tone_phase[ch] = float((self._tone_phase[ch] + num_samples * cycles_per_sample) % 1.0)
            wave = np.where((phases % 1.0) < 0.5, vol, -vol)
            mix += wave

        noise_vol = _VOL_TABLE[self.vol_regs[3]]
        if noise_vol > 0.0:
            rate_bits = self.noise_reg & 0x03
            white_mode = bool((self.noise_reg >> 2) & 0x01)

            if rate_bits == 0:
                shift_hz = PSG_CLOCK_HZ / 32.0
            elif rate_bits == 1:
                shift_hz = PSG_CLOCK_HZ / 64.0
            elif rate_bits == 2:
                shift_hz = PSG_CLOCK_HZ / 128.0
            else:
                ch2_period = max(1, self.tone_regs[2])
                shift_hz = PSG_CLOCK_HZ / ch2_period

            shifts_per_sample = shift_hz / self.sample_rate
            total_shifts = int(self._noise_phase + num_samples * shifts_per_sample)
            if total_shifts > 0:
                lfsr = self._lfsr
                bits = np.empty(total_shifts + 1, dtype=np.float32)
                bits[0] = noise_vol if (lfsr & 1) else -noise_vol
                for s in range(1, total_shifts + 1):
                    feedback = ((lfsr ^ (lfsr >> 3)) & 1) if white_mode else (lfsr & 1)
                    lfsr = (lfsr >> 1) | (feedback << 15)
                    bits[s] = noise_vol if (lfsr & 1) else -noise_vol
                self._lfsr = lfsr

                sample_shift_idx = np.minimum(
                    (self._noise_phase + idx * shifts_per_sample).astype(np.int32),
                    total_shifts,
                )
                mix += bits[sample_shift_idx]
            else:
                mix += noise_vol if (self._lfsr & 1) else -noise_vol

            self._noise_phase = float((self._noise_phase + num_samples * shifts_per_sample) % 1.0)

        return np.clip(mix, -32768, 32767).astype(np.int16)