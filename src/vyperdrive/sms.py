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



"""Sega Master System (Mode 4) Machine, Sega Mapper, and VDP."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import z80

# TODO: add mode 1/2 suuport so sg-1k games render properly

@dataclass
class SMSVDPRegs:
    screen_width: int = 256
    screen_height: int = 192
    display_enable: bool = False


class SMSVDPRenderer:
    def __init__(self) -> None:
        self.framebuffer = np.zeros((192, 256, 3), dtype=np.uint8)


class SMSVDP:
    """Master System Mode 4 VDP (315-5124 / Genesis VDP in !M3 Mode 4)."""

    def __init__(self) -> None:
        self.vram = bytearray(0x4000)  # 16 KB VRAM
        self.cram = bytearray(32)      # 32-byte CRAM (0b00BBGGRR)
        self.reg_bytes = bytearray(11)      # VDP registers $00-$0A
        self.regs = SMSVDPRegs()
        self.renderer = SMSVDPRenderer()

        self.status = 0x00             # Bit 7: VBlank IRQ, Bit 6: Overflow, Bit 5: Collision
        self.v_counter = 0
        self.h_counter = 0
        self.line_irq_counter = 0xFF
        self.irq_line_pending = False

        self._latch_first = True
        self._cmd_low = 0
        self._code = 0
        self._addr = 0
        self._read_buffer = 0

        # Precompute 32-entry SMS CRAM -> RGB888 lookup (2 bits per channel: 0, 85, 170, 255)
        self._palette_rgb = np.zeros((32, 3), dtype=np.uint8)

        # Tile cache: 512 tiles x 8 rows x 8 cols (values 0..15) + dirty flags
        self._tiles = np.zeros((512, 8, 8), dtype=np.uint8)
        self._tile_dirty = np.ones(512, dtype=bool)
        self._any_tile_dirty = True

        # Precomputed scanline X coordinates (0..255) & bit-unpack weights
        self._x_coords = np.arange(256, dtype=np.int32)
        self._col_indices = self._x_coords >> 3
        self._bit_masks = np.array([128, 64, 32, 16, 8, 4, 2, 1], dtype=np.uint8)

    def _update_cram_color(self, idx: int, val: int) -> None:
        r = (val & 0x03) * 85
        g = ((val >> 2) & 0x03) * 85
        b = ((val >> 4) & 0x03) * 85
        self._palette_rgb[idx & 0x1F] = (r, g, b)

    def read_control(self) -> int:
        val = self.status
        self.status &= 0x1F  # Clear VBlank (bit 7), Overflow (bit 6), Collision (bit 5)
        self.irq_line_pending = False
        self._latch_first = True
        return val

    def write_control(self, val: int) -> None:
        val &= 0xFF
        if self._latch_first:
            self._cmd_low = val
            self._addr = (self._addr & 0x3F00) | val
            self._latch_first = False
        else:
            self._latch_first = True
            self._code = (val >> 6) & 0x03
            self._addr = ((val & 0x3F) << 8) | self._cmd_low

            if self._code == 0:
                # VRAM Read: pre-load read buffer and auto-increment
                self._read_buffer = self.vram[self._addr & 0x3FFF]
                self._addr = (self._addr + 1) & 0x3FFF
            elif self._code == 2:
                # Register Write ($80-$8A)
                reg = val & 0x0F
                if reg < 11:
                    self.reg_bytes[reg] = self._cmd_low
                    if reg == 1:
                        self.regs.display_enable = bool(self._cmd_low & 0x40)

    def read_data(self) -> int:
        self._latch_first = True
        val = self._read_buffer
        self._read_buffer = self.vram[self._addr & 0x3FFF]
        self._addr = (self._addr + 1) & 0x3FFF
        return val

    def write_data(self, val: int) -> None:
        val &= 0xFF
        self._latch_first = True
        self._read_buffer = val
        if self._code == 3:
            # CRAM Write
            idx = self._addr & 0x1F
            self.cram[idx] = val
            self._update_cram_color(idx, val)
        else:
            addr = self._addr & 0x3FFF
            if self.vram[addr] != val:
                # VRAM Write
                self.vram[addr] = val
                self._tile_dirty[addr >> 5] = True
                self._any_tile_dirty = True
        self._addr = (self._addr + 1) & 0x3FFF

    def _sync_dirty_tiles(self) -> None:
        if not self._any_tile_dirty:
            return
        dirty_idxs = np.flatnonzero(self._tile_dirty)
        if dirty_idxs.size > 0:
            vram_arr = np.frombuffer(self.vram, dtype=np.uint8).reshape(512, 8, 4)
            # Extract bitplanes 0..3 across all dirty tiles at once: shape (N, 8, 4, 1)
            planes = (vram_arr[dirty_idxs, :, :, None] & self._bit_masks) != 0
            self._tiles[dirty_idxs] = (
                planes[:, :, 0].astype(np.uint8)
                | (planes[:, :, 1].astype(np.uint8) << 1)
                | (planes[:, :, 2].astype(np.uint8) << 2)
                | (planes[:, :, 3].astype(np.uint8) << 3)
            )
            self._tile_dirty[dirty_idxs] = False
        self._any_tile_dirty = False

    def render_scanline(self, line: int) -> None:
        fb_line = self.renderer.framebuffer[line]
        r0 = self.reg_bytes[0]
        r1 = self.reg_bytes[1]
        backdrop_idx = 16 + (self.reg_bytes[7] & 0x0F)
        backdrop_rgb = self._palette_rgb[backdrop_idx]

        # If display disabled (Reg 1 bit 6 = 0), fill with backdrop color
        if not (r1 & 0x40):
            fb_line[:] = backdrop_rgb
            return

        self._sync_dirty_tiles()

        # --- 1. Vectorized Background Layer (256 pixels in one pass) ---
        nametable_base = (self.reg_bytes[2] & 0x0E) << 10
        eff_h_scroll = 0 if ((r0 & 0x40) and line < 16) else self.reg_bytes[8]
        sx = (self._x_coords - eff_h_scroll) & 0xFF

        if r0 & 0x80:
            # Lock right 8 columns (cols 24..31 -> x >= 192)
            eff_v_scroll = np.where(self._col_indices >= 24, 0, self.reg_bytes[9])
            sy = (line + eff_v_scroll) % 224
        else:
            sy = np.full(256, (line + self.reg_bytes[9]) % 224, dtype=np.int32)

        entry_addrs = (nametable_base + (((sy >> 3) * 32 + (sx >> 3)) * 2)) & 0x3FFF
        vram_u8 = np.frombuffer(self.vram, dtype=np.uint8)
        low = vram_u8[entry_addrs].astype(np.int32)
        high = vram_u8[entry_addrs + 1].astype(np.int32)

        tile_idx = low | ((high & 0x01) << 8)
        h_flip = (high & 0x02) != 0
        v_flip = (high & 0x04) != 0
        pal_bank = np.where((high & 0x08) != 0, 16, 0).astype(np.uint8)
        prio = (high & 0x10) != 0

        py = np.where(v_flip, 7 - (sy & 7), sy & 7)
        px = np.where(h_flip, 7 - (sx & 7), sx & 7)

        c_idx = self._tiles[tile_idx, py, px]
        fb_line[:] = self._palette_rgb[pal_bank + c_idx]
        bg_prio = prio & (c_idx != 0)

        # --- 2. Sprites (Mode 4 SAT at Reg 5) ---
        sat_base = (self.reg_bytes[5] & 0x7E) << 7
        pat_tile_offset = 256 if (self.reg_bytes[6] & 0x04) else 0
        tall_sprites = bool(r1 & 0x02)
        sprite_h = 16 if tall_sprites else 8
        shift_left_8 = 8 if (r0 & 0x08) else 0

        line_sprites = 0
        spr_drawn = np.zeros(256, dtype=bool)

        for i in range(64):
            sy_spr = self.vram[(sat_base + i) & 0x3FFF]
            if sy_spr == 0xD0:
                break
            sy_spr = (sy_spr + 1) & 0xFF
            if sy_spr >= 240:
                sy_spr -= 256

            if sy_spr <= line < sy_spr + sprite_h:
                line_sprites += 1
                if line_sprites > 8:
                    self.status |= 0x40
                    break

                sx_spr = self.vram[(sat_base + 128 + i * 2) & 0x3FFF] - shift_left_8
                t_idx = self.vram[(sat_base + 128 + i * 2 + 1) & 0x3FFF]
                if tall_sprites:
                    t_idx = (t_idx & 0xFE) + ((line - sy_spr) >> 3)
                py_spr = (line - sy_spr) & 7

                row_pixels = self._tiles[(pat_tile_offset + t_idx) & 0x1FF, py_spr]
                x0 = max(0, sx_spr)
                x1 = min(256, sx_spr + 8)
                if x0 < x1:
                    span = row_pixels[x0 - sx_spr : x1 - sx_spr]
                    opaque = span != 0
                    if np.any(opaque):
                        dst_slice = slice(x0, x1)
                        if np.any(spr_drawn[dst_slice] & opaque):
                            self.status |= 0x20
                        draw_mask = opaque & (~spr_drawn[dst_slice]) & (~bg_prio[dst_slice])
                        spr_drawn[dst_slice] |= opaque
                        fb_line[dst_slice][draw_mask] = self._palette_rgb[16 + span[draw_mask]]

        # Left column 0-7 backdrop mask (Reg 0 bit 5)
        if r0 & 0x20:
            fb_line[:8] = backdrop_rgb

    def step_scanline(self, line: int, render: bool = True) -> None:
        # NTSC V-Counter mapping (0..261 -> 0..218, 213..255)
        self.v_counter = line if line <= 0xDA else (line - 6) & 0xFF

        if line < 192:
            if render:
                self.render_scanline(line)
            self.line_irq_counter -= 1
            if self.line_irq_counter < 0:
                self.line_irq_counter = self.reg_bytes[10]
                if self.reg_bytes[0] & 0x10:
                    self.irq_line_pending = True
        elif line == 192:
            self.line_irq_counter -= 1
            if self.line_irq_counter < 0:
                self.line_irq_counter = self.reg_bytes[10]
                if self.reg_bytes[0] & 0x10:
                    self.irq_line_pending = True
            self.status |= 0x80  # VBlank flag
            if self.reg_bytes[1] & 0x20:
                self.irq_line_pending = True
        else:
            self.line_irq_counter = self.reg_bytes[10]

        return self.irq_line_pending


class SMSSystem:
    """Complete Sega Master System (Z80 + Sega Mapper + Mode 4 VDP + SN76489 PSG)."""

    def __init__(self, rom_bytes: bytes, psg: Any) -> None:
        # Strip optional 512-byte SMD/copier header if present
        if len(rom_bytes) % 16384 == 512:
            rom_bytes = rom_bytes[512:]
        if not rom_bytes:
            rom_bytes = bytes(16384)

        self.rom = rom_bytes
        self.num_banks = max(1, (len(self.rom) + 16383) // 16384)
        self.ram = bytearray(0x2000)       # 8 KB System Work RAM ($C000-$DFFF)
        self.cart_ram = bytearray(0x8000)  # 32 KB Battery/Cartridge RAM
        self.psg = psg

        self.vdp = SMSVDP()
        # Alias reg_view as .regs so boot_rom.py's vdp.regs.screen_width/height/display_enable work
        self.vdp.reg_bytes = bytearray(11)
        self.regs = SMSVDPRegs

        # Sega Mapper state ($FFFC-$FFFF)
        self.ram_select = 0x00
        self.slot_banks = [0, 1 % self.num_banks, 2 % self.num_banks]

        # Joypad ports ($DC / $DD, active low)
        self._pad1_state = 0xFF
        self.port_dc = 0xFF
        self.port_dd = 0xFF
        self._pause_prev = False

        # Initialize native Z80 CPU
        self.cpu = z80.Z80Machine()
        self.cpu.mark_addrs(0x0000, 0x10000, self.cpu.READ_MARK | self.cpu.WRITE_MARK)
        self.cpu.set_read_callback(self._mem_read)
        self.cpu.set_write_callback(self._mem_write)
        self.cpu.set_input_callback(self._io_read)
        self.cpu.set_output_callback(self._io_write)
        self.reset()

    def reset(self) -> None:
        self.cpu.pc = 0x0000
        self.cpu.sp = 0xDFF0
        self.cpu.af = 0x0000
        self.cpu.iff1 = 0
        self.cpu.iff2 = 0
        self.cpu.halted = False
        self.ram_select = 0x00
        self.slot_banks = [0, 1 % self.num_banks, 2 % self.num_banks]

    @property
    def pad1_state(self) -> int:
        return self._pad1_state

    @pad1_state.setter
    def pad1_state(self, gen_pad1_state: int) -> None:
        """Maps Genesis pad1_state (active low: Up,Dn,Lt,Rt,B,C,A,Start) to SMS $DC & Pause NMI."""
        self._pad1_state = gen_pad1_state
        # Genesis bits: 0=Up, 1=Down, 2=Left, 3=Right, 4=B, 5=C, 6=A, 7=Start
        # SMS $DC bits: 0=Up, 1=Down, 2=Left, 3=Right, 4=Btn1(B/A), 5=Btn2(C)
        btn1 = ((gen_pad1_state >> 4) & 1) & ((gen_pad1_state >> 6) & 1)
        btn2 = (gen_pad1_state >> 5) & 1
        self.port_dc = 0xC0 | (gen_pad1_state & 0x0F) | (btn1 << 4) | (btn2 << 5)

        # Map Genesis Start button (bit 7 == 0) to SMS Pause NMI ($0066)
        pause_pressed = (gen_pad1_state & 0x80) == 0
        if pause_pressed and not self._pause_prev:
            self.cpu.halted = False
            self.cpu.iff2 = self.cpu.iff1
            self.cpu.iff1 = 0
            sp = (self.cpu.sp - 2) & 0xFFFF
            self.cpu.sp = sp
            self._mem_write(sp, self.cpu.pc & 0xFF)
            self._mem_write((sp + 1) & 0xFFFF, (self.cpu.pc >> 8) & 0xFF)
            self.cpu.pc = 0x0066
        self._pause_prev = pause_pressed

    def _read_rom_bank(self, bank: int, offset: int) -> int:
        idx = ((bank % self.num_banks) * 16384) + offset
        return self.rom[idx] if idx < len(self.rom) else 0xFF

    def _mem_read(self, addr: int) -> int:
        addr &= 0xFFFF
        if addr < 0x0400:
            return self.rom[addr] if addr < len(self.rom) else 0xFF
        if addr < 0x4000:
            return self._read_rom_bank(self.slot_banks[0], addr)
        if addr < 0x8000:
            return self._read_rom_bank(self.slot_banks[1], addr - 0x4000)
        if addr < 0xC000:
            if self.ram_select & 0x08:
                bank_off = 0x4000 if (self.ram_select & 0x04) else 0x0000
                return self.cart_ram[bank_off + (addr - 0x8000)]
            return self._read_rom_bank(self.slot_banks[2], addr - 0x8000)
        return self.ram[addr & 0x1FFF]

    def _mem_write(self, addr: int, val: int) -> None:
        addr &= 0xFFFF
        val &= 0xFF
        if 0x8000 <= addr < 0xC000 and (self.ram_select & 0x08):
            bank_off = 0x4000 if (self.ram_select & 0x04) else 0x0000
            self.cart_ram[bank_off + (addr - 0x8000)] = val
            return
        if addr >= 0xC000:
            self.ram[addr & 0x1FFF] = val
            if addr == 0xFFFC:
                self.ram_select = val
            elif addr == 0xFFFD:
                self.slot_banks[0] = val % self.num_banks
            elif addr == 0xFFFE:
                self.slot_banks[1] = val % self.num_banks
            elif addr == 0xFFFF:
                self.slot_banks[2] = val % self.num_banks

    def _io_read(self, port: int) -> int:
        p = port & 0xFF
        if p < 0x40:
            return 0xFF
        if p < 0x80:
            return self.vdp.h_counter if (p & 1) else self.vdp.v_counter
        if p < 0xC0:
            return self.vdp.read_control() if (p & 1) else self.vdp.read_data()
        return self.port_dd if (p & 1) else self.port_dc

    def _io_write(self, port: int, val: int) -> None:
        p = port & 0xFF
        val &= 0xFF
        if 0x40 <= p < 0x80:
            if self.psg is not None:
                self.psg.write(val)
        elif 0x80 <= p < 0xC0:
            if p & 1:
                self.vdp.write_control(val)
            else:
                self.vdp.write_data(val)

    def step_scanline(self, line: int, render: bool = True) -> None:
        """Executes 1 scanline (~228 Z80 T-states at 3.58 MHz) and steps Mode 4 VDP."""
        self.vdp.h_counter = 0
        self.vdp.step_scanline(line, render=render)
        if self.vdp.irq_line_pending and self.cpu.iff1:
            self.cpu.on_handle_active_int()
        self.cpu.ticks_to_stop = 228
        self.cpu.run()