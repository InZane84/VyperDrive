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


import ctypes
import sys
import time
from pathlib import Path
import pickle
import zlib
from collections import deque

import machine68k
import numpy as np
import sdl2
import IPython

from vyperdrive.bus import GenesisBus
from vyperdrive.vdp import VDPDevice, VDPRenderer
from vyperdrive.psg import SN76489
from vyperdrive.fm import GenesisSoundSystem
from vyperdrive.overlay import VyperOverlay
from vyperdrive.sms import SMSSystem

# uv run python -m vyperdrive.boot_rom ~/emu/Columns\ 3\ \(U\).md

def build_vyperdrive_boot_logo(width: int = 320, height: int = 224, bg_fb: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Composites a procedural 16-bit Sega-style VYPERDRIVE logo onto bg_fb (or a dark gradient)."""    
    if bg_fb is not None:
        fb = bg_fb.copy()
        height, width, _ = fb.shape
    else:
        fb = np.zeros((height, width, 3), dtype=np.uint8)
        # Subtle dark obsidian-crimson vertical background gradient
        y_grad = np.linspace(0, 1, height, dtype=np.float32)[:, None]
        fb[:, :, 0] = (8 + 18 * (y_grad ** 1.8)).astype(np.uint8)
        fb[:, :, 1] = (6 + 4 * y_grad).astype(np.uint8)
        fb[:, :, 2] = (14 + 14 * (1.0 - y_grad)).astype(np.uint8)

    glyphs: dict[str, list[str]] = {
        "V": ["10001", "10001", "10001", "10001", "10001", "01010", "00100"],
        "Y": ["10001", "10001", "01010", "00100", "00100", "00100", "00100"],
        "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
        "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
        "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
        "D": ["11100", "10010", "10001", "10001", "10001", "10010", "11100"],
        "I": ["11111", "00100", "00100", "00100", "00100", "00100", "11111"],
    }

    text = "VYPERDRIVE"
    scale = max(2, width // 80)
    char_w, char_h = 5 * scale, 7 * scale
    spacing = max(2, scale)
    total_w = len(text) * char_w + (len(text) - 1) * spacing

    start_x = (width - total_w) // 2
    bottom_margin = max(28, height // 10)
    start_y = max(10, height - char_h - bottom_margin)

    mask = np.zeros((height, width), dtype=bool)
    for idx, ch in enumerate(text):
        rows = glyphs[ch]
        cx = start_x + idx * (char_w + spacing)
        for r_idx, row_str in enumerate(rows):
            for c_idx, bit in enumerate(row_str):
                if bit == "1":
                    y0 = start_y + r_idx * scale
                    x0 = cx + c_idx * scale
                    mask[y0 : y0 + scale, x0 : x0 + scale] = True

    # 1. Deep obsidian-crimson drop shadow
    sh_off = max(2, scale // 2)
    shadow = np.zeros_like(mask)
    shadow[sh_off:, sh_off:] = mask[:-sh_off, :-sh_off]
    fb[shadow] = (14, 4, 6)

    

    # 3. Armored crimson -> bright scarlet -> deep blood-red vertical scanline fill
    for row in range(char_h):
        y = start_y + row
        t = row / max(1, char_h - 1)
        highlight = max(0.0, 1.0 - abs(t - 0.28) * 1.45)
        r = int(145 + 110 * highlight)
        g = int(16 + 46 * (highlight ** 1.6))
        b = int(24 + 42 * (highlight ** 1.6))
        fb[y, mask[y]] = (np.clip(r, 0, 255), np.clip(g, 0, 255), np.clip(b, 0, 255))

    if bg_fb is not None:
        # Include all non-black artwork pixels (viper scales, fangs, cartridge) in the sheen mask
        fg_mask = bg_fb.max(axis=2) > 18
        sheen_mask = (fg_mask & ~shadow) | mask
        bg_fire_mask = ~(fg_mask | shadow | mask)
    else:
        sheen_mask = mask
        bg_fire_mask = ~mask

    return np.ascontiguousarray(fb), sheen_mask, bg_fire_mask

def build_vyper_fire_palette() -> np.ndarray:
    """Builds a 37-color PSX Doom fire LUT tuned to VyperDrive's obsidian-crimson & venom palette."""
    # Key stops: (heat_index, (R, G, B))
    stops = [
        (0,  (6, 2, 4)),        # Obsidian black base
        (6,  (38, 4, 10)),      # Dark dried blood
        (13, (115, 10, 22)),    # Deep crimson
        (20, (195, 22, 38)),    # Armored viper crimson
        (27, (245, 55, 52)),    # Bright scarlet flame
        (32, (255, 130, 85)),   # Hot coral-ember
        (35, (180, 240, 140)),  # Venom-tinged plasma core
        (36, (240, 255, 235)),  # White-hot fang tip
    ]
    lut = np.zeros((37, 3), dtype=np.uint8)
    for i in range(len(stops) - 1):
        idx0, c0 = stops[i]
        idx1, c1 = stops[i + 1]
        span = max(1, idx1 - idx0)
        for step in range(span + 1):
            t = step / span
            lut[idx0 + step] = (
                int(c0[0] + (c1[0] - c0[0]) * t),
                int(c0[1] + (c1[1] - c0[1]) * t),
                int(c0[2] + (c1[2] - c0[2]) * t),
            )
    return lut


class VyperDoomFire:
    """Vectorized PSX Doom cellular-automaton fire rendered at chunky 16-bit pixel resolution."""

    def __init__(self, out_w: int, out_h: int, pixel_scale: int = 4) -> None:
        self.out_w = out_w
        self.out_h = out_h
        self.scale = pixel_scale
        self.fw = max(16, out_w // pixel_scale)
        self.fh = max(16, out_h // pixel_scale)
        self.heat = np.zeros((self.fh, self.fw), dtype=np.int16)
        self.heat[-1, :] = 36  # Ignite bottom row
        self.palette = build_vyper_fire_palette()
        self.rng = np.random.default_rng()

    def step(self) -> np.ndarray:
        """Advances one frame of PSX Doom fire and returns an (out_h, out_w, 3) uint8 RGB image."""
        # Classic PSX Doom propagation: sample row below, decay by 0..3, drift left/right
        src = self.heat[1:, :]
        # Lower average decay (mostly 0 or 1, occasionally 2) so flames reach ~75-85% up the screen
        #decay = (self.rng.random(src.shape) < 0.35).astype(np.int16)
        r = self.rng.random(src.shape)
        decay = (r < 0.29).astype(np.int16) + (r < 0.04).astype(np.int16)
        
        # Turbulence: wider integer range (-2 to +2) creates bigger, more dynamic flame tongues
        # Add +1 or -1 bias to make flames lean right or left (e.g., integers(-1, 3) leans right)
        #wind = self.rng.integers(-2, +2, size=src.shape, dtype=np.int16)
        wind = self.rng.integers(-2, +2, size=src.shape, dtype=np.int16)

        cols = np.arange(self.fw, dtype=np.int16)[None, :]
        src_cols = np.clip(cols + wind, 0, self.fw - 1)
        rows = np.arange(src.shape[0], dtype=np.int16)[:, None]

        new_top = np.maximum(0, src[rows, src_cols] - decay)
        self.heat[:-1, :] = new_top
        self.heat[-1, :] = 36

        # Map heat indices -> RGB and upscale with nearest-neighbor for crisp 16-bit fire pixels
        fire_small = self.palette[self.heat]
        fire_up = np.repeat(np.repeat(fire_small, self.scale, axis=0), self.scale, axis=1)
        return fire_up[: self.out_h, : self.out_w]

def render_boot_logo_frame(
    base_fb: np.ndarray, mask: np.ndarray, diag_grid: np.ndarray, frame: int
) -> np.ndarray:
    """Sweeps a bright diagonal metallic highlight across the masked VYPERDRIVE letters."""
    out = base_fb.copy()
    h, w, _ = out.shape
    span = float(w + h * 0.85)

    # Sweep across the full width over 90 frames (~1.5s), then pause briefly before repeating
    sweep_frames = 165
    pause_frames = 125
    cycle = frame % (sweep_frames + pause_frames)
    if cycle < sweep_frames:
        sweep_pos = -60.0 + (cycle / float(sweep_frames)) * (span + 120.0)
        dist = np.abs(diag_grid - sweep_pos)
        band_width = max(12.0, w * 0.028)
        sheen = np.exp(-0.5 * (dist / band_width) ** 2)
        active = mask & (sheen > 0.02)
        if np.any(active):
            base_px = out[active].astype(np.float32)
            # Bright steel-silver / warm-crimson metallic glint over the crimson lettering
            luma = np.clip(base_px.max(axis=1, keepdims=True) / 200.0, 0.25, 1.0)
            boost = sheen[active, None] * luma * np.array([150.0, 195.0, 200.0], dtype=np.float32)
            out[active] = np.minimum(255.0, base_px + boost).astype(np.uint8)

    return np.ascontiguousarray(out)

# ---------------------------------------------------------------------------
# 1. Lightweight BusDevice wrappers for GenesisBus
# ---------------------------------------------------------------------------
class ROMDevice:
    def __init__(self, rom_bytes: bytes) -> None:
        # Support up to 8 MB (16 x 512 KB banks) for SSF2 (5 MB) and large hacks
        size = max(0x400000, ((len(rom_bytes) + 0x7FFFF) // 0x80000) * 0x80000)
        self.data = bytearray(size)
        self.data[:] = b"\xFF" * size
        self.data[: len(rom_bytes)] = rom_bytes
        self.banks = [0, 1, 2, 3, 4, 5, 6, 7]  # Eight 512 KB slots

    def write_bank(self, slot: int, bank: int) -> None:
        if 1 <= slot <= 7:
            self.banks[slot] = bank & 0x3F

    def _translate(self, offset: int) -> int:
        slot = (offset >> 19) & 0x07
        return (self.banks[slot] << 19) | (offset & 0x7FFFF)

    def read8(self, offset: int) -> int:
        return self.data[self._translate(offset)]

    def write8(self, offset: int, value: int) -> None:
        pass

    def read16(self, offset: int) -> int:
        addr = self._translate(offset)
        return (self.data[addr] << 8) | self.data[addr + 1]

    def write16(self, offset: int, value: int) -> None:
        pass

class SRAMDevice:
    def __init__(self, save_path: Path | None = None, enabled_by_default: bool = True) -> None:
        self.ram = bytearray(0x10000)  # 64 KB SRAM window ($200000-$20FFFF)
        self.enabled = enabled_by_default
        self.write_protect = False
        self.save_path = save_path
        self.dirty = False
        if save_path and save_path.exists():
            data = save_path.read_bytes()
            self.ram[: min(len(data), len(self.ram))] = data[: len(self.ram)]

    def save(self) -> None:
        if self.save_path is not None and self.dirty:
            self.save_path.write_bytes(self.ram)
            self.dirty = False
            #print(f"[SRAM] Saved: {self.save_path.name}")

    def read8(self, offset: int) -> int:
        return self.ram[offset & 0xFFFF]

    def write8(self, offset: int, value: int) -> None:
        if not self.write_protect:
            idx = offset & 0xFFFF
            val = value & 0xFF
            if self.ram[idx] != val:
                self.ram[idx] = val
                self.dirty = True

    def read16(self, offset: int) -> int:
        o = offset & 0xFFFE
        return (self.ram[o] << 8) | self.ram[o + 1]

    def write16(self, offset: int, value: int) -> None:
        if not self.write_protect:
           self.write8(offset, (value >> 8) & 0xFF)
           self.write8(offset + 1, value & 0xFF) 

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
    """Mega Drive I/O Controller ($A10000-$A1001F) with 3-button & 6-button TH state machine."""

    def __init__(self, six_button: bool = True) -> None:
        self.six_button = six_button
        # Active-low 12-bit pad state (8-bit writes like 0xFF keep X/Y/Z/Mode unpressed via | 0xF00 on read):
        # Bits 7..0: Start, A, C, B, Right, Left, Down, Up
        # Bits 11..8: Mode, X, Y, Z
        self.pad1_state = 0xFFF
        self.regs = bytearray([
            0xA0,  # 0x00: Version (Overseas USA/NTSC=0x80 | No MegaCD=0x20)
            0x00,  # 0x01: Port A Data ($A10003)
            0x00,  # 0x02: Port B Data ($A10005)
            0x00,  # 0x03: Port C Data ($A10007)
            0x00,  # 0x04: Port A Ctrl ($A10009)
            0x00,  # 0x05: Port B Ctrl ($A1000B)
            0x00,  # 0x06: Port C Ctrl ($A1000D)
            0xFF,  # 0x07: Port A TxData ($A1000F)
            0x00,  # 0x08: Port A RxData ($A10011)
            0x00,  # 0x09: Port A S-Ctrl ($A10013)
            0xFF,  # 0x0A: Port B TxData ($A10015)
            0x00,  # 0x0B: Port B RxData ($A10017)
            0x00,  # 0x0C: Port B S-Ctrl ($A10019)
            0xFB,  # 0x0D: Port C TxData ($A1001B)
            0x00,  # 0x0E: Port C RxData ($A1001D)
            0x00,  # 0x0F: Port C S-Ctrl ($A1001F)
        ])
        self._th_prev = 1
        self._th_counter = 0
        self._th_timeout = 0

    # --- Backwards-compatible properties for existing code & save states ---
    @property
    def pad1_th(self) -> int:
        return self.regs[0x01] & 0x40

    @pad1_th.setter
    def pad1_th(self, value: int) -> None:
        self.regs[0x01] = (self.regs[0x01] & ~0x40) | (value & 0x40)
        self._update_th_edge()

    @property
    def ctrl1(self) -> int:
        return self.regs[0x04]

    @ctrl1.setter
    def ctrl1(self, value: int) -> None:
        self.regs[0x04] = value & 0xFF
        self._update_th_edge()

    @property
    def ctrl2(self) -> int:
        return self.regs[0x05]

    @ctrl2.setter
    def ctrl2(self, value: int) -> None:
        self.regs[0x05] = value & 0xFF

    # --- 6-Button TH Edge Counter & Timeout ---
    def _effective_th(self) -> int:
        # TH pin is driven by Port A Data bit 6 if Ctrl bit 6 is output, else pulled high (1)
        return ((self.regs[0x01] >> 6) & 1) if (self.regs[0x04] & 0x40) else 1

    def _update_th_edge(self) -> None:
        th = self._effective_th()
        if self.six_button and self._th_prev == 0 and th == 1:
            self._th_counter = (self._th_counter + 1) & 0x07
            self._th_timeout = 25  # ~25 scanlines (~1.6 ms) hardware counter reset timeout
        self._th_prev = th

    def step_scanline(self) -> None:
        """Resets the 6-button TH toggle counter after ~1.6 ms of idle TH inactivity."""
        if self._th_timeout > 0:
            self._th_timeout -= 1
            if self._th_timeout == 0:
                self._th_counter = 0

    def _read_pad1_pins(self) -> int:
        th = self._effective_th()
        # Ensure upper 4 bits (Mode/X/Y/Z) default to unpressed (1) if main loop writes an 8-bit pad_state
        s = self.pad1_state if self.pad1_state > 0xFF else (0xF00 | self.pad1_state)
        step = self._th_counter if self.six_button else 0

        if th == 1:
            if step == 6:
                # 4th TH=1 phase: 0 1 C B Mode X Y Z
                return 0x40 | (s & 0x30) | ((s >> 8) & 0x0F)
            # Standard TH=1 phase: 0 1 C B R L D U
            return 0x40 | (s & 0x3F)
        else:
            if step == 5:
                # 3rd TH=0 phase: 0 0 Start A 0 0 0 0 (6-button detection signature)
                return (s >> 2) & 0x30
            if step == 7:
                # 4th TH=0 phase: 0 0 Start A 1 1 1 1
                return ((s >> 2) & 0x30) | 0x0F
            # Standard TH=0 phase: 0 0 Start A 0 0 D U
            return ((s >> 2) & 0x30) | (s & 0x03)

    # --- 68000 Bus Interface ($A10000-$A1001F) ---
    def read8(self, offset: int) -> int:
        idx = (offset & 0x1F) >> 1
        if idx in (0x01, 0x02, 0x03):
            # Genesis Plus GX: output pins + bit 7 return latched Data value; input pins read controller
            mask = 0x80 | self.regs[idx + 3]
            pins = self._read_pad1_pins() if idx == 0x01 else 0x7F
            return (self.regs[idx] & mask) | (pins & ~mask)
        return self.regs[idx]

    def write8(self, offset: int, value: int) -> None:
        idx = (offset & 0x1F) >> 1
        value &= 0xFF
        if idx in (0x01, 0x02, 0x03):        # Port A/B/C Data
            self.regs[idx] = value
            if idx == 0x01:
                self._update_th_edge()
        elif idx in (0x04, 0x05, 0x06):      # Port A/B/C Ctrl
            self.regs[idx] = value
            if idx == 0x04:
                self._update_th_edge()
        elif idx in (0x07, 0x0A, 0x0D):      # Port A/B/C TxData
            self.regs[idx] = value
        elif idx in (0x09, 0x0C, 0x0F):      # Port A/B/C S-Ctrl (lower 3 bits read-only)
            self.regs[idx] = value & 0xF8

    def read16(self, offset: int) -> int:
        val = self.read8(offset)
        return (val << 8) | val

    def write16(self, offset: int, value: int) -> None:
        # Mega Drive I/O chip sits on D7..D0 (odd byte of 16-bit write)
        self.write8(offset, value & 0xFF)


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
    rom: ROMDevice,
    work_ram: WorkRAMDevice,
    sram: SRAMDevice
) -> None:
    """Binds the full 24-bit address space of machine68k with O(1) ROM/RAM fast-paths."""
    wram = work_ram.ram
    r8_tbl: list = [None] * 256
    r16_tbl: list = [None] * 256
    w8_tbl: list = [None] * 256
    w16_tbl: list = [None] * 256

    if len(rom.data) <= 0x400000:
        raw = bytes(rom.data)
        rom_r8 = raw.__getitem__

        def rom_r16(addr: int) -> int:
            word = (raw[addr] << 8) | raw[addr + 1]
            # Convert STOP #imm (0x4E72) -> MOVE #imm, SR (0x46FC) so machine68k doesn't deadlock
            if word == 0x4E72 and addr + 3 < len(raw):
                imm = (raw[addr + 2] << 8) | raw[addr + 3]
                if (imm & 0x58E0) == 0:
                    return 0x46FC
            return word
    else:
        rom_r8 = rom.read8

        def rom_r16(addr: int) -> int:
            word = rom.read16(addr)
            if word == 0x4E72:
                imm = rom.read16(addr + 2)
                if (imm & 0x58E0) == 0:
                    return 0x46FC
            return word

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

    if sram is not None:
        r8_tbl[0x20] = lambda addr: sram.read8(addr) if sram.enabled else rom_r8(addr)
        r16_tbl[0x20] = lambda addr: sram.read16(addr) if sram.enabled else rom_r16(addr)
        w8_tbl[0x20] = lambda addr, val: sram.write8(addr, val) if sram.enabled else None
        w16_tbl[0x20] = lambda addr, val: sram.write16(addr, val) if sram.enabled else None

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


_cpu_saved_isp: dict[int, int] = {}

def trigger_m68k_irq(cpu: machine68k.CPU, bus: GenesisBus, level: int) -> bool:
    """Emulates an M68000 autovectored hardware interrupt (levels 1-7)."""
    sr = cpu.r_sr()
    mask = (sr >> 8) & 0x07
    if level != 7 and level <= mask:
        return False

    pc = cpu.r_pc()
    in_user_mode = (sr & 0x2000) == 0

    if in_user_mode:
        # Capture User SP before w_sr() clobbers USP/ISP in machine68k!
        usp = cpu.r_sp()
        isp = _cpu_saved_isp.get(id(cpu), 0xFFFFFC00)
    else:
        usp = cpu.r_usp()
        isp = cpu.r_sp()

    # Push 6-byte M68000 exception frame onto Supervisor Stack (ISP)
    isp = (isp - 6) & 0xFFFFFFFF
    bus.write16(isp, sr & 0xFFFF)
    bus.write16(isp + 2, (pc >> 16) & 0xFFFF)
    bus.write16(isp + 4, pc & 0xFFFF)

    # Switch to Supervisor Mode, then explicitly restore BOTH ISP and USP
    new_sr = (sr & 0x78FF) | 0x2000 | ((level & 0x07) << 8)
    cpu.w_sr(new_sr)
    cpu.w_isp(isp)
    cpu.w_sp(isp)
    cpu.w_usp(usp)
    _cpu_saved_isp[id(cpu)] = isp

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
    #vdp._line_start_cycles = 0
    #vdp.get_line_cycles = lambda: mach.get_cycles() - vdp._line_start_cycles
    bind_genesis_bus(mach.mem, bus, rom, work_ram)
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
            #vdp._line_start_cycles = mach.get_cycles()
            mach.execute(488)
            if vdp.pending_vint:
                vdp.pending_vint = False
                trigger_m68k_irq(cpu, bus, 6)
            z80.step_scanline(line)
            psg.set_scanline(line, FRAME_SAMPLES)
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
            '''print(
                f"Frame {frame:4d} ({fps:5.1f} FPS) | PC=0x{pc:06X} SR=0x{sr:04X} | "
                f"Display={disp} V-Int={vint} PlaneA=0x{vdp.regs.plane_a_addr:04X}"
            )'''


class SysCtrlDevice:
    """Handles $A10020-$A1FFFF: Z80 BusReq ($A11100), Z80 Reset ($A11200), and TMSS ($A14000)."""

    def __init__(self, z80_sys: GenesisSoundSystem,
                 rom_dev: ROMDevice | None = None,
                 sram_dev: SRAMDevice | None = None) -> None:
        
        self.z80 = z80_sys
        self.tmss = bytearray(4)
        self.rom = rom_dev
        self.sram = sram_dev

    def read8(self, offset: int) -> int:
        addr = 0xA10000 | (offset & 0xFFFF)
        if addr == 0xA11100:
            # Bit 0: 0 = Z80 bus granted to 68K, 1 = Z80 running
            return 0x00 if (self.z80.bus_req or not self.z80.reset) else 0x01
        if addr == 0xA11200:
            return 0x01 if self.z80.reset else 0x00
        return 0x00

    def write8(self, offset: int, value: int) -> None:
        addr = 0xA10000 | (offset & 0xFFFF)
        value &= 0xFF
        if addr == 0xA11100:
            self.z80.bus_req = value & 0x01
        elif addr == 0xA11200:
            new_reset = value & 0x01
            if not self.z80.reset and new_reset:
                self.z80.reset_z80()
            self.z80.reset = new_reset
        elif 0xA14000 <= addr <= 0xA14003:
            self.tmss[addr & 0x03] = value
        elif addr == 0xA130F1 and self.sram is not None:
            self.sram.enabled = bool(value & 0x01)
            self.sram.write_protect = bool(value & 0x02)
        elif 0xA130F3 <= addr <= 0xA130FF and (addr & 1) and self.rom is not None:
            slot = (addr - 0xA130F1) >> 1  # 0xF3->1, 0xF5->2, ..., 0xFF->7
            self.rom.write_bank(slot, value)

    def read16(self, offset: int) -> int:
        return (self.read8(offset) << 8) | self.read8(offset + 1)

    def write16(self, offset: int, value: int) -> None:
        self.write8(offset, (value >> 8) & 0xFF)
        self.write8(offset + 1, value & 0xFF)

_M68K_REGS = [
    machine68k.Register.D0, machine68k.Register.D1, machine68k.Register.D2, machine68k.Register.D3,
    machine68k.Register.D4, machine68k.Register.D5, machine68k.Register.D6, machine68k.Register.D7,
    machine68k.Register.A0, machine68k.Register.A1, machine68k.Register.A2, machine68k.Register.A3,
    machine68k.Register.A4, machine68k.Register.A5, machine68k.Register.A6, machine68k.Register.A7,
]

def serialize_state(
    rom: ROMDevice,
    work_ram: WorkRAMDevice,
    sram: SRAMDevice | None,
    io_ports: IOPortsDevice,
    vdp: VDPDevice,
    psg: SN76489,
    z80_sys: GenesisSoundSystem,
    sys_ctrl: SysCtrlDevice,
    cpu: machine68k.CPU,
    compress_level: int = 3,
) -> bytes:
    zcpu = z80_sys.cpu
    state = {
        "version": 1,
        "rom_banks": list(rom.banks),
        "wram": bytes(work_ram.ram),
        "sram": {
            "ram": bytes(sram.ram),
            "enabled": sram.enabled,
            "write_protect": sram.write_protect,
        } if sram is not None else None,
        "io": {
            "pad1_state": io_ports.pad1_state,
            "pad1_th": io_ports.pad1_th,
        },
        "sys_ctrl": {
            "tmss": bytes(sys_ctrl.tmss),
        },
        "m68k": {
            "regs": [cpu.r_reg(r) for r in _M68K_REGS],
            "pc": cpu.r_pc(),
            "sr": cpu.r_sr(),
            "usp": cpu.r_usp(),
            "isp": cpu.r_isp(),
            "saved_isp": _cpu_saved_isp.get(id(cpu), 0xFFFFFC00),
        },
        "vdp": {
            "vram": bytes(vdp.vram.buf),
            "cram": bytes(vdp.cram.buf),
            "vsram": bytes(vdp.vsram.buf),
            "regs": bytes(vdp.regs._regs),
            "status": vdp.status._raw,
            "cmd": vdp.cmd._raw,
            "pending_second_word": vdp.pending_second_word,
            "pending_dma_fill": vdp.pending_dma_fill,
            "pending_vint": vdp.pending_vint,
            "target": vdp.target,
            "addr": vdp.addr,
            "scanline": vdp.scanline,
            "h_counter": vdp.h_counter,
            "hint_counter": vdp._hint_counter,
        },
        "psg": {
            "tone_regs": list(psg.tone_regs),
            "noise_reg": psg.noise_reg,
            "vol_regs": list(psg.vol_regs),
            "latched_chan": psg._latched_chan,
            "latched_is_vol": psg._latched_is_vol,
            "tone_phase": list(psg._tone_phase),
            "noise_phase": psg._noise_phase,
            "lfsr": psg._lfsr,
        },
        "z80": {
            "ram": bytes(z80_sys.z80_ram),
            "bus_req": z80_sys.bus_req,
            "reset": z80_sys.reset,
            "int_pending": z80_sys._z80_int_pending,
            "bank_reg": z80_sys.bank_reg,
            "ym_addr0": z80_sys._ym_addr0,
            "timer_a_val": z80_sys._timer_a_val,
            "timer_b_val": z80_sys._timer_b_val,
            "timer_ctrl": z80_sys._timer_ctrl,
            "timer_a_cnt": z80_sys._timer_a_cnt,
            "timer_b_cnt": z80_sys._timer_b_cnt,
            "timer_status": z80_sys._timer_status,
            "pc": zcpu.pc,
            "sp": zcpu.sp,
            "af": zcpu.af,
            "bc": zcpu.bc,
            "de": zcpu.de,
            "hl": zcpu.hl,
            "af_alt": getattr(zcpu, "af_", 0),
            "bc_alt": getattr(zcpu, "bc_", 0),
            "de_alt": getattr(zcpu, "de_", 0),
            "hl_alt": getattr(zcpu, "hl_", 0),
            "ix": zcpu.ix,
            "iy": zcpu.iy,
            "iff1": zcpu.iff1,
            "iff2": zcpu.iff2,
            "halted": zcpu.halted,
        },
    }
    return zlib.compress(pickle.dumps(state, protocol=pickle.HIGHEST_PROTOCOL), level=compress_level)


def deserialize_state(
    blob: bytes,
    rom: ROMDevice,
    work_ram: WorkRAMDevice,
    sram: SRAMDevice | None,
    io_ports: IOPortsDevice,
    vdp: VDPDevice,
    psg: SN76489,
    z80_sys: GenesisSoundSystem,
    sys_ctrl: SysCtrlDevice,
    cpu: machine68k.CPU,
) -> None:
    state = pickle.loads(zlib.decompress(blob))

    rom.banks[:] = state["rom_banks"]
    work_ram.ram[:] = state["wram"]

    if sram is not None and state["sram"] is not None:
        sram.ram[:] = state["sram"]["ram"]
        sram.enabled = state["sram"]["enabled"]
        sram.write_protect = state["sram"]["write_protect"]
        sram.dirty = True

    io_ports.pad1_state = state["io"]["pad1_state"]
    io_ports.pad1_th = state["io"]["pad1_th"]
    sys_ctrl.tmss[:] = state["sys_ctrl"]["tmss"]

    m = state["m68k"]
    for reg_enum, val in zip(_M68K_REGS, m["regs"]):
        cpu.w_reg(reg_enum, val)
    cpu.w_sr(m["sr"])
    cpu.w_usp(m["usp"])
    cpu.w_isp(m["isp"])
    cpu.w_sp(m["isp"] if (m["sr"] & 0x2000) else m["usp"])
    cpu.w_pc(m["pc"])
    _cpu_saved_isp[id(cpu)] = m["saved_isp"]

    v = state["vdp"]
    vdp.vram.buf[:] = v["vram"]
    vdp.cram.buf[:] = v["cram"]
    vdp.vsram.buf[:] = v["vsram"]
    vdp.regs._regs[:] = v["regs"]
    vdp.cram.dirty = True
    vdp.status._raw = v["status"]
    vdp.cmd._raw = v["cmd"]
    vdp.pending_second_word = v["pending_second_word"]
    vdp.pending_dma_fill = v["pending_dma_fill"]
    vdp.pending_vint = v["pending_vint"]
    vdp.target = v["target"]
    vdp.addr = v["addr"]
    vdp.scanline = v["scanline"]
    vdp.h_counter = v["h_counter"]
    vdp._hint_counter = v["hint_counter"]

    p = state["psg"]
    psg.tone_regs[:] = p["tone_regs"]
    psg.noise_reg = p["noise_reg"]
    psg.vol_regs[:] = p["vol_regs"]
    psg._latched_chan = p["latched_chan"]
    psg._latched_is_vol = p["latched_is_vol"]
    psg._tone_phase[:] = p["tone_phase"]
    psg._noise_phase = p["noise_phase"]
    psg._lfsr = p["lfsr"]
    psg._events.clear()

    z = state["z80"]
    z80_sys.z80_ram[:] = z["ram"]
    z80_sys.bus_req = z["bus_req"]
    z80_sys.reset = z["reset"]
    z80_sys._z80_int_pending = z["int_pending"]
    z80_sys.bank_reg = z["bank_reg"]
    z80_sys._ym_addr0 = z["ym_addr0"]
    z80_sys._timer_a_val = z["timer_a_val"]
    z80_sys._timer_b_val = z["timer_b_val"]
    z80_sys._timer_ctrl = z["timer_ctrl"]
    z80_sys._timer_a_cnt = z["timer_a_cnt"]
    z80_sys._timer_b_cnt = z["timer_b_cnt"]
    z80_sys._timer_status = z["timer_status"]
    z80_sys._frame_chunks.clear()

    zcpu = z80_sys.cpu
    zcpu.pc = z["pc"]
    zcpu.sp = z["sp"]
    zcpu.af = z["af"]
    zcpu.bc = z["bc"]
    zcpu.de = z["de"]
    zcpu.hl = z["hl"]
    for attr_base, key in (("af", "af_alt"), ("bc", "bc_alt"), ("de", "de_alt"), ("hl", "hl_alt")):
        if hasattr(zcpu, f"{attr_base}_"):
            setattr(zcpu, f"{attr_base}_", z[key])
    zcpu.ix = z["ix"]
    zcpu.iy = z["iy"]
    zcpu.iff1 = z["iff1"]
    zcpu.iff2 = z["iff2"]
    zcpu.halted = z["halted"]


def save_emulator_state(
    state_path: Path,
    rom: ROMDevice,
    work_ram: WorkRAMDevice,
    sram: SRAMDevice | None,
    io_ports: IOPortsDevice,
    vdp: VDPDevice,
    psg: SN76489,
    z80_sys: GenesisSoundSystem,
    sys_ctrl: SysCtrlDevice,
    cpu: machine68k.CPU,
) -> None:
    compressed = serialize_state(
        rom, work_ram, sram, io_ports, vdp, psg, z80_sys, sys_ctrl, cpu, compress_level=3
    )
    state_path.write_bytes(compressed)
    print(f"[STATE] Saved -> {state_path.name} ({len(compressed)} bytes)")


def load_emulator_state(
    state_path: Path,
    rom: ROMDevice,
    work_ram: WorkRAMDevice,
    sram: SRAMDevice | None,
    io_ports: IOPortsDevice,
    vdp: VDPDevice,
    psg: SN76489,
    z80_sys: GenesisSoundSystem,
    sys_ctrl: SysCtrlDevice,
    cpu: machine68k.CPU,
) -> bool:
    if not state_path.exists():
        print(f"[STATE] No save state found: {state_path.name}")
        return False
    deserialize_state(
        state_path.read_bytes(), rom, work_ram, sram, io_ports, vdp, psg, z80_sys, sys_ctrl, cpu
    )
    print(f"[STATE] Loaded <- {state_path.name}")
    return True

def _save_emulator_state(
    state_path: Path,
    rom: ROMDevice,
    work_ram: WorkRAMDevice,
    sram: SRAMDevice | None,
    io_ports: IOPortsDevice,
    vdp: VDPDevice,
    psg: SN76489,
    z80_sys: GenesisSoundSystem,
    sys_ctrl: SysCtrlDevice,
    cpu: machine68k.CPU,
) -> None:
    zcpu = z80_sys.cpu
    state = {
        "version": 1,
        "rom_banks": list(rom.banks),
        "wram": bytes(work_ram.ram),
        "sram": {
            "ram": bytes(sram.ram),
            "enabled": sram.enabled,
            "write_protect": sram.write_protect,
        } if sram is not None else None,
        "io": {
            "pad1_state": io_ports.pad1_state,
            "pad1_th": io_ports.pad1_th,
        },
        "sys_ctrl": {
            "tmss": bytes(sys_ctrl.tmss),
        },
        "m68k": {
            "regs": [cpu.r_reg(r) for r in _M68K_REGS],
            "pc": cpu.r_pc(),
            "sr": cpu.r_sr(),
            "usp": cpu.r_usp(),
            "isp": cpu.r_isp(),
            "saved_isp": _cpu_saved_isp.get(id(cpu), 0xFFFFFC00),
        },
        "vdp": {
            "vram": bytes(vdp.vram.buf),
            "cram": bytes(vdp.cram.buf),
            "vsram": bytes(vdp.vsram.buf),
            "regs": bytes(vdp.regs._regs),
            "status": vdp.status._raw,
            "cmd": vdp.cmd._raw,
            "pending_second_word": vdp.pending_second_word,
            "pending_dma_fill": vdp.pending_dma_fill,
            "pending_vint": vdp.pending_vint,
            "target": vdp.target,
            "addr": vdp.addr,
            "scanline": vdp.scanline,
            "h_counter": vdp.h_counter,
            "hint_counter": vdp._hint_counter,
        },
        "psg": {
            "tone_regs": list(psg.tone_regs),
            "noise_reg": psg.noise_reg,
            "vol_regs": list(psg.vol_regs),
            "latched_chan": psg._latched_chan,
            "latched_is_vol": psg._latched_is_vol,
            "tone_phase": list(psg._tone_phase),
            "noise_phase": psg._noise_phase,
            "lfsr": psg._lfsr,
        },
        "z80": {
            "ram": bytes(z80_sys.z80_ram),
            "bus_req": z80_sys.bus_req,
            "reset": z80_sys.reset,
            "int_pending": z80_sys._z80_int_pending,
            "bank_reg": z80_sys.bank_reg,
            "ym_addr0": z80_sys._ym_addr0,
            "timer_a_val": z80_sys._timer_a_val,
            "timer_b_val": z80_sys._timer_b_val,
            "timer_ctrl": z80_sys._timer_ctrl,
            "timer_a_cnt": z80_sys._timer_a_cnt,
            "timer_b_cnt": z80_sys._timer_b_cnt,
            "timer_status": z80_sys._timer_status,
            "pc": zcpu.pc,
            "sp": zcpu.sp,
            "af": zcpu.af,
            "bc": zcpu.bc,
            "de": zcpu.de,
            "hl": zcpu.hl,
            "af_alt": getattr(zcpu, "af_", 0),
            "bc_alt": getattr(zcpu, "bc_", 0),
            "de_alt": getattr(zcpu, "de_", 0),
            "hl_alt": getattr(zcpu, "hl_", 0),
            "ix": zcpu.ix,
            "iy": zcpu.iy,
            "iff1": zcpu.iff1,
            "iff2": zcpu.iff2,
            "halted": zcpu.halted,
        },
    }
    compressed = zlib.compress(pickle.dumps(state, protocol=pickle.HIGHEST_PROTOCOL), level=3)
    state_path.write_bytes(compressed)
    print(f"[STATE] Saved -> {state_path.name} ({len(compressed)} bytes)")


def _load_emulator_state(
    state_path: Path,
    rom: ROMDevice,
    work_ram: WorkRAMDevice,
    sram: SRAMDevice | None,
    io_ports: IOPortsDevice,
    vdp: VDPDevice,
    psg: SN76489,
    z80_sys: GenesisSoundSystem,
    sys_ctrl: SysCtrlDevice,
    cpu: machine68k.CPU,
) -> bool:
    if not state_path.exists():
        print(f"[STATE] No save state found: {state_path.name}")
        return False

    state = pickle.loads(zlib.decompress(state_path.read_bytes()))

    rom.banks[:] = state["rom_banks"]
    work_ram.ram[:] = state["wram"]

    if sram is not None and state["sram"] is not None:
        sram.ram[:] = state["sram"]["ram"]
        sram.enabled = state["sram"]["enabled"]
        sram.write_protect = state["sram"]["write_protect"]
        sram.dirty = True

    io_ports.pad1_state = state["io"]["pad1_state"]
    io_ports.pad1_th = state["io"]["pad1_th"]
    sys_ctrl.tmss[:] = state["sys_ctrl"]["tmss"]

    m = state["m68k"]
    for reg_enum, val in zip(_M68K_REGS, m["regs"]):
        cpu.w_reg(reg_enum, val)
    cpu.w_sr(m["sr"])
    cpu.w_usp(m["usp"])
    cpu.w_isp(m["isp"])
    if m["sr"] & 0x2000:
        cpu.w_sp(m["isp"])
    else:
        cpu.w_sp(m["usp"])
    cpu.w_pc(m["pc"])
    _cpu_saved_isp[id(cpu)] = m["saved_isp"]

    v = state["vdp"]
    vdp.vram.buf[:] = v["vram"]
    vdp.cram.buf[:] = v["cram"]
    vdp.vsram.buf[:] = v["vsram"]
    vdp.regs._regs[:] = v["regs"]
    vdp.cram.dirty = True
    vdp.status._raw = v["status"]
    vdp.cmd._raw = v["cmd"]
    vdp.pending_second_word = v["pending_second_word"]
    vdp.pending_dma_fill = v["pending_dma_fill"]
    vdp.pending_vint = v["pending_vint"]
    vdp.target = v["target"]
    vdp.addr = v["addr"]
    vdp.scanline = v["scanline"]
    vdp.h_counter = v["h_counter"]
    vdp._hint_counter = v["hint_counter"]

    p = state["psg"]
    psg.tone_regs[:] = p["tone_regs"]
    psg.noise_reg = p["noise_reg"]
    psg.vol_regs[:] = p["vol_regs"]
    psg._latched_chan = p["latched_chan"]
    psg._latched_is_vol = p["latched_is_vol"]
    psg._tone_phase[:] = p["tone_phase"]
    psg._noise_phase = p["noise_phase"]
    psg._lfsr = p["lfsr"]
    psg._events.clear()

    z = state["z80"]
    z80_sys.z80_ram[:] = z["ram"]
    z80_sys.bus_req = z["bus_req"]
    z80_sys.reset = z["reset"]
    z80_sys._z80_int_pending = z["int_pending"]
    z80_sys.bank_reg = z["bank_reg"]
    z80_sys._ym_addr0 = z["ym_addr0"]
    z80_sys._timer_a_val = z["timer_a_val"]
    z80_sys._timer_b_val = z["timer_b_val"]
    z80_sys._timer_ctrl = z["timer_ctrl"]
    z80_sys._timer_a_cnt = z["timer_a_cnt"]
    z80_sys._timer_b_cnt = z["timer_b_cnt"]
    z80_sys._timer_status = z["timer_status"]
    z80_sys._frame_chunks.clear()

    zcpu = z80_sys.cpu
    zcpu.pc = z["pc"]
    zcpu.sp = z["sp"]
    zcpu.af = z["af"]
    zcpu.bc = z["bc"]
    zcpu.de = z["de"]
    zcpu.hl = z["hl"]
    if hasattr(zcpu, "af_"):
        zcpu.af_ = z["af_alt"]
        zcpu.bc_ = z["bc_alt"]
        zcpu.de_ = z["de_alt"]
        zcpu.hl_ = z["hl_alt"]
    zcpu.ix = z["ix"]
    zcpu.iy = z["iy"]
    zcpu.iff1 = z["iff1"]
    zcpu.iff2 = z["iff2"]
    zcpu.halted = z["halted"]

    print(f"[STATE] Loaded <- {state_path.name}")
    return True

def debug_break(ns: dict):
    mach = ns.get("mach")
    
    def regs():
        if not mach:
            return
        for i in range(8):
            d = mach.cpu.r_reg(i)
            a = mach.cpu.r_reg(i + 8)
            print(f"D{i}: {d:08X}   A{i}: {a:08X}")
        print(f"PC: {mach.cpu.r_reg(16):08X}   SR: {mach.cpu.r_reg(17):04X}")

    def dump(addr, length=64):
        bus = ns.get("bus")
        if not bus:
            return
        data = [bus.read8(addr + i) for i in range(length)]
        for row in range(0, len(data), 16):
            chunk = data[row:row+16]
            hex_str = " ".join(f"{b:02X}" for b in chunk)
            print(f"{addr + row:06X}: {hex_str}")

    env = dict(ns)
    env["regs"] = regs
    env["dump"] = dump

    IPython.embed(
        banner1="\n=== VyperDrive Breakpoint (regs(), dump(0xFF0000), or Ctrl+D to resume) ===",
        user_ns=env,
        confirm_exit=False,
    )

def run_sdl2(rom_path: str | None = None) -> None:
    current_rom: Path | None = Path(rom_path).expanduser().resolve() if rom_path else None
    default_rom_dir = current_rom.parent if current_rom is not None else Path.cwd()

    AUDIO_RATE = 48_000
    FRAME_SAMPLES = AUDIO_RATE // 60


    class BusProxy:
        bus: GenesisBus

        def read8(self, raw_addr: int) -> int:
            return self.bus.read8(raw_addr)

        def write8(self, raw_addr: int, val: int) -> None:
            self.bus.write8(raw_addr, val)

        def read16(self, raw_addr: int) -> int:
            return self.bus.read16(raw_addr)

# Before the while running: loop in boot_rom.py
    def on_pc_hook(pc):
        if pc == 0x001A86:
            debug_break(mach)



    def boot_machine(target_rom: Path) -> tuple:
        
        # SMS ROM detection/booting
        is_sms = target_rom.suffix.lower() in (".sms", ".sg")
        if is_sms:
            psg = SN76489(sample_rate=48_000)
            sms = SMSSystem(target_rom.read_bytes(), psg=psg)
            print(f"Booting SMS {target_rom.name}")
            return None, None, None, psg, sms.vdp, sms, None, None, sms.cpu, None, None, None
        # ==========================================

        rom_bytes = target_rom.read_bytes()
        rom = ROMDevice(rom_bytes)

        # Fix mismatched Sega Genesis header checksum ($00018E) on patched/modified ROMs
        if len(rom_bytes) >= 0x200 and rom_bytes[0x100:0x104] in (b"SEGA", b" SEGA"):
            rom_end = int.from_bytes(rom_bytes[0x1A4:0x1A8], "big")
            end_offset = min(len(rom_bytes) & ~1, (rom_end + 2) & ~1)
            if end_offset > 0x200:
                calc_csum = sum(int.from_bytes(rom_bytes[a : a + 2], "big") for a in range(0x200, end_offset, 2)) & 0xFFFF
                rom.data[0x18E] = (calc_csum >> 8) & 0xFF
                rom.data[0x18F] = calc_csum & 0xFF

        work_ram = WorkRAMDevice()
        io_ports = IOPortsDevice()
        
        proxy = BusProxy()
        psg = SN76489(sample_rate=AUDIO_RATE)
        vdp = VDPDevice(bus=proxy, psg=psg)
        z80 = GenesisSoundSystem(bus=proxy, psg=psg, output_rate=AUDIO_RATE)

        bus = GenesisBus(rom=rom, work_ram=work_ram, vdp=vdp, io_ports=io_ports, z80=z80)
        sram = SRAMDevice(save_path=target_rom.with_suffix(".srm"),
                          enabled_by_default=(len(rom_bytes)) <= 0x200000)
        sys_ctrl = SysCtrlDevice(z80, rom, sram)
        for r in bus.regions:
            if r.name == "SYS_CTRL":
                r.device = sys_ctrl
        proxy.bus = bus

        mach = machine68k.Machine(machine68k.CPUType.M68000, 0)
        cpu = mach.cpu
        bind_genesis_bus(mach.mem, bus, rom, work_ram, sram)

        

        

        cpu.pulse_reset()
        if not (0xE00000 <= (cpu.r_sp() & 0xFFFFFF) <= 0xFFFFFF):
            cpu.w_sp(0x01000000)
            cpu.w_isp(0x01000000)

        initial_sp = (bus.read16(0x000000) << 16) | bus.read16(0x000002)
        initial_pc = (bus.read16(0x000004) << 16) | bus.read16(0x000006)
        print(f"Booting {target_rom.name} | Initial SP=0x{initial_sp:08X} PC=0x{initial_pc:08X}")
        frame_renderer = VDPRenderer(vdp.vram, vdp.cram, vdp.vsram, vdp.regs)
        return rom, work_ram, io_ports, psg, vdp, z80, bus, mach, cpu, frame_renderer, sram, sys_ctrl

    if current_rom is not None:
        rom, work_ram, io_ports, psg, vdp, z80, bus, mach, cpu, frame_renderer, sram, sys_ctrl = boot_machine(current_rom)
    else:
        rom = work_ram = io_ports = psg = vdp = z80 = bus = mach = cpu = frame_renderer = sram = sys_ctrl = None
    
    print("Controls: Esc=Menu | PS4 Pad: Square=A, Cross=B, Circle=C, Options=Start")

    if sdl2.SDL_Init(sdl2.SDL_INIT_VIDEO | sdl2.SDL_INIT_AUDIO | sdl2.SDL_INIT_GAMECONTROLLER) != 0:
        raise RuntimeError(f"SDL_Init failed: {sdl2.SDL_GetError()}")

    want_spec = sdl2.SDL_AudioSpec(AUDIO_RATE, sdl2.AUDIO_S16SYS, 2, 1024)
    have_spec = sdl2.SDL_AudioSpec(0, 0, 0, 0)
    audio_dev = sdl2.SDL_OpenAudioDevice(None, 0, want_spec, have_spec, 0)
    if audio_dev > 0:
        silence = np.zeros((FRAME_SAMPLES * 2, 2), dtype=np.int16)
        sdl2.SDL_QueueAudio(audio_dev, silence.ctypes.data_as(ctypes.c_void_p), silence.nbytes)
        sdl2.SDL_PauseAudioDevice(audio_dev, 0)

    window = sdl2.SDL_CreateWindow(
        b"VyperDrive - It'z Inzane!",
        sdl2.SDL_WINDOWPOS_CENTERED,
        sdl2.SDL_WINDOWPOS_CENTERED,
        960,
        672,
        sdl2.SDL_WINDOW_SHOWN | sdl2.SDL_WINDOW_RESIZABLE,
    )
    renderer = sdl2.SDL_CreateRenderer(
        window, -1, sdl2.SDL_RENDERER_ACCELERATED)
    tex_w, tex_h = 320, 224
    sdl2.SDL_SetHint(sdl2.SDL_HINT_RENDER_SCALE_QUALITY, b"linear")

    def build_scanline_texture(renderer, height: int, opacity: int = 100):
        # 2x vertical height so each native VDP line gets 1 clear row + 1 dark scanline row
        scan_h = height * 2
        pattern = np.zeros((scan_h, 1, 4), dtype=np.uint8)
        pattern[1::2, 0, 3] = opacity  # Odd rows get semi-transparent black

        # Use nearest scale quality so the horizontal scanline gaps stay sharp
        sdl2.SDL_SetHint(sdl2.SDL_HINT_RENDER_SCALE_QUALITY, b"linear")
        surface = sdl2.SDL_CreateRGBSurfaceWithFormatFrom(
            pattern.ctypes.data_as(ctypes.c_void_p),
            1,
            scan_h,
            32,
            4,
            sdl2.SDL_PIXELFORMAT_ABGR8888,
        )
        tex = sdl2.SDL_CreateTextureFromSurface(renderer, surface)
        sdl2.SDL_FreeSurface(surface)
        sdl2.SDL_SetTextureBlendMode(tex, sdl2.SDL_BLENDMODE_BLEND)
        return tex


    texture = sdl2.SDL_CreateTexture(
        renderer, sdl2.SDL_PIXELFORMAT_RGB24, sdl2.SDL_TEXTUREACCESS_STREAMING, tex_w, tex_h
    )
    scanline_text = build_scanline_texture(renderer, tex_h)
    scanlines_enalbled = True

    if vdp is None:
        logo_base, _, _ = build_vyperdrive_boot_logo(tex_w, tex_h)
        sdl2.SDL_RenderSetLogicalSize(renderer, tex_w, tex_h)
        sdl2.SDL_UpdateTexture(texture, None, logo_base.ctypes.data_as(ctypes.c_void_p), tex_w * 3)
    

    running = True
    last_fps = 60.0

    last_fps = 60.0

    # load splash
    def load_idle_splash(img_path: Path) -> np.ndarray | None:
        nonlocal texture, scanline_text, tex_w, tex_h
        print(f"[SPLASH] Attempting load: {img_path} (exists={img_path.exists()})")
        if not img_path.exists():
            return
        try:
            from sdl2 import sdlimage

            raw_surf = sdlimage.IMG_Load(str(img_path).encode("utf-8"))
            if not raw_surf:
                err = sdlimage.IMG_GetError().decode("utf-8", errors="replace")
                print(f"[SPLASH] IMG_Load failed for {img_path}: {err}")
                return None

            rgb_surf = sdl2.SDL_ConvertSurfaceFormat(raw_surf, sdl2.SDL_PIXELFORMAT_RGB24, 0)
            sdl2.SDL_FreeSurface(raw_surf)
            if not rgb_surf:
                print(f"[SPLASH] SDL_ConvertSurfaceFormat failed for {img_path}")
                return None

            try:
                sw = int(rgb_surf.contents.w)
                sh = int(rgb_surf.contents.h)
                pitch = int(rgb_surf.contents.pitch)
                pixels = rgb_surf.contents.pixels

                if (sw, sh) != (tex_w, tex_h):
                    sdl2.SDL_DestroyTexture(texture)
                    sdl2.SDL_DestroyTexture(scanline_text)
                    tex_w, tex_h = sw, sh
                    texture = sdl2.SDL_CreateTexture(
                        renderer,
                        sdl2.SDL_PIXELFORMAT_RGB24,
                        sdl2.SDL_TEXTUREACCESS_STREAMING,
                        tex_w,
                        tex_h,
                    )
                    scanline_text = build_scanline_texture(
                        renderer, tex_h
                    )

                arr = np.empty((sh, pitch), dtype=np.uint8)
                ctypes.memmove(arr.ctypes.data, pixels, sh * pitch)
                print(f"[SPLASH] Loaded {img_path} ({sw}x{sh})")
                return np.ascontiguousarray(arr[:, : sw * 3].reshape((sh, sw, 3)))
            finally:
                sdl2.SDL_FreeSurface(rgb_surf)
        except Exception as exc:
            print(f"[SPLASH] Could not load {img_path}: {exc}")
            return None

 

    def _sync_overlay_hw() -> None:
        overlay.set_hardware_context(
            {
                "cpu": cpu,
                "bus": bus,
                "vdp": vdp,
                "z80": z80,
                "psg": psg,
                "wram": work_ram.ram if work_ram is not None else None,
                "sram": sram.ram if sram is not None else None,
            }
        )

    def handle_reset() -> None:
        nonlocal rom, work_ram, io_ports, psg, vdp, z80, bus, mach, cpu, frame_renderer, sram, sys_ctrl
        if current_rom is None:
            return
        if sram is not None:
            sram.save()
        rewind_buffer.clear()
        rom, work_ram, io_ports, psg, vdp, z80, bus, mach, cpu, frame_renderer, sram, sys_ctrl = boot_machine(current_rom)
        _sync_overlay_hw()

    def handle_load_rom(new_rom: Path) -> None:
        nonlocal current_rom, rom, work_ram, io_ports, psg, vdp, z80, bus, mach, cpu, frame_renderer, sram, sys_ctrl
        if sram is not None:
            sram.save()
        rewind_buffer.clear()
        current_rom = new_rom
        sdl2.SDL_SetWindowTitle(window, b"VyperDrive - It'z InZane!")
        rom, work_ram, io_ports, psg, vdp, z80, bus, mach, cpu, frame_renderer, sram, sys_ctrl = boot_machine(current_rom)
        _sync_overlay_hw()

    def handle_quit() -> None:
        nonlocal running
        running = False

    def handle_save_state(slot: int | None = None) -> None:
        if mach is None or current_rom is None:
            return
        s = overlay.state_slot if slot is None else slot
        save_emulator_state(
            current_rom.with_suffix(f".ss{s}"),
            rom, work_ram, sram, io_ports, vdp, psg, z80, sys_ctrl, cpu,
        )

    def handle_load_state(slot: int | None = None) -> bool:
        if mach is None or current_rom is None or vdp is None:
            return False
        s = overlay.state_slot if slot is None else slot
        ok = load_emulator_state(
            current_rom.with_suffix(f".ss{s}"),
            rom, work_ram, sram, io_ports, vdp, psg, z80, sys_ctrl, cpu,
        )
        if ok:
            rewind_buffer.clear()
            for line in range(vdp.regs.screen_height):
                vdp.renderer.render_scanline(line)
            sh = vdp.regs.screen_height
            sw = vdp.regs.screen_width
            fb = np.ascontiguousarray(vdp.renderer.framebuffer[:sh, :sw])
            sdl2.SDL_UpdateTexture(texture, None, fb.ctypes.data_as(ctypes.c_void_p), sw * 3)
        return ok

    overlay = VyperOverlay(
        window=window,
        renderer=renderer,
        rom_dir=default_rom_dir,
        on_reset=handle_reset,
        on_load_rom=handle_load_rom,
        on_quit=handle_quit,
        on_save_state=handle_save_state,
        on_load_state=handle_load_state,
    )
    _sync_overlay_hw()

    logo_base: np.ndarray | None = None
    logo_mask: np.ndarray | None = None
    logo_fire_mask: np.ndarray | None = None
    logo_diag_grid: np.ndarray | None = None
    doom_fire: VyperDoomFire | None = None

    if vdp is None:
        # TODO: resolve splash image path
        splash_path = Path(__file__).resolve().parents[2] / "images" / "snakebit.png"
        splash_bg = load_idle_splash(splash_path)
        logo_base, logo_mask, logo_fire_mask = build_vyperdrive_boot_logo(tex_w, tex_h, bg_fb=splash_bg)
        yy, xx = np.indices((tex_h, tex_w), dtype=np.float32)
        logo_diag_grid = xx + yy * 0.85
        doom_fire = VyperDoomFire(tex_w, tex_h, pixel_scale=2)
        for _ in range(160):
            doom_fire.step()
        sdl2.SDL_RenderSetLogicalSize(renderer, tex_w, tex_h)
        sdl2.SDL_UpdateTexture(texture, None, logo_base.ctypes.data_as(ctypes.c_void_p), tex_w * 3)

    controller = None
    for idx in range(sdl2.SDL_NumJoysticks()):
        if sdl2.SDL_IsGameController(idx):
            controller = sdl2.SDL_GameControllerOpen(idx)
            if controller:
                name = sdl2.SDL_GameControllerName(controller).decode("utf-8", errors="replace")
                print(f"Controller connected: {name}")
                break

    controller = None
    for idx in range(sdl2.SDL_NumJoysticks()):
        if sdl2.SDL_IsGameController(idx):
            controller = sdl2.SDL_GameControllerOpen(idx)
            if controller:
                name = sdl2.SDL_GameControllerName(controller).decode("utf-8", errors="replace")
                print(f"Controller connected: {name}")
                break

    kb_mask = 0xFF
    pad_mask = 0xFF
    stick_mask = 0xFF
    DEADZONE = 12000

    event = sdl2.SDL_Event()
    frame = 0
    window_start = time.perf_counter()

    frame_duration = 1.0 / 60.0
    next_frame_time = time.perf_counter()
    skipped_frames = 0
    MAX_FRAME_SKIP = 1
    w, h = tex_w, tex_h

    rewind_buffer: deque[bytes] = deque(maxlen=90)
    kb_rewind = False
    pad_rewind = False

    try:
        while running:
            while sdl2.SDL_PollEvent(ctypes.byref(event)) != 0:
                if event.type == sdl2.SDL_QUIT:
                    running = False
                    continue

                if overlay.handle_event(event):
                    continue

                key_map = overlay.bindings.key_map
                pad_btn_map = overlay.bindings.pad_btn_map

                if event.type == sdl2.SDL_KEYDOWN:
                    sym = event.key.keysym.sym
                    if sym in key_map:
                        kb_mask &= ~key_map[sym]
                    if sym == sdl2.SDLK_F12:
                        if mach is not None:
                            sdl2.SDL_PauseAudioDevice(audio_dev, 1)
                            debug_break(locals())
                            sdl2.SDL_PauseAudioDevice(audio_dev, 0)
                    
                    elif sym == sdl2.SDLK_BACKSPACE:
                        kb_rewind = True
                    



                elif event.type == sdl2.SDL_KEYUP:
                    sym = event.key.keysym.sym
                    if sym in key_map:
                        kb_mask |= key_map[sym]
                    elif sym == sdl2.SDLK_BACKSPACE:
                        kb_rewind = False


                elif event.type == sdl2.SDL_CONTROLLERDEVICEADDED and controller is None:
                    controller = sdl2.SDL_GameControllerOpen(event.cdevice.which)
                    if controller:
                        name = sdl2.SDL_GameControllerName(controller).decode("utf-8", errors="replace")
                        print(f"Controller connected: {name}")
                elif event.type == sdl2.SDL_CONTROLLERDEVICEREMOVED and controller is not None:
                    inst_id = sdl2.SDL_JoystickInstanceID(sdl2.SDL_GameControllerGetJoystick(controller))
                    if event.cdevice.which == inst_id:
                        sdl2.SDL_GameControllerClose(controller)
                        controller = None
                        pad_mask = 0xFF
                        stick_mask = 0xFF
                        print("Controller disconnected")
                elif event.type == sdl2.SDL_CONTROLLERBUTTONDOWN:
                    btn = event.cbutton.button
                    if btn in pad_btn_map:
                        pad_mask &= ~pad_btn_map[btn]
                elif event.type == sdl2.SDL_CONTROLLERBUTTONUP:
                    btn = event.cbutton.button
                    if btn in pad_btn_map:
                        pad_mask |= pad_btn_map[btn]
                elif event.type == sdl2.SDL_CONTROLLERAXISMOTION:
                    axis = event.caxis.axis
                    val = event.caxis.value
                    if axis == sdl2.SDL_CONTROLLER_AXIS_LEFTX:
                        stick_mask = (stick_mask | 0x0C) & ~(
                            0x04 if val < -DEADZONE else (0x08 if val > DEADZONE else 0)
                        )
                    elif axis == sdl2.SDL_CONTROLLER_AXIS_LEFTY:
                        stick_mask = (stick_mask | 0x03) & ~(
                            0x01 if val < -DEADZONE else (0x02 if val > DEADZONE else 0)
                        )
            
            pad_state = kb_mask & pad_mask & stick_mask
            if vdp is not None:
                if mach is None:
                    z80.pad1_state = pad_state
                else:
                    io_ports.pad1_state = pad_state

            is_paused = overlay.paused or (vdp is None)
            is_rewinding = (kb_rewind or pad_rewind) and not is_paused and (mach is not None)

            # --- 1. COMPUTE do_render BEFORE THE SCANLINE LOOP ---
            behind = time.perf_counter() - next_frame_time
            do_render = is_paused or is_rewinding or ((frame & 1) == 1) or (behind <= frame_duration * 0.6) or (skipped_frames >= MAX_FRAME_SKIP)

            if not is_paused:
                if is_rewinding:
                    if rewind_buffer and frame % 2 == 0:
                        deserialize_state(
                            rewind_buffer.pop(),
                            rom, work_ram, sram, io_ports, vdp, psg, z80, sys_ctrl, cpu,
                        )
                        for line in range(vdp.regs.screen_height):
                            vdp.renderer.render_scanline(line)
                elif mach is None:
                    for line in range(262):
                        vdp.h_counter = 0
                        z80.step_scanline(line, render=do_render)
                        io_ports.step_scanline()
                        psg.set_scanline(line, FRAME_SAMPLES)
                else:
                    for line in range(262):
                        vdp.h_counter = 0
                        irq = vdp.step_scanline(line, render=do_render)
                        if irq is not None:
                            trigger_m68k_irq(cpu, bus, irq)
                        mach.execute(488)
                        if vdp.pending_vint:
                            vdp.pending_vint = False
                            trigger_m68k_irq(cpu, bus, 6)
                        z80.step_scanline(line)
                        psg.set_scanline(line, FRAME_SAMPLES)

                    if frame % 10 == 0:
                        rewind_buffer.append(
                            serialize_state(
                                rom, work_ram, sram, io_ports, vdp, psg, z80, sys_ctrl, cpu, compress_level=1
                            )
                        )

            # Always push 60 Hz audio first so sound never underruns or clips
            if audio_dev > 0:
                max_queued_bytes = AUDIO_RATE * 4 // 6
                if is_paused or is_rewinding:
                    if sdl2.SDL_GetQueuedAudioSize(audio_dev) < AUDIO_RATE * 4 // 15:
                        sil = np.zeros((FRAME_SAMPLES, 2), dtype=np.int16)
                        sdl2.SDL_QueueAudio(audio_dev, sil.ctypes.data_as(ctypes.c_void_p), sil.nbytes)
                elif mach is None:
                    psg_mono = (psg.generate_samples(FRAME_SAMPLES).astype(np.float32) * 0.75).astype(np.int16)
                    mixed = np.column_stack((psg_mono, psg_mono))
                    if sdl2.SDL_GetQueuedAudioSize(audio_dev) < max_queued_bytes:
                        sdl2.SDL_QueueAudio(audio_dev, mixed.ctypes.data_as(ctypes.c_void_p), mixed.nbytes)
                else:
                    fm_stereo = (z80.generate_stereo_samples(FRAME_SAMPLES).astype(np.float32) * 1.35).astype(np.int32)
                    psg_mono = (psg.generate_samples(FRAME_SAMPLES).astype(np.float32) * 0.65).astype(np.int32)
                    fm_stereo[:, 0] += psg_mono
                    fm_stereo[:, 1] += psg_mono
                    if sdl2.SDL_GetQueuedAudioSize(audio_dev) < max_queued_bytes:
                        mixed = np.clip(fm_stereo, -32768, 32767).astype(np.int16)
                        sdl2.SDL_QueueAudio(audio_dev, mixed.ctypes.data_as(ctypes.c_void_p), mixed.nbytes)

            # Auto-frameskip: skip software VDP frame_renderer + texture upload when behind schedule
            behind = time.perf_counter() - next_frame_time
            do_render = is_paused or is_rewinding or (behind <= frame_duration * 0.6) or (skipped_frames >= MAX_FRAME_SKIP)
            if do_render:
                skipped_frames = 0
                if vdp is None and logo_base is not None and logo_mask is not None and logo_diag_grid is not None:
                    w, h = tex_w, tex_h
                    fb = render_boot_logo_frame(logo_base, logo_mask, logo_diag_grid, frame)
                    if doom_fire is not None and logo_fire_mask is not None:
                        fire_rgb = doom_fire.step()
                        fb[logo_fire_mask] = fire_rgb[logo_fire_mask]
                    sdl2.SDL_UpdateTexture(texture, None, fb.ctypes.data_as(ctypes.c_void_p), w * 3)
                elif not is_paused and vdp is not None:
                    sh = vdp.regs.screen_height
                    sw = vdp.regs.screen_width
                    fb = np.ascontiguousarray(vdp.renderer.framebuffer[:sh, :sw])
                    h, w, _ = fb.shape
                    if (w, h) != (tex_w, tex_h):
                        sdl2.SDL_DestroyTexture(texture)
                        sdl2.SDL_DestroyTexture(scanline_text)
                        tex_w, tex_h = w, h
                        sdl2.SDL_SetHint(sdl2.SDL_HINT_RENDER_SCALE_QUALITY, b"linear")
                        texture = sdl2.SDL_CreateTexture(
                            renderer, sdl2.SDL_PIXELFORMAT_RGB24, sdl2.SDL_TEXTUREACCESS_STREAMING, tex_w, tex_h
                        )
                        scanline_text = build_scanline_texture(renderer, tex_h)
                    sdl2.SDL_RenderSetLogicalSize(renderer, w, h)
                    sdl2.SDL_UpdateTexture(texture, None, fb.ctypes.data_as(ctypes.c_void_p), w * 3)
                else:
                    w, h = tex_w, tex_h

                sdl2.SDL_RenderClear(renderer)
                sdl2.SDL_RenderCopy(renderer, texture, None, None)
                if scanlines_enalbled:
                    sdl2.SDL_RenderCopy(renderer, scanline_text, None, None)
                rom_label = current_rom.name if current_rom is not None else "No ROM Loaded"
                overlay.render(rom_label, last_fps, rewinding=is_rewinding)
                sdl2.SDL_RenderPresent(renderer)
            else:
                skipped_frames += 1

            frame += 1
            if frame % 60 == 0:
                if sram is not None and sram.dirty:
                    sram.save()

                now = time.perf_counter()
                last_fps = 60.0 / (now - window_start)
                window_start = now
                if vdp is not None:
                    pc = cpu.pc if mach is None else cpu.r_pc()
                    disp = "ON" if vdp.regs.display_enable else "OFF"
                    #print(f"Frame {frame:4d} ({last_fps:5.1f} FPS) | PC=0x{pc:06X} | Display={disp} ({w}x{h})")

            next_frame_time += frame_duration
            rem = next_frame_time - time.perf_counter()
            if rem > 0.002:
                time.sleep(rem - 0.0015)
            while time.perf_counter() < next_frame_time:
                pass
            if time.perf_counter() - next_frame_time > frame_duration * 2:
                next_frame_time = time.perf_counter()

    finally:
        if sram is not None:
            sram.save()
        overlay.shutdown()
        if controller is not None:
            sdl2.SDL_GameControllerClose(controller)
        if audio_dev > 0:
            sdl2.SDL_CloseAudioDevice(audio_dev)
        sdl2.SDL_DestroyTexture(texture)
        sdl2.SDL_DestroyTexture(scanline_text)
        sdl2.SDL_DestroyRenderer(renderer)
        sdl2.SDL_DestroyWindow(window)
        sdl2.SDL_Quit()


if __name__ == "__main__":
    if "--headless" in sys.argv:
        idx = sys.argv.index("--headless")
        if idx < 2:
            print("Usage: python -m vyperdrive.boot_rom <path_to_rom.md> --headless [frames]")
            sys.exit(1)
        frames = int(sys.argv[idx + 1]) if len(sys.argv) > idx + 1 else 600
        run_headless(sys.argv[1], max_frames=frames)
    else:
        rom_arg = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else None
        run_sdl2(rom_arg)