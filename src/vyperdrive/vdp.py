# vdp.py
from enum import IntEnum
from typing import Any, Self,Protocol
from collections.abc import Callable


import numpy as np
from numpy.typing import NDArray

from .hw_types import BitStruct, BitField, RegField

class VDP:

    def __init__(self):
        # Core VDP memories (exact sizes of Sega Mega Drive VDP)
        self.vram = np.zeros(0x10000, dtype=np.uint8)  # 64 KB Video RAM
        self.cram = np.zeros(0x80, dtype=np.uint8)  # 128 B Color RAM (64 colors)
        self.vsram = np.zeros(0x50, dtype=np.uint8)  # 80 B Vertical Scroll RAM
        self.regs = np.zeros(24, dtype=np.uint8)  # 24 VDP Control Registers

        self.v_counter: int = 0
        self._h_counter: int = 0


        # Internal VDP control port state
        self.control_latch = False
        self.control_code = 0  # 0=VRAM read, 1=VRAM write, 3=CRAM write, 5=VSRAM write
        self.address_reg = 0  # 16-bit internal VDP address pointer
        self.status: int = 0x3600  # Bit 9 (0x0200) = FIFO Empty, NTSC

        # Bus reference & DMA state
        self.bus = None
        self.dma_fill_pending = False

        # Neural hook: attach your PyTorch/ONNX VDP model here later
        self.neural_renderer = None

        

    # this function must be fully implemented to account for
    # the h/v counter not being synchronized with the video timing
    def read_hv(self) -> int:
        #self._h_counter = (self._h_counter + 37) & 0xFF
        return ((self.v_counter & 0xFF) << 8) | self._h_counter & 0xFF



    def read_control(self) -> int:
        self.control_latch = False
        status = self.status
        # Clear sprite overflow/collision flags on read (0x0060) and toggle H-Blank bit (0x0004) for raster polling loops (leave V-Int Pending bit 7 untouched)
        self.status &= ~0x0060
        return status


    def enter_vblank(self) -> None:
        # Set V-Blank active (bit 3 = 0x0008) and V-Interrupt Pending (bit 7 = 0x0080)
        self.status |= 0x0088

    def exit_vblank(self) -> None:
        # Clear V-Blank active flag (bit 3 = 0x0008)
        self.status &= ~0x0008

    def write_control(self, value: int):
        value &= 0xFFFF
        
        if not self.control_latch:

            # First word of 32-bit VRAM/CRAM/VSRAM address setup
            self.address_reg = (self.address_reg & 0xC000) | (value & 0x3FFF)
            self.control_code = (self.control_code & 0x3C) | ((value >> 14) & 0x03)
            
            # VDP Register Write
            if (value & 0xC000) == 0x8000:
                reg_idx = (value >> 8) & 0x1F
                reg_val = value & 0xFF

                if reg_idx < len(self.regs):
                    self.regs[reg_idx] = reg_val

                self.control_latch = False
                return

            
            self.control_latch = True
        else:
            # Second word of 32-bit address setup
            self.address_reg = (self.address_reg & 0x3FFF) | (
                (value & 0x0003) << 14
            )
            self.control_code = (self.control_code & 0x03) | (
                (value >> 2) & 0x3C
            )
            self.control_latch = False

            # Trigger DMA if CD5 (0x20) is set and DMA Enable (Reg 1, bit 4) is active
            if (self.control_code & 0x20) and (int(self.regs[1]) & 0x10):
                self._execute_dma()

    def _write_vram_word(self, addr: int, value: int):
        addr &= 0xFFFF
        value &= 0xFFFF

        base = addr & 0xFFFE

        high = (value >> 8) & 0xFF
        low = value & 0xFF

        if addr & 1:
            # Odd address: swap byte order
            self.vram[base] = low
            self.vram[base + 1] = high
        else:
            # Even address: normal big-endian order
            self.vram[base] = high
            self.vram[base + 1] = low

    def write_data(self, value: int):
        self.control_latch = False
        value &= 0xFFFF
        addr = self.address_reg
        auto_inc = int(self.regs[15])

        target = self.control_code & 0x0F
        # VRAM Write block
        if target == 0x01:
            self._write_vram_word(addr, value)
        elif target == 0x03:  # CRAM Write
            cram_addr = addr & 0x7E
            self.cram[cram_addr] = (value >> 8) & 0xFF
            self.cram[cram_addr + 1] = value & 0xFF
        elif target == 0x05:  # VSRAM Write
            vsram_addr = addr & 0x7E
            if vsram_addr < 0x50:
                self.vsram[vsram_addr] = (value >> 8) & 0xFF
                self.vsram[vsram_addr + 1] = value & 0xFF

        self.address_reg = (self.address_reg + auto_inc) & 0xFFFF

        # Handle pending VRAM Fill DMA triggered by this data port write
        if self.dma_fill_pending:
            self.dma_fill_pending = False
            self._execute_dma_fill(value)

    def read_data(self) -> int:
        self.control_latch = False
        code = self.control_code & 0x0F
        addr = self.address_reg & 0xFFFF
        val = 0

        if code == 0x00:  # VRAM Read
            vaddr = addr & 0xFFFE
            val = (int(self.vram[vaddr]) << 8) | int(self.vram[vaddr + 1])
        elif code == 0x04:  # VSRAM Read (Big-Endian 16-bit)
            vs_addr = addr & 0x7E
            if vs_addr < 0x50:
                val = (
                    (int(self.vsram[vs_addr]) << 8)
                    | int(self.vsram[vs_addr + 1])
                )
        elif code == 0x08:  # CRAM Read (Big-Endian 16-bit)
            c_addr = addr & 0x7E
            if c_addr + 1 < len(self.cram):
                val = (int(self.cram[c_addr]) << 8) | int(self.cram[c_addr + 1])

        self.address_reg = (self.address_reg + int(self.regs[15])) & 0xFFFF
        return val


    def _execute_dma(self):
        dma_mode = (int(self.regs[23]) >> 6) & 0x03

        # Mode 2 (0b10): VRAM Fill waits for the next VDP data port write
        if dma_mode == 0x02:
            self.dma_fill_pending = True
            return

        length = int(self.regs[19]) | (int(self.regs[20]) << 8)
        if length == 0:
            length = 0x10000

        auto_inc = int(self.regs[15])
        target = self.control_code & 0x0F

        # Mode 0 or 1 (0b00 / 0b01): 68K ROM/RAM -> VDP Memory Copy
        if dma_mode in (0x00, 0x01):
            if self.bus is None:
                return

            # 23-bit source address from Regs 21, 22, 23 (shifted left by 1)
            src_addr = (
                int(self.regs[21])
                | (int(self.regs[22]) << 8)
                | ((int(self.regs[23]) & 0x7F) << 16)
            ) << 1

            for _ in range(length):
                word = self.bus.read16(src_addr)
                # Source address wraps within 128 KB bank boundary on real hardware
                src_addr = (src_addr & 0xFE0000) | ((src_addr + 2) & 0x1FFFF)

                addr = self.address_reg
                if target == 0x01:  # VRAM
                    self._write_vram_word(addr, word)
                elif target == 0x03:  # CRAM
                    cram_addr = addr & 0x7E
                    self.cram[cram_addr] = (word >> 8) & 0xFF
                    self.cram[cram_addr + 1] = word & 0xFF
                elif target == 0x05:  # VSRAM
                    vsram_addr = addr & 0x7E
                    if vsram_addr < 0x50:
                        self.vsram[vsram_addr] = (word >> 8) & 0xFF
                        self.vsram[vsram_addr + 1] = word & 0xFF

                self.address_reg = (self.address_reg + auto_inc) & 0xFFFF

        # Mode 3 (0b11): VRAM-to-VRAM Copy
        elif dma_mode == 0x03:
            src_addr = int(self.regs[21]) | (int(self.regs[22]) << 8)

            print(
                f"\n[DMA3 START] "
                f"SRC=0x{src_addr:04X} "
                f"DST=0x{self.address_reg:04X} "
                f"LENGTH={length} "
                f"INC={auto_inc}"
            )


            for i in range(length):

                # Capture actual addresses used by your existing code
                source_index = src_addr & 0xFFFF
                dest_index = self.address_reg & 0xFFFF

                # Read source and destination BEFORE the write
                byte_val = int(self.vram[source_index])
                logical_byte = int(self.vram[src_addr & 0xFFFF])
                dest_before = int(self.vram[dest_index])

                print(
                    f"[DMA3 #{i}] "
                    f"SRC_PTR=0x{src_addr:04X} "
                    f"SRC_INDEX=0x{source_index:04X} "
                    f"SRC_BYTE=0x{byte_val:02X} "
                    f"LOGICAL_BYTE=0x{logical_byte:02X} "
                    f"DST=0x{dest_index:04X} "
                    f"DST_BEFORE=0x{dest_before:02X}"
                )

                # Your original DMA write
                self.vram[dest_index] = byte_val

                # Verify what was actually written
                dest_after = int(self.vram[dest_index])

                print(f"             DST_AFTER=0x{dest_after:02X}")

                # Your original address increments
                src_addr = (src_addr + 1) & 0xFFFF
                self.address_reg = (self.address_reg + auto_inc) & 0xFFFF

            print(
                f"[DMA3 END] "
                f"NEXT_SRC=0x{src_addr:04X} "
                f"NEXT_DST=0x{self.address_reg:04X}"
            )

    def _execute_dma_fill(self, fill_word: int):
        length = int(self.regs[19]) | (int(self.regs[20]) << 8)
        if length == 0:
            length = 0x10000

        auto_inc = int(self.regs[15])
        fill_high = (fill_word >> 8) & 0xFF

        for _ in range(length):
            # VRAM Fill writes the upper byte to the XOR-1 adjacent address
            self.vram[(self.address_reg & 0xFFFF)] = fill_high
            self.address_reg = (self.address_reg + auto_inc) & 0xFFFF

    def _decode_cram_palette(self) -> np.ndarray:
        """Decodes all 64 CRAM entries (128 bytes, big-endian 0000BBB0GGG0RRR0) into (64, 3) uint8 RGB."""
        words = (self.cram[0::2].astype(np.uint16) << 8) | self.cram[1::2].astype(np.uint16)
        r = (((words >> 1) & 0x07) * 36).astype(np.uint8)
        g = (((words >> 5) & 0x07) * 36).astype(np.uint8)
        b = (((words >> 9) & 0x07) * 36).astype(np.uint8)
        return np.stack([r, g, b], axis=-1)

    def _decode_all_tiles(self) -> np.ndarray:
        """Unpacks all 2,048 8x8 4bpp VRAM tiles into shape (2048, 8, 8) uint8 pixel indices (0..15)."""
        tiles_raw = self.vram.reshape(2048, 8, 4)
        hi = (tiles_raw >> 4) & 0x0F
        lo = tiles_raw & 0x0F
        tiles = np.empty((2048, 8, 8), dtype=np.uint8)
        tiles[:, :, 0::2] = hi
        tiles[:, :, 1::2] = lo
        return tiles

    def _render_plane(
        self,
        name_table_addr: int,
        tiles: np.ndarray,
        is_plane_b: bool,
        screen_w: int,
        screen_h: int,
    ) -> tuple[np.ndarray, np.ndarray]:
        """
        Renders Scroll Plane A or B across (screen_h, screen_w).
        Returns (pixel_indices_0_to_63, priority_mask_bool).
        """
        # Reg 16: Plane Size (bits 1-0 = Width, bits 5-4 = Height: 0=32, 1=64, 3=128 tiles)
        reg16 = int(self.regs[16])
        size_map = (32, 64, 32, 128)
        plane_w_tiles = size_map[reg16 & 0x03]
        plane_h_tiles = size_map[(reg16 >> 4) & 0x03]

        plane_w_px = plane_w_tiles * 8
        plane_h_px = plane_h_tiles * 8

        # Read nametable words (big-endian)
        # Read nametable words (big-endian), wrapping around 64KB VRAM
        num_entries = plane_w_tiles * plane_h_tiles

        base = name_table_addr & 0xFFFE

        offsets = (
            base + np.arange(num_entries * 2, dtype=np.uint32)
        ) & 0xFFFF

        raw = self.vram[offsets]

        nt_words = (
            (raw[0::2].astype(np.uint16) << 8)
            | raw[1::2].astype(np.uint16)
        ).reshape(plane_h_tiles, plane_w_tiles)

        # Horizontal Scroll Table base (Reg 13 * 0x400) & Mode (Reg 11 bits 1-0)
        hscroll_base = (int(self.regs[13]) & 0x3F) << 10
        hscroll_mode = int(self.regs[11]) & 0x03
        sub_offset = 2 if is_plane_b else 0

        lines = np.arange(screen_h, dtype=np.int32)
        if hscroll_mode == 0x00:  # Full screen H-scroll
            addr = (hscroll_base + sub_offset) & 0xFFFE
            h_val = ((int(self.vram[addr]) << 8) | int(self.vram[addr + 1])) & 0x03FF
            h_scroll = np.full(screen_h, h_val, dtype=np.int32)
        elif hscroll_mode == 0x01:  # Invalid/first-8-lines H-scroll mode (used by Phantasy Star II)
            addrs = (hscroll_base + ((lines & 7) * 4) + sub_offset) & 0xFFFE
            h_scroll = ((self.vram[addrs].astype(np.int32) << 8) | self.vram[addrs + 1].astype(np.int32)) & 0x03FF
        elif hscroll_mode == 0x02:  # Per-8-pixel cell H-scroll
            addrs = (hscroll_base + ((lines & ~7) * 4) + sub_offset) & 0xFFFE
            h_scroll = ((self.vram[addrs].astype(np.int32) << 8) | self.vram[addrs + 1].astype(np.int32)) & 0x03FF
        else:  # Per-scanline H-scroll (0x03)
            addrs = (hscroll_base + (lines * 4) + sub_offset) & 0xFFFE
            h_scroll = ((self.vram[addrs].astype(np.int32) << 8) | self.vram[addrs + 1].astype(np.int32)) & 0x03FF

        # Vertical Scroll: Full-screen (Reg 11 bit 2 == 0) vs Per-2-Cell / 16px columns (Reg 11 bit 2 == 1)
        v_sub = 2 if is_plane_b else 0
        if (int(self.regs[11]) & 0x04) == 0:
            v_val = ((int(self.vsram[v_sub]) << 8) | int(self.vsram[v_sub + 1])) & 0x07FF
            v_scroll = np.full(screen_w, v_val, dtype=np.int32)
        else:
            cell_cols = np.arange(screen_w, dtype=np.int32) >> 4  # 0..19 (each entry covers 16px)
            v_addrs = (cell_cols * 4 + v_sub) % 0x50
            v_scroll = (
                (self.vsram[v_addrs].astype(np.int32) << 8) | self.vsram[v_addrs + 1].astype(np.int32)
            ) & 0x07FF

        

        # Compute source plane coordinates (note: Genesis H-scroll shifts plane RIGHT)
        xs = np.arange(screen_w, dtype=np.int32)[None, :]
        ys = lines[:, None]
        src_x = (xs - h_scroll[:, None]) % plane_w_px
        src_y = (ys + v_scroll) % plane_h_px

        tile_col = src_x >> 3
        tile_row = src_y >> 3
        in_tile_x = src_x & 7
        in_tile_y = src_y & 7

        entries = nt_words[tile_row, tile_col]
        tile_idx = entries & 0x07FF
        h_flip = (entries >> 11) & 1
        v_flip = (entries >> 12) & 1
        pal_line = (entries >> 13) & 0x03
        priority = ((entries >> 15) & 1) == 1

        px_x = np.where(h_flip == 1, 7 - in_tile_x, in_tile_x)
        px_y = np.where(v_flip == 1, 7 - in_tile_y, in_tile_y)

        color_idx = tiles[tile_idx, px_y, px_x]
        cram_idx = np.where(color_idx == 0, 0, (pal_line << 4) | color_idx).astype(np.uint8)
        return cram_idx, priority

    def _render_window(
        self,
        tiles: np.ndarray,
        screen_w: int,
        screen_h: int,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        Renders VDP Window Plane (Reg 3 base, Reg 17 H-split, Reg 18 V-split).
        Returns (cram_idx, priority_mask, active_window_mask).
        """
        reg17 = int(self.regs[17])
        reg18 = int(self.regs[18])

        h_right = (reg17 & 0x80) != 0
        h_pos = (reg17 & 0x1F) * 16  # 2-cell (16px) units
        v_down = (reg18 & 0x80) != 0
        v_pos = (reg18 & 0x1F) * 8   # 1-cell (8px) units

        xs = np.arange(screen_w, dtype=np.int32)[None, :]
        ys = np.arange(screen_h, dtype=np.int32)[:, None]

        # Horizontal window coverage
        if h_right:
            win_x = xs >= h_pos
        else:
            win_x = xs < h_pos

        # Vertical window coverage
        if v_down:
            win_y = ys >= v_pos
        else:
            win_y = ys < v_pos

        win_mask = np.broadcast_to(win_x | win_y, (screen_h, screen_w))
        if not np.any(win_mask):
            empty_cram = np.zeros((screen_h, screen_w), dtype=np.uint8)
            empty_prio = np.zeros((screen_h, screen_w), dtype=bool)
            return empty_cram, empty_prio, win_mask

        # Reg 3: Window Name Table base (H40 masks bit 1: (reg3 & 0x3C) << 10; H32: (reg3 & 0x3E) << 10)
        reg3 = int(self.regs[3])
        win_base = ((reg3 & 0x3C) if screen_w == 320 else (reg3 & 0x3E)) << 10
        win_w_tiles = 64 if screen_w == 320 else 32
        win_h_tiles = 32

        # Read Window Name Table (big-endian), wrapping around 64KB VRAM
        num_entries = win_w_tiles * win_h_tiles

        base = win_base & 0xFFFE

        offsets = (
            base + np.arange(num_entries * 2, dtype=np.uint32)
        ) & 0xFFFF

        raw = self.vram[offsets]

        nt_words = (
            (raw[0::2].astype(np.uint16) << 8)
            | raw[1::2].astype(np.uint16)
        ).reshape(win_h_tiles, win_w_tiles)

        tile_col = (xs >> 3) % win_w_tiles
        tile_row = (ys >> 3) % win_h_tiles
        in_tile_x = xs & 7
        in_tile_y = ys & 7

        entries = nt_words[tile_row, tile_col]
        tile_idx = entries & 0x07FF
        h_flip = (entries >> 11) & 1
        v_flip = (entries >> 12) & 1
        pal_line = (entries >> 13) & 0x03
        priority = ((entries >> 15) & 1) == 1

        px_x = np.where(h_flip == 1, 7 - in_tile_x, in_tile_x)
        px_y = np.where(v_flip == 1, 7 - in_tile_y, in_tile_y)

        color_idx = tiles[tile_idx, px_y, px_x]
        cram_idx = np.where(color_idx == 0, 0, (pal_line << 4) | color_idx).astype(np.uint8)
        return cram_idx, priority, win_mask

    def _render_sprites(
        self,
        tiles: np.ndarray,
        screen_w: int,
        screen_h: int,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Renders Sprite Attribute Table (Reg 5 * 0x200) into (cram_idx, priority_mask)."""
        sat_base = (int(self.regs[5]) & (0x7E if screen_w == 320 else 0x7F)) << 9
        max_sprites = 80 if screen_w == 320 else 64

        spr_cram = np.zeros((screen_h, screen_w), dtype=np.uint8)
        spr_prio = np.zeros((screen_h, screen_w), dtype=bool)
        occupied = np.zeros((screen_h, screen_w), dtype=bool)

        reg12 = int(self.regs[12])
        interlace_mode = (reg12 >> 1) & 0x03
        y_mask = 0x3FF if interlace_mode == 3 else 0x1FF

        idx = 0
        for _ in range(max_sprites):
            addr = (sat_base + idx * 8) & 0xFFF8
            y_pos = (((int(self.vram[addr]) << 8) | int(self.vram[addr + 1])) & y_mask) - 128
            size_byte = int(self.vram[addr + 2])
            link = int(self.vram[addr + 3]) & 0x7F
            attr = (int(self.vram[addr + 4]) << 8) | int(self.vram[addr + 5])
            x_pos = (((int(self.vram[addr + 6]) << 8) | int(self.vram[addr + 7])) & 0x01FF) - 128

            w_tiles = ((size_byte >> 2) & 0x03) + 1
            h_tiles = (size_byte & 0x03) + 1
            base_tile = attr & 0x07FF
            h_flip = (attr >> 11) & 1
            v_flip = (attr >> 12) & 1
            pal_line = (attr >> 13) & 0x03
            prio = ((attr >> 15) & 1) == 1

            spr_w = w_tiles * 8
            spr_h = h_tiles * 8

            if x_pos < screen_w and (x_pos + spr_w) > 0 and y_pos < screen_h and (y_pos + spr_h) > 0:
                for tx in range(w_tiles):
                    src_tx = (w_tiles - 1 - tx) if h_flip else tx
                    for ty in range(h_tiles):
                        src_ty = (h_tiles - 1 - ty) if v_flip else ty
                        # Mega Drive sprites are stored in column-major order!
                        t_num = (base_tile + src_tx * h_tiles + src_ty) & 0x07FF
                        tile_px = tiles[t_num]
                        if h_flip:
                            tile_px = tile_px[:, ::-1]
                        if v_flip:
                            tile_px = tile_px[::-1, :]

                        dst_x0 = x_pos + tx * 8
                        dst_y0 = y_pos + ty * 8
                        x0 = max(0, dst_x0)
                        y0 = max(0, dst_y0)
                        x1 = min(screen_w, dst_x0 + 8)
                        y1 = min(screen_h, dst_y0 + 8)
                        if x0 < x1 and y0 < y1:
                            sub = tile_px[y0 - dst_y0 : y1 - dst_y0, x0 - dst_x0 : x1 - dst_x0]
                            mask = (sub != 0) & (~occupied[y0:y1, x0:x1])
                            if np.any(mask):
                                region_cram = spr_cram[y0:y1, x0:x1]
                                region_prio = spr_prio[y0:y1, x0:x1]
                                region_occ = occupied[y0:y1, x0:x1]
                                region_cram[mask] = (pal_line << 4) | sub[mask]
                                region_prio[mask] = prio
                                region_occ[mask] = True

            if link == 0 or link >= max_sprites:
                break
            idx = link

        return spr_cram, spr_prio

    def render_frame(self) -> np.ndarray:
        """
        Called once per frame (60 Hz).
        If neural_renderer is attached, dispatches VDP state tensors to GPU.
        """
        if self.neural_renderer is not None:
            return self.neural_renderer(
                self.vram, self.cram, self.vsram, self.regs
            )

        palette = self._decode_cram_palette()
        bg_cram_idx = int(self.regs[7]) & 0x3F

        # Display Enable check (Reg 1 bit 6)
        if not (int(self.regs[1]) & 0x40):
            frame = np.empty((224, 320, 3), dtype=np.uint8)
            frame[:, :] = palette[bg_cram_idx]
            return frame

        # H40 (320px) vs H32 (256px) mode from Reg 12 bit 0
        screen_w = 320 if (int(self.regs[12]) & 0x01) else 256
        screen_h = 224

        tiles = self._decode_all_tiles()

        # Plane A Name Table (Reg 2 bits 5-3 << 10), Plane B Name Table (Reg 4 bits 2-0 << 13)
        plane_a_addr = (int(self.regs[2]) & 0x38) << 10
        plane_b_addr = (int(self.regs[4]) & 0x07) << 13

        # TEMPORARY DEBUG: Dump H-scroll table once
        hscroll_base = (int(self.regs[13]) & 0x3F) << 10
        hscroll_mode = int(self.regs[11]) & 0x03

        if (
            not getattr(self, "_hscroll_debug_dumped", False)
            and hscroll_mode == 0x03
        ):
            print(f"\n[VDP DEBUG] H-Scroll Table @ 0x{hscroll_base:04X}")

            for y in range(16):
                addr = (hscroll_base + y * 4) & 0xFFFF

                pa = (
                    (int(self.vram[addr]) << 8)
                    | int(self.vram[(addr + 1) & 0xFFFF])
                )

                pb = (
                    (int(self.vram[(addr + 2) & 0xFFFF]) << 8)
                    | int(self.vram[(addr + 3) & 0xFFFF])
                )

                print(
                    f"Line {y:02d}: "
                    f"Plane A = 0x{pa:04X} (0x{pa & 0x03FF:03X}) | "
                    f"Plane B = 0x{pb:04X} (0x{pb & 0x03FF:03X})"
                )




        pb_cram, pb_prio = self._render_plane(plane_b_addr, tiles, True, screen_w, screen_h)
        pa_cram, pa_prio = self._render_plane(plane_a_addr, tiles, False, screen_w, screen_h)
        win_cram, win_prio, win_mask = self._render_window(tiles, screen_w, screen_h)
        pa_cram = np.where(win_mask, win_cram, pa_cram)
        pa_prio = np.where(win_mask, win_prio, pa_prio)
        sp_cram, sp_prio = self._render_sprites(tiles, screen_w, screen_h)

        # Priority compositing order (back to front):
        # 1. Backdrop -> 2. Low Plane B -> 3. Low Plane A -> 4. Low Sprites
        # -> 5. High Plane B -> 6. High Plane A -> 7. High Sprites
        final_idx = np.full((screen_h, screen_w), bg_cram_idx, dtype=np.uint8)

        low_pb = (pb_cram != 0) & (~pb_prio)
        final_idx[low_pb] = pb_cram[low_pb]

        low_pa = (pa_cram != 0) & (~pa_prio)
        final_idx[low_pa] = pa_cram[low_pa]

        low_sp = (sp_cram != 0) & (~sp_prio)
        final_idx[low_sp] = sp_cram[low_sp]

        high_pb = (pb_cram != 0) & pb_prio
        final_idx[high_pb] = pb_cram[high_pb]

        high_pa = (pa_cram != 0) & pa_prio
        final_idx[high_pa] = pa_cram[high_pa]

        high_sp = (sp_cram != 0) & sp_prio
        final_idx[high_sp] = sp_cram[high_sp]

        rendered = palette[final_idx]
        if screen_w == 320:
            return rendered

        # Center H32 (256px) output inside the 320x224 framebuffer
        frame = np.zeros((224, 320, 3), dtype=np.uint8)
        frame[:, 32:288] = rendered
        return frame


class VDPEntryTable(BitStruct[np.ndarray]):
    """Vectorized view over Nametable Entries (Plane A / Plane B / Window)."""
    priority = BitField(lsb=15, width=1)
    pal_line = BitField(lsb=13, width=2)
    v_flip   = BitField(lsb=12, width=1)
    h_flip   = BitField(lsb=11, width=1)
    tile_idx = BitField(lsb=0,  width=11)

    def __init__(self, raw: np.ndarray) -> None:
        super().__init__(raw.astype(np.uint16, copy=False))


class SpriteWord0(BitStruct[np.ndarray]):
    """Word 0 of Sprite Attribute Entry: Vertical Position (bits 9-0)."""
    y_raw = BitField(lsb=0, width=10)


class SpriteWord1(BitStruct[np.ndarray]):
    """Word 1 of Sprite Attribute Entry: Width, Height, and Next Link."""
    h_size = BitField(lsb=10, width=2)  # Bits 11-10: Width in tiles minus 1 (0..3 -> 1..4)
    v_size = BitField(lsb=8,  width=2)  # Bits 9-8:   Height in tiles minus 1 (0..3 -> 1..4)
    link   = BitField(lsb=0,  width=7)  # Bits 6-0:   Next sprite index in linked list (0..79)


class SpriteWord3(BitStruct[np.ndarray]):
    """Word 3 of Sprite Attribute Entry: Horizontal Position (bits 8-0)."""
    x_raw = BitField(lsb=0, width=9)


class SpriteAttributeTable:
    """Vectorized view over all 80 sprites in VRAM (8 bytes per sprite)."""
    _w0: SpriteWord0
    _w1: SpriteWord1
    _w2: VDPEntryTable
    _w3: SpriteWord3

    def __init__(self, vram: VideoMemory, base_addr: int) -> None:
        # View all 80 sprites as an (80, 4) array of native uint16 words via VideoMemory
        words = vram.words(offset=base_addr, count=80 * 4, shape=(80, 4))
        self._w0 = SpriteWord0(words[:, 0])
        self._w1 = SpriteWord1(words[:, 1])
        self._w2 = VDPEntryTable(words[:, 2])  # Reuses Priority, Palette, Flips, Tile Index!
        self._w3 = SpriteWord3(words[:, 3])

    @property
    def y(self) -> NDArray[np.int16]:
        return self._w0.y_raw.astype(np.int16) - 128

    @property
    def x(self) -> NDArray[np.int16]:
        return self._w3.x_raw.astype(np.int16) - 128

    @property
    def width_tiles(self) -> NDArray[np.uint16]:
        return self._w1.h_size + 1

    @property
    def height_tiles(self) -> NDArray[np.uint16]:
        return self._w1.v_size + 1

    @property
    def link(self) -> NDArray[np.uint16]:
        return self._w1.link

    @property
    def attrs(self) -> VDPEntryTable:
        """Reuses VDPEntryTable directly for sprite tile/palette/flip flags."""
        return self._w2


class CRAMColor(BitStruct[np.ndarray]):
    """Vectorized view over 9-bit Sega Genesis CRAM entries (0000 BBB0 GGG0 RRR0)."""
    blue  = BitField(lsb=9, width=3)  # Bits 11-9: Blue (0..7)
    green = BitField(lsb=5, width=3)  # Bits 7-5:  Green (0..7)
    red   = BitField(lsb=1, width=3)  # Bits 3-1:  Red (0..7)


#Pattern Table (4bpp 8x8 Tiles decoded into clean (2048, 8, 8) pixel grid)
class PatternTable:
    """Decodes raw 4bpp VRAM tiles into a clean (2048, 8, 8) palette-index array."""
    _vram: VideoMemory

    def __init__(self, vram: VideoMemory) -> None:
        self._vram = vram
        self._cache_key: bytes | None = None
        self._cache_tiles: NDArray[np.uint8] | None = None

    def decode_all(self) -> NDArray[np.uint8]:
        raw_bytes = self._vram.bytes(offset=0, count=2048 * 32)
        key = raw_bytes.tobytes()
        if key == self._cache_key and self._cache_tiles is not None:
            return self._cache_tiles
        #raw_bytes = np.frombuffer(self._vram, dtype=np.uint8, count=2048 * 32)
        hi_nibbles = (raw_bytes >> 4) & 0x0F
        lo_nibbles = raw_bytes & 0x0F
        # Interleave high and low nibbles into 64 pixels per tile -> (2048, 8, 8)
        pixels = np.empty(2048 * 64, dtype=np.uint8)
        pixels[0::2] = hi_nibbles
        pixels[1::2] = lo_nibbles
        tiles = pixels.reshape(2048, 8, 8)
        self._cache_key = key
        self._cache_tiles = tiles
        return pixels.reshape(2048, 8, 8)


# CRAM Color Palette (Decodes 9-bit BGR -> RGB888 automatically) ---
class CRAMView:
    """Exposes CRAM as a clean (4, 16, 3) RGB888 color lookup table."""
    _cram: VideoMemory

    def __init__(self, cram: VideoMemory):
        self._cram = cram
        self._cache_key: bytes | None = None
        self._cache_rgb: NDArray[np.uint8] | None = None

    @property
    def rgb888(self) -> NDArray[np.uint8]:
        raw_words = self._cram.words(offset=0, count=64, shape=(4, 16))
        key = raw_words.tobytes()
        if key == self._cache_key and self._cache_rgb is not None:
            return self._cache_rgb
        #colors = CRAMColor(self._cram.words(offset=0, count=64, shape=(4, 16)))
        colors = CRAMColor(raw_words)
        rgb = np.stack([colors.red * 36, colors.green * 36, colors.blue * 36], axis=-1).astype(np.uint8)
        self._cache_key = key
        self._cache_rgb = rgb
        return rgb
        # Scale 3-bit hardware levels (0..7) to 8-bit RGB (0..252)
        #return np.stack([colors.red * 36, colors.green * 36, colors.blue * 36], axis=-1).astype(np.uint8)


#VDP Control Port Command Word (Replaces 0xE000 / 0xC000 / CD0-CD5 masks) ---
class VDPCommandWord(BitStruct[int]):
    """32-bit VDP Control Port command split cleanly into target, mode, and address."""
    # Upper 16 bits (First write)
    cd_low   = BitField(lsb=30, width=2)   # Bits 31-30: CD1-CD0
    addr_low = BitField(lsb=16, width=14)  # Bits 29-16: A13-A0
    # Lower 16 bits (Second write)
    cd_high  = BitField(lsb=4,  width=4)   # Bits 7-4:   CD5-CD2
    addr_hi  = BitField(lsb=0,  width=2)   # Bits 1-0:   A15-A14

    @property
    def target_code(self) -> int:
        return (self.cd_high << 2) | self.cd_low

    @property
    def address(self) -> int:
        return (self.addr_hi << 14) | self.addr_low


class DMAMode(IntEnum):
    MEM_TO_VDP_A = 0b00  # 68K Bus -> VRAM/CRAM/VSRAM
    MEM_TO_VDP_B = 0b01  # 68K Bus -> VRAM/CRAM/VSRAM (bit 6 ignored by hardware)
    VRAM_FILL    = 0b10  # Fills VRAM with next Data Port write
    VRAM_COPY    = 0b11  # Copies bytes inside VRAM -> VRAM


class VideoMemory:
    """Big-endian 16-bit word wrapper over VRAM, CRAM, or VSRAM with automatic wrapping and NumPy views."""
    def __init__(self, size_bytes: int, addr_mask: int | None = None) -> None:
        self.buf: bytearray = bytearray(size_bytes)
        self.size: int = size_bytes
        self.mask: int | None = addr_mask  # Power-of-2 mask (0xFFFF for VRAM, 0x7F for CRAM), or None for VSRAM

    def _wrap(self, addr: int) -> int:
        return (addr & self.mask) if self.mask is not None else (addr % self.size)

    def read8(self, addr: int) -> int:
        return self.buf[self._wrap(addr)]

    def write8(self, addr: int, val: int) -> None:
        self.buf[self._wrap(addr)] = val & 0xFF

    def read16(self, addr: int) -> int:
        a = self._wrap(addr & ~1)
        return (self.buf[a] << 8) | self.buf[a + 1]

    def write16(self, addr: int, val: int) -> None:
        a = self._wrap(addr & ~1)
        self.buf[a]     = (val >> 8) & 0xFF
        self.buf[a + 1] = val & 0xFF

    def words(self, offset: int = 0, count: int | None = None, shape: tuple[int, ...] | None = None) -> np.ndarray:
        """Returns a native uint16 NumPy view/array of big-endian 16-bit words starting at `offset`."""
        wrapped_offset = self._wrap(offset & ~1)
        max_words = (self.size - wrapped_offset) // 2
        word_count = max_words if count is None else min(count, max_words)

        arr = np.frombuffer(self.buf, dtype=">u2", count=word_count, offset=wrapped_offset).astype(np.uint16, copy=False)
        return arr.reshape(shape) if shape is not None else arr

    def bytes(self, offset: int = 0, count: int | None = None) -> np.ndarray:
        """Returns a zero-copy uint8 NumPy view over raw bytes starting at `offset`."""
        wrapped_offset = self._wrap(offset)
        max_bytes = self.size - wrapped_offset
        byte_count = max_bytes if count is None else min(count, max_bytes)
        return np.frombuffer(self.buf, dtype=np.uint8, count=byte_count, offset=wrapped_offset)


class VDPCode(BitStruct[int]):
    """Decomposes the 6-bit VDP Control Port target code (CD5..CD0)."""
    dma_flag = BitField(lsb=5, width=1)  # Bit 5 (CD5): 1 = DMA transfer, 0 = CPU access
    ram_code = BitField(lsb=0, width=5)  # Bits 4-0 (CD4..CD0): Destination RAM & R/W mode


class VDPTarget(IntEnum):
    VRAM_READ   = 0b000000
    VRAM_WRITE  = 0b000001
    CRAM_WRITE  = 0b000011
    VSRAM_READ  = 0b000100
    VSRAM_WRITE = 0b000101
    CRAM_READ   = 0b001000
    DMA_VRAM    = 0b100001
    DMA_CRAM    = 0b100011
    DMA_VSRAM   = 0b100101

    @property
    def is_dma(self) -> bool:
        return bool(VDPCode(self).dma_flag)

    @property
    def base_write_target(self) -> Self:
        """Strips the DMA bit (CD5) to yield the destination RAM (VRAM/CRAM/VSRAM)."""
        return self.__class__(VDPCode(self).ram_code)

class VDPRegisterWrite(BitStruct[int]):
    """Decodes a 16-bit VDP register write command (e.g., 0x8230 -> Reg 2 = 0x30)."""
    prefix  = BitField(lsb=13, width=3)  # Always 0b100 (0x8000 >> 13) for register writes
    reg_num = BitField(lsb=8,  width=5)  # Bits 12-8: Register index (0-23)
    data    = BitField(lsb=0,  width=8)  # Bits 7-0:  Register payload byte

    @property
    def is_register_write(self) -> bool:
        return self.prefix == 0b100


class VDPStatusRegister(BitStruct[int]):
    """Readable 16-bit VDP status flags returned by Control Port reads."""
    empty_fifo  = BitField(lsb=9, width=1)
    full_fifo   = BitField(lsb=8, width=1)
    vint_active = BitField(lsb=7, width=1)
    sprite_ovf  = BitField(lsb=6, width=1)
    sprite_col  = BitField(lsb=5, width=1)
    odd_frame   = BitField(lsb=4, width=1)
    vblank      = BitField(lsb=3, width=1)
    hblank      = BitField(lsb=2, width=1)
    dma_busy    = BitField(lsb=1, width=1)
    pal_mode    = BitField(lsb=0, width=1)



class VDPCommandLatch(BitStruct[int]):
    """32-bit VDP Control Port command assembled from two 16-bit writes."""
    first_word  = BitField(lsb=16, width=16)
    second_word = BitField(lsb=0,  width=16)

    # Decoded fields across the 32-bit command:
    cd_low      = BitField(lsb=30, width=2)   # CD1-CD0
    addr_low    = BitField(lsb=16, width=14)  # A13-A0
    cd_high     = BitField(lsb=4,  width=4)   # CD5-CD2
    addr_hi     = BitField(lsb=0,  width=2)   # A15-A14

    @property
    def target(self) -> int:
        return (self.cd_high << 2) | self.cd_low

    @property
    def address(self) -> int:
        return (self.addr_hi << 14) | self.addr_low

class MemoryBus(Protocol):
    """Minimal bus interface required by VDPDevice for 68K -> VDP DMA transfers."""
    def read16(self, raw_addr: int) -> int: ...


class VDPDevice:
    bus: MemoryBus
    regs: VDPRegisters
    vram: VideoMemory
    cram: VideoMemory
    vsram: VideoMemory
    status: VDPStatusRegister
    cmd: VDPCommandLatch
    pending_second_word: bool
    pending_dma_fill = bool
    target: int
    addr: int

    scanline: int
    h_counter: int
    psg: Any
    renderer: ScanlineRenderer

    def __init__(self, bus: MemoryBus, psg: Any = None) -> None:
        self.bus = bus
        self.regs = VDPRegisters()
        self.vram = VideoMemory(0x10000, addr_mask=0xFFFF)
        self.cram = VideoMemory(0x80, addr_mask=0x7F)
        self.vsram = VideoMemory(0x50, addr_mask=None)  # 80 bytes (non-power-of-2)

        # Clean state objects instead of loose integer flags
        self.status = VDPStatusRegister(0x3400)  # Default idle flags
        self.cmd = VDPCommandLatch(0)
        self.pending_second_word = False
        self.pending_dma_fill = False

        self.pending_vint = False

        self.target = VDPTarget.VRAM_READ
        self.addr = 0

        self.scanline = 0
        self.h_counter = 0
        self.psg = psg
        self.renderer = ScanlineRenderer(self.vram, self.cram, self.vsram, self.regs)

        # Port dispatch tables (mirrors handled automatically)
        self._read_ports = {
            0x00: self._read_data_port,
            0x02: self._read_data_port,
            0x04: self._read_control_port,
            0x06: self._read_control_port,
            0x08: self._read_hv_counter,
            0x0A: self._read_hv_counter,
        }
        self._write_ports = {
            0x00: self._write_data_port,
            0x02: self._write_data_port,
            0x04: self._write_control_port,
            0x06: self._write_control_port,
            0x11: self._write_psg,
        }

        # Data Port Read/Write Dispatch Tables
        self._data_readers: dict[int, Callable[[], int]] = {
            VDPTarget.VRAM_READ: lambda: self.vram.read16(self.addr),
            VDPTarget.CRAM_READ:  lambda: self.cram.read16(self.addr),
            VDPTarget.VSRAM_READ: lambda: self.vsram.read16(self.addr),
        }
        self._data_writers: dict[int, Callable[[int], None]] = {
            VDPTarget.VRAM_WRITE:  self._write_vram_word,
            VDPTarget.CRAM_WRITE:  lambda val: self.cram.write16(self.addr, val),
            VDPTarget.VSRAM_WRITE: lambda val: self.vsram.write16(self.addr, val),
        }

    # --- Helper for VDP Address Auto-Increment ---
    def _advance_addr(self) -> None:
        self.addr = (self.addr + self.regs.auto_increment) & 0xFFFF

    def _write_vram_word(self, val: int) -> None:
        # Mega Drive hardware quirk: odd VRAM write addresses byte-swap the 16-bit word
        if self.addr & 1:
            val = ((val & 0xFF) << 8) | ((val >> 8) & 0xFF)
        self.vram.write16(self.addr, val)

    # --- Bus Entry Points (Zero bitmasks, zero address math) ---
    def read16(self, offset: int) -> int:
        handler = self._read_ports.get(offset)
        return handler() if handler else 0xFFFF

    def write16(self, offset: int, value: int) -> None:
        handler = self._write_ports.get(offset)
        if handler:
            handler(value)

    # --- Control Port Logic ---
    def _read_control_port(self) -> int:
        self.pending_second_word = False
        val = self.status._raw
        self.status.vint_active = 0  # Reading status clears V-Int flag cleanly!
        return val

    def _write_control_port(self, word: int) -> None:
        if not self.pending_second_word:
            packet = VDPRegisterWrite(word)
            if packet.is_register_write:
                old_vint = self.regs.vint_enable
                self.regs.write(packet.reg_num, packet.data)
                if packet.reg_num == 1 and not old_vint and self.regs.vint_enable and self.status.vint_active:
                    self.pending_vint = True
                return

            # First word of a 32-bit address/DMA command
            self.cmd.first_word = word
            self.pending_second_word = True
        else:
            # Second word completes the 32-bit command
            self.cmd.second_word = word
            self.pending_second_word = False
            self.target = self.cmd.target
            self.addr = self.cmd.address
            self._check_dma_trigger()

    # --- Data Port Read / Write ($C00000 / $C00002) ---
    def _read_data_port(self) -> int:
        self.pending_second_word = False
        reader = self._data_readers.get(self.target)
        val = reader() if reader else 0x0000
        self._advance_addr()
        return val

    def _write_data_port(self, word: int) -> None:
        self.pending_second_word = False

        # 1. If a DMA Fill command was just armed, this Data Port write triggers the fill!
        if self.pending_dma_fill:
            self.pending_dma_fill = False
            self._run_dma_fill(word)
            return

        # 2. Normal CPU write to VRAM / CRAM / VSRAM
        writer = self._data_writers.get(self.target)
        if writer:
            writer(word)
        self._advance_addr()

    # --- DMA Engine (Triggered by Control Port Second Word) ---
    def _check_dma_trigger(self) -> None:
        try:
            target_enum = VDPTarget(self.target)
        except ValueError:
            return

        if not (target_enum.is_dma and self.regs.dma_enable):
            return

        mode = DMAMode(self.regs.dma_mode)
        if mode in (DMAMode.MEM_TO_VDP_A, DMAMode.MEM_TO_VDP_B):
            self._run_dma_mem_to_vdp(target_enum.base_write_target)
        elif mode == DMAMode.VRAM_FILL:
            # Hardware waits for the very next Data Port write to supply the fill byte
            self.pending_dma_fill = True
        elif mode == DMAMode.VRAM_COPY:
            self._run_dma_vram_copy()

    def _run_dma_mem_to_vdp(self, dest_target: VDPTarget) -> None:
        writer = self._data_writers.get(dest_target)
        if not writer:
            return

        src_addr = self.regs.dma_source_addr
        words_remaining = self.regs.dma_length

        for _ in range(words_remaining):
            # Hardware rule: VDP DMA source registers store 23 bits (A22..A1).
            # If A22 is set (0x400000..0x7FFFFF), the Genesis bus sets A23=1 -> 0xC00000..0xFFFFFF (Work RAM).
            bus_addr = (src_addr | 0x800000) if (src_addr & 0x400000) else src_addr
            word = self.bus.read16(bus_addr)
            writer(word)
            self._advance_addr()
            # 68K DMA source wraps within a 128KB bank (bits 16-1)
            src_addr = (src_addr & 0xFE0000) | ((src_addr + 2) & 0x01FFFF)

        self._update_dma_registers(src_addr)

    def _run_dma_fill(self, fill_word: int) -> None:
        # First, write the full 16-bit word to the current VRAM address
        self._write_vram_word(fill_word)
        self._advance_addr()

        # Then repeatedly write the upper byte to (addr ^ 1) for dma_length iterations
        fill_byte = (fill_word >> 8) & 0xFF
        for _ in range(self.regs.dma_length):
            self.vram.write8(self.addr ^ 1, fill_byte)
            self._advance_addr()

        self.regs.dma_len_low = 0
        self.regs.dma_len_high = 0

    def _run_dma_vram_copy(self) -> None:
        src_addr = (self.regs.dma_src_mid << 8) | self.regs.dma_src_low
        for _ in range(self.regs.dma_length):
            byte_val = self.vram.read8(src_addr ^ 1)
            self.vram.write8(self.addr ^ 1, byte_val)
            src_addr = (src_addr + 1) & 0xFFFF
            self._advance_addr()

        self.regs.dma_len_low = 0
        self.regs.dma_len_high = 0

    def _update_dma_registers(self, final_src_addr: int) -> None:
        """Updates Regs 19-22 after transfer so sequential DMAs continue seamlessly."""
        word_addr = final_src_addr >> 1
        self.regs.dma_len_low  = 0
        self.regs.dma_len_high  = 0
        self.regs.dma_src_low  = word_addr & 0xFF
        self.regs.dma_src_mid = (word_addr >> 8) & 0xFF

    # --- H/V Counter & PSG Port Handlers ---
    def _read_hv_counter(self) -> int:
        """Returns 16-bit H/V beam position (upper byte = V counter, lower byte = H counter)."""
        v_cnt = self.scanline & 0xFF
        h_cnt = self.h_counter & 0xFF
        return (v_cnt << 8) | h_cnt

    def _write_psg(self, value: int) -> None:
        """Forwards SN76489 PSG writes ($C00011 / $C00013 / $C00015 / $C00017)."""
        if self.psg is not None:
            self.psg.write(value & 0xFF)

    # --- 8-Bit Bus Interface (Satisfies BusDevice Protocol for 68000 MOVE.B) ---
    def read8(self, offset: int) -> int:
        word = self.read16(offset & ~1)
        return (word >> 8) & 0xFF if (offset & 1) == 0 else (word & 0xFF)

    def write8(self, offset: int, value: int) -> None:
        byte = value & 0xFF
        # Odd offsets in $C00010-$C00017 (0x11, 0x13, 0x15, 0x17) target the SN76489 PSG
        if 0x10 <= offset <= 0x17 and (offset & 1) == 1:
            self._write_psg(byte)
            return

        # Sega Genesis VDP quirk: 8-bit writes to Data/Control duplicate the byte into both halves
        self.write16(offset & ~1, (byte << 8) | byte)

    def step_scanline(self, line: int, render: bool = True) -> int | None:
        """Advances VDP by 1 scanline (0..261 NTSC) and returns IRQ level (4 or 6) if triggered."""
        self.scanline = line
        active_height = self.regs.screen_height  # 224 (NTSC) or 240 (PAL)

        # 1. Active display lines (0..223)
        if line < active_height:
            self.status.vblank = 0
            if render:
                self.renderer.render_scanline(line)

            # H-Int counter decrements on every active scanline
            if line == 0:
                self._hint_counter = self.regs.hint_counter
            else:
                self._hint_counter -= 1
                if self._hint_counter < 0:
                    self._hint_counter = self.regs.hint_counter
                    if self.regs.hint_enable:
                        return 4  # Level 4 Horizontal Interrupt

        # 2. Start of V-Blank (line 224)
        elif line == active_height:
            self.status.vblank = 1
            self.status.vint_active = 1
            if self.regs.vint_enable:
                return 6  # Level 6 Vertical Blank Interrupt

        return None


class VDPRegisters:
    """Clean, declarative interface over the 24 Sega Genesis VDP registers."""
    _regs: bytearray
    
    def __init__(self):
        self._regs = bytearray(24)

    def write(self, reg_num: int, value: int):
        if 0 <= reg_num < 24:
            self._regs[reg_num] = value & 0xFF

    # --- Reg 0: Mode Register 1 ---
    hint_enable      = RegField(reg=0, lsb=4, width=1)
    hv_latch         = RegField(reg=0, lsb=1, width=1)

    # --- Reg 1: Mode Register 2 ---
    display_enable   = RegField(reg=1, lsb=6, width=1)
    vint_enable      = RegField(reg=1, lsb=5, width=1)
    dma_enable       = RegField(reg=1, lsb=4, width=1)
    pal_height       = RegField(reg=1, lsb=3, width=1)  # 0 = 224px (28 cells), 1 = 240px (30 cells)
    mode5_enable     = RegField(reg=1, lsb=2, width=1)  # 1 = Genesis VDP mode

    # --- Reg 2, 3, 4: Plane Base Addresses (Auto-shifted to exact VRAM byte offsets!) ---
    plane_a_addr     = RegField(reg=2, lsb=3, width=3, shift_left=13)  # Bits 5-3 -> $0000..$E000
    window_addr      = RegField(reg=3, lsb=1, width=5, shift_left=11)  # Bits 5-1 -> $0000..$F800
    plane_b_addr     = RegField(reg=4, lsb=0, width=3, shift_left=13)  # Bits 2-0 -> $0000..$E000

    # --- Reg 5 & 13: Sprite & HScroll Table Base Addresses ---
    sprite_addr      = RegField(reg=5,  lsb=0, width=7, shift_left=9)  # Bits 6-0 -> $0000..$FE00
    hscroll_addr     = RegField(reg=13, lsb=0, width=6, shift_left=10) # Bits 5-0 -> $0000..$FC00

    # --- Reg 7 & 10: Background Color & H-Int Counter ---
    bg_pal_line      = RegField(reg=7,  lsb=4, width=2)
    bg_color_idx     = RegField(reg=7,  lsb=0, width=4)
    hint_counter     = RegField(reg=10, lsb=0, width=8)

    # --- Reg 11: Mode Register 3 (Scroll Modes) ---
    ext_int_enable   = RegField(reg=11, lsb=3, width=1)
    vscroll_mode     = RegField(reg=11, lsb=2, width=1)  # 0 = Full screen, 1 = 2-cell columns
    hscroll_mode     = RegField(reg=11, lsb=0, width=2)  # 0=Full, 2=Cell, 3=Line

    # --- Reg 12: Mode Register 4 (Screen Width & Interlace) ---
    h40_mode         = RegField(reg=12, lsb=0, width=1)  # 0 = 256px (H32), 1 = 320px (H40)
    shadow_highlight = RegField(reg=12, lsb=3, width=1)
    interlace_mode   = RegField(reg=12, lsb=1, width=2)

    # --- Reg 15: Auto-Increment ---
    auto_increment   = RegField(reg=15, lsb=0, width=8)

    # --- Reg 16: Plane Size ---
    plane_height_bits= RegField(reg=16, lsb=4, width=2)
    plane_width_bits = RegField(reg=16, lsb=0, width=2)

    # --- Reg 17 & 18: Window Position ---
    window_right     = RegField(reg=17, lsb=7, width=1)
    window_h_pos     = RegField(reg=17, lsb=0, width=5)
    window_down      = RegField(reg=18, lsb=7, width=1)
    window_v_pos     = RegField(reg=18, lsb=0, width=5)

    # --- Reg 19..23: DMA Length & Source Address ---
    dma_len_low      = RegField(reg=19, lsb=0, width=8)
    dma_len_high     = RegField(reg=20, lsb=0, width=8)
    dma_src_low      = RegField(reg=21, lsb=0, width=8)
    dma_src_mid      = RegField(reg=22, lsb=0, width=8)
    dma_src_high     = RegField(reg=23, lsb=0, width=6)  # Bits 5-0 (excludes mode bits!)
    dma_mode         = RegField(reg=23, lsb=6, width=2)  # 0/1 = 68K->VDP, 2 = Fill, 3 = Copy

    # --- Computed High-Level Properties (Zero magic math in renderer!) ---
    @property
    def screen_width(self) -> int:
        return 320 if self.h40_mode else 256

    @property
    def screen_height(self) -> int:
        return 240 if self.pal_height else 224

    @property
    def plane_width_tiles(self) -> int:
        return (32, 64, 32, 128)[self.plane_width_bits]

    @property
    def plane_height_tiles(self) -> int:
        return (32, 64, 32, 128)[self.plane_height_bits]

    @property
    def dma_length(self) -> int:
        length = (self.dma_len_high << 8) | self.dma_len_low
        return 0x10000 if length == 0 else length

    @property
    def dma_source_addr(self) -> int:
        # Automatically combines Reg 21-23 and multiplies by 2 for 68K byte address
        word_addr = (self.dma_src_high << 16) | (self.dma_src_mid << 8) | self.dma_src_low
        return word_addr << 1

#==========================================================

class HScrollTable:
    """Vectorized view over the VRAM H-Scroll table (outputs 1 offset per scanline)."""
    _table: NDArray[np.int16]
    _mode: int
    _height: int

    def __init__(self, vram: VideoMemory, base_addr: int, mode: int, screen_height: int = 224):
        # Load 240 pairs of big-endian 16-bit words -> shape (240, 2)
        # Column 0 = Plane A, Column 1 = Plane B
        raw = vram.words(offset=base_addr, count=240 * 2, shape=(240, 2))
        self._table = (raw & 0x03FF).astype(np.int16)
        self._mode = mode
        self._height = screen_height

    def _resolve_plane(self, plane_col: int) -> np.ndarray:
        col = self._table[:, plane_col]

        if self._mode == 0:    # Full-screen scroll (repeat line 0 for all scanlines)
            return np.full(self._height, col[0], dtype=np.int16)
        elif self._mode == 2:  # 8-pixel tile-row scroll (sample every 8th entry, repeat 8x)
            cell_rows = col[0 : self._height : 8]
            return np.repeat(cell_rows, 8)[: self._height]
        else:                  # Mode 3 (or 1): Per-scanline scroll
            return col[: self._height]

    @property
    def plane_a(self) -> np.ndarray:
        """Returns 1D array of shape (screen_height,) with horizontal pixel shifts for Plane A."""
        return self._resolve_plane(0)

    @property
    def plane_b(self) -> np.ndarray:
        """Returns 1D array of shape (screen_height,) with horizontal pixel shifts for Plane B."""
        return self._resolve_plane(1)


class VScrollTable:
    """Vectorized view over VSRAM (outputs 1 vertical pixel offset per X column)."""
    _table: NDArray[np.int16]
    _mode: int
    _height: int

    def __init__(self, vsram: VideoMemory, mode: int, screen_width: int = 320):
        # Load 20 pairs of big-endian 16-bit words -> shape (20, 2)
        # Column 0 = Plane A, Column 1 = Plane B
        raw = vsram.words(offset=0, count=20 * 2, shape=(20, 2))
        self._table = (raw & 0x03FF).astype(np.int16)
        self._mode = mode
        self._width = screen_width

    def _resolve_plane(self, plane_col: int) -> np.ndarray:
        col = self._table[:, plane_col]

        if self._mode == 0:  # Full-screen vertical scroll (repeat entry 0 across screen width)
            return np.full(self._width, col[0], dtype=np.int16)
        else:                # 2-cell (16-pixel) column scroll (repeat each of 20 entries 16x)
            return np.repeat(col, 16)[: self._width]

    @property
    def plane_a(self) -> np.ndarray:
        """Returns 1D array of shape (screen_width,) with vertical pixel shifts for Plane A."""
        return self._resolve_plane(0)

    @property
    def plane_b(self) -> np.ndarray:
        """Returns 1D array of shape (screen_width,) with vertical pixel shifts for Plane B."""
        return self._resolve_plane(1)


#==================================================================================
class VDPPlane:
    """2D Nametable view over Plane A, Plane B, or Window in VRAM."""
    _vram: VideoMemory
    _base_addr: int
    width: int
    height: int

    def __init__(self, vram: VideoMemory, base_addr: int, width: int, height: int) -> None:
        self._vram = vram
        self._base_addr = base_addr
        self.width = width    # Plane width in tiles (32, 64, or 128)
        self.height = height  # Plane height in tiles (32, 64, or 128)

    @property
    def entries(self) -> VDPEntryTable:
        """Returns a 2D (height, width) VDPEntryTable view over the nametable in VRAM."""
        raw_grid = self._vram.words(
            offset=self._base_addr,
            count=self.width * self.height,
            shape=(self.height, self.width),
        )
        return VDPEntryTable(raw_grid)


class ScanlineRenderer:
    """Vectorized per-scanline VDP compositor supporting mid-frame raster effects."""
    vram: VideoMemory
    cram: VideoMemory
    vsram: VideoMemory
    regs: VDPRegisters
    patterns: PatternTable
    cram_view: CRAMView
    framebuffer: NDArray[np.uint8]

    def __init__(
        self,
        vram: VideoMemory,
        cram: VideoMemory,
        vsram: VideoMemory,
        regs: VDPRegisters,
    ) -> None:
        self.vram = vram
        self.cram = cram
        self.vsram = vsram
        self.regs = regs
        self.patterns = PatternTable(vram)
        self.cram_view = CRAMView(cram)

        # Pre-allocate the maximum PAL framebuffer (240 x 320 x 3) once
        self.framebuffer = np.zeros((240, 320, 3), dtype=np.uint8)
        self._x_coords_map = {
            256: np.arange(256, dtype=np.int16),
            320: np.arange(320, dtype=np.int16),
        }
        self._plane_cache: dict[tuple[int, int, int], tuple[bytes, VDPEntryTable]] = {}

    def render_scanline(self, y: int) -> None:
        """Composites a single horizontal scanline `y` using the VDP's exact state on that line."""
        w = self.regs.screen_width
        palette_rgb = self.cram_view.rgb888  # Live CRAM snapshot -> (4, 16, 3)

        # If display is blanked on this line, fill scanline with Backdrop Color (Reg 7)
        if not self.regs.display_enable:
            self.framebuffer[y, :w] = palette_rgb[self.regs.bg_pal_line, self.regs.bg_color_idx]
            return

        # 1. Decode 4bpp tiles -> (2048, 8, 8)
        tiles = self.patterns.decode_all()

        # 2. Sample H-Scroll and V-Scroll specifically for scanline `y`
        x_coords = self._x_coords_map[w]
        hscroll = HScrollTable(self.vram, self.regs.hscroll_addr, self.regs.hscroll_mode, y + 1)
        vscroll = VScrollTable(self.vsram, self.regs.vscroll_mode, w)

        # 3. Sample Plane B & Plane A (1D arrays of length `w`)
        plane_b_idx, plane_b_pri = self._sample_plane_line(
            base_addr=self.regs.plane_b_addr,
            y=y,
            x_coords=x_coords,
            h_offset=int(hscroll.plane_b[y]),
            v_offsets=vscroll.plane_b,
            tiles=tiles,
        )
        plane_a_idx, plane_a_pri = self._sample_plane_line(
            base_addr=self.regs.plane_a_addr,
            y=y,
            x_coords=x_coords,
            h_offset=int(hscroll.plane_a[y]),
            v_offsets=vscroll.plane_a,
            tiles=tiles,
        )

        # 4. Overlay Window Plane onto Plane A where active on scanline `y`
        win_mask = self._window_line_mask(y, x_coords)
        if np.any(win_mask):
            win_idx, win_pri = self._sample_window_line(y, x_coords, tiles)
            plane_a_idx = np.where(win_mask, win_idx, plane_a_idx)
            plane_a_pri = np.where(win_mask, win_pri, plane_a_pri)

        # 5. Render Sprites intersecting scanline `y`
        spr_lo_idx, spr_hi_idx = self._render_sprite_line(y, w, tiles)

        # 6. Composite 1D Scanline Back-to-Front
        backdrop_idx = (self.regs.bg_pal_line << 4) | self.regs.bg_color_idx
        line_idx = np.full(w, backdrop_idx, dtype=np.uint8)

        def blit_line(layer_idx: NDArray[np.uint8], condition: NDArray[np.bool_]) -> None:
            opaque = ((layer_idx & 0x0F) != 0) & condition
            line_idx[opaque] = layer_idx[opaque]

        blit_line(plane_b_idx, plane_b_pri == 0)   # 1. Low-priority Plane B
        blit_line(plane_a_idx, plane_a_pri == 0)   # 2. Low-priority Plane A / Window
        blit_line(spr_lo_idx,  spr_lo_idx != 0)    # 3. Low-priority Sprites
        blit_line(plane_b_idx, plane_b_pri == 1)   # 4. High-priority Plane B
        blit_line(plane_a_idx, plane_a_pri == 1)   # 5. High-priority Plane A / Window
        blit_line(spr_hi_idx,  spr_hi_idx != 0)    # 6. High-priority Sprites

        # 7. Write RGB888 colors directly into row `y` of the pre-allocated framebuffer
        self.framebuffer[y, :w] = palette_rgb.reshape(64, 3)[line_idx]

    # --- 1D Plane Line Sampler ---
    def _sample_plane_line(
        self,
        base_addr: int,
        y: int,
        x_coords: NDArray[np.int16],
        h_offset: int,
        v_offsets: NDArray[np.int16],
        tiles: NDArray[np.uint8],
    ) -> tuple[NDArray[np.uint8], NDArray[np.uint16]]:
        pw = self.regs.plane_width_tiles
        ph = self.regs.plane_height_tiles
        raw_grid = self.vram.words(offset=base_addr, count=pw * ph, shape=(ph, pw))
        grid_key = raw_grid.tobytes()
        cached_plane = self._plane_cache.get((base_addr, pw, ph))
        if cached_plane is not None and cached_plane[0] == grid_key:
            entries = cached_plane[1]
        else:
            entries = VDPEntryTable(raw_grid)
            self._plane_cache[(base_addr, pw, ph)] = (grid_key, entries)

        map_x = (x_coords - h_offset) % (pw * 8)
        map_y = (y + v_offsets) % (ph * 8)
        return self._sample_line_entries(entries, map_x, map_y, tiles)

    def _sample_window_line(
        self,
        y: int,
        x_coords: NDArray[np.int16],
        tiles: NDArray[np.uint8],
    ) -> tuple[NDArray[np.uint8], NDArray[np.uint16]]:
        win_w = 64 if self.regs.h40_mode else 32
        entries = VDPPlane(self.vram, base_addr=self.regs.window_addr, width=win_w, height=32).entries
        map_y = np.full_like(x_coords, y)
        return self._sample_line_entries(entries, x_coords, map_y, tiles)

    def _sample_line_entries(
        self,
        entries: VDPEntryTable,
        map_x: NDArray[np.int16],
        map_y: NDArray[np.int16],
        tiles: NDArray[np.uint8],
    ) -> tuple[NDArray[np.uint8], NDArray[np.uint16]]:
        cell = entries[map_y >> 3, map_x >> 3]
        px_x = np.where(cell.h_flip == 1, 7 - (map_x & 0x07), map_x & 0x07)
        px_y = np.where(cell.v_flip == 1, 7 - (map_y & 0x07), map_y & 0x07)

        color_nibble = tiles[cell.tile_idx, px_y, px_x]
        cram_idx = ((cell.pal_line << 4) | color_nibble).astype(np.uint8)
        return cram_idx, cell.priority

    # --- 1D Window Split Check ---
    def _window_line_mask(self, y: int, x_coords: NDArray[np.int16]) -> NDArray[np.bool_]:
        v_edge = self.regs.window_v_pos * 8
        in_v = (y >= v_edge) if self.regs.window_down else (y < v_edge)
        if in_v:
            return np.ones_like(x_coords, dtype=bool)

        h_edge = self.regs.window_h_pos * 16
        return (x_coords >= h_edge) if self.regs.window_right else (x_coords < h_edge)

    # --- 1D Sprite Line Compositor (With Authentic Hardware Limits) ---
    def _render_sprite_line(
        self,
        y: int,
        w: int,
        tiles: NDArray[np.uint8],
    ) -> tuple[NDArray[np.uint8], NDArray[np.uint8]]:
        spr_table = SpriteAttributeTable(self.vram, base_addr=self.regs.sprite_addr)
        spr_lo = np.zeros(w, dtype=np.uint8)
        spr_hi = np.zeros(w, dtype=np.uint8)

        max_sprites = 80 if self.regs.h40_mode else 64
        max_per_line = 20 if self.regs.h40_mode else 16
        max_pixels = 320 if self.regs.h40_mode else 256

        # 1. Collect sprites on scanline `y` in linked-list order
        line_sprites: list[tuple[int, int, int, int]] = []
        pixels_drawn = 0
        idx = 0
        visited: set[int] = set()

        spr_y_list = spr_table.y.tolist()
        spr_x_list = spr_table.x.tolist()
        spr_h_list = (spr_table.height_tiles * 8).tolist()
        spr_w_list = (spr_table.width_tiles * 8).tolist()
        spr_link_list = spr_table.link.tolist()
        attrs_all = spr_table.attrs
        h_flip_list = attrs_all.h_flip.tolist()
        v_flip_list = attrs_all.v_flip.tolist()
        tile_idx_list = attrs_all.tile_idx.tolist()
        pal_line_list = attrs_all.pal_line.tolist()
        priority_list = attrs_all.priority.tolist()

        while idx < max_sprites and idx not in visited:
            visited.add(idx)
            sy = spr_y_list[idx]
            sh = spr_h_list[idx]

            if sy <= y < sy + sh:
                sw = spr_w_list[idx]
                line_sprites.append((idx, sy, sh, sw))
                pixels_drawn += sw
                if len(line_sprites) >= max_per_line or pixels_drawn >= max_pixels:
                    break

            next_idx = spr_link_list[idx]
            if next_idx == 0:
                break
            idx = next_idx

        # 2. Composite matching sprites in reverse order
        for s_idx, sy, sh, sw in reversed(line_sprites):
            sx = spr_x_list[s_idx]
            if sx + sw <= 0 or sx >= w:
                continue

            x0, x1 = max(0, sx), min(w, sx + sw)
            local_x = np.arange(x0 - sx, x1 - sx, dtype=np.int16)
            local_y = y - sy

            if h_flip_list[s_idx]:
                local_x = (sw - 1) - local_x
            if v_flip_list[s_idx]:
                local_y = (sh - 1) - local_y

            ht = sh >> 3
            tile_col = local_x >> 3
            tile_row = local_y >> 3
            tile_id = (tile_idx_list[s_idx] + tile_col * ht + tile_row) & 0x07FF

            color_nibble = tiles[tile_id, local_y & 0x07, local_x & 0x07]
            cram_idx = ((pal_line_list[s_idx] << 4) | color_nibble).astype(np.uint8)

            target = spr_hi if priority_list[s_idx] else spr_lo
            opaque = color_nibble != 0
            target[x0:x1][opaque] = cram_idx[opaque]

        return spr_lo, spr_hi


class VDPRenderer:
    """High-level, loop-free Sega Genesis frame compositor built on declarative VDP views."""
    vram: VideoMemory
    cram: VideoMemory
    vsram: VideoMemory
    regs: VDPRegisters
    patterns: PatternTable
    cram_view: CRAMView

    def __init__(self, vram: VideoMemory, cram: VideoMemory, vsram: VideoMemory, regs:VDPRegisters):
        self.vram = vram
        self.cram = cram
        self.vsram = vsram
        self.regs = regs
        self.patterns = PatternTable(vram)
        self.cram_view = CRAMView(cram)

    def render_frame(self) -> np.ndarray:
        """Returns a (height, width, 3) uint8 RGB888 framebuffer."""
        h = self.regs.screen_height
        w = self.regs.screen_width
        palette_rgb = self.cram_view.rgb888  # Shape: (4, 16, 3)

        # If display is disabled (Reg 1 bit 6 = 0), fill screen with Backdrop Color (Reg 7)
        if not self.regs.display_enable:
            bg_color = palette_rgb[self.regs.bg_pal_line, self.regs.bg_color_idx]
            return np.broadcast_to(bg_color, (h, w, 3)).copy()

        # 1. Decode all 2,048 4bpp tiles once for this frame -> Shape: (2048, 8, 8)
        tiles = self.patterns.decode_all()

        # 2. Build Scroll Tables & Screen Coordinate Grids
        hscroll = HScrollTable(self.vram, self.regs.hscroll_addr, self.regs.hscroll_mode, h)
        vscroll = VScrollTable(self.vsram, self.regs.vscroll_mode, w)
        screen_y, screen_x = np.meshgrid(np.arange(h), np.arange(w), indexing="ij")

        # 3. Render Plane B & Plane A (returns palette indices 0..63 and priority flags)
        plane_b_idx, plane_b_pri = self._render_scroll_plane(
            base_addr=self.regs.plane_b_addr,
            h_offsets=hscroll.plane_b,
            v_offsets=vscroll.plane_b,
            screen_x=screen_x,
            screen_y=screen_y,
            tiles=tiles,
        )
        plane_a_idx, plane_a_pri = self._render_scroll_plane(
            base_addr=self.regs.plane_a_addr,
            h_offsets=hscroll.plane_a,
            v_offsets=vscroll.plane_a,
            screen_x=screen_x,
            screen_y=screen_y,
            tiles=tiles,
        )

        # 4. Overlay Window Plane onto Plane A (replaces Plane A where active)
        win_mask = self._compute_window_mask(screen_x, screen_y)
        if np.any(win_mask):
            win_idx, win_pri = self._render_window_plane(screen_x, screen_y, tiles)
            plane_a_idx = np.where(win_mask, win_idx, plane_a_idx)
            plane_a_pri = np.where(win_mask, win_pri, plane_a_pri)

        # 5. Render Sprites (low-priority and high-priority layers)
        spr_lo_idx, spr_hi_idx = self._render_sprites(h, w, tiles)

        # 6. Composite Layers Back-to-Front (Backdrop -> Low -> High)
        # Start with Backdrop Color (Reg 7)
        backdrop_idx = (self.regs.bg_pal_line << 4) | self.regs.bg_color_idx
        final_idx = np.full((h, w), backdrop_idx, dtype=np.uint8)

        # Helper: color index 0 within any 16-color palette line is transparent (idx & 0x0F != 0)
        def blit(layer_idx: np.ndarray, condition_mask: np.ndarray):
            opaque = ((layer_idx & 0x0F) != 0) & condition_mask
            final_idx[opaque] = layer_idx[opaque]

        # Hardware Genesis priority order (Back -> Front):
        blit(plane_b_idx, plane_b_pri == 0)   # 1. Low-priority Plane B
        blit(plane_a_idx, plane_a_pri == 0)   # 2. Low-priority Plane A / Window
        blit(spr_lo_idx,  spr_lo_idx != 0)    # 3. Low-priority Sprites
        blit(plane_b_idx, plane_b_pri == 1)   # 4. High-priority Plane B
        blit(plane_a_idx, plane_a_pri == 1)   # 5. High-priority Plane A / Window
        blit(spr_hi_idx,  spr_hi_idx != 0)    # 6. High-priority Sprites

        # 7. Map 6-bit CRAM indices (0..63) directly to RGB888 colors -> (h, w, 3)
        flat_palette = palette_rgb.reshape(64, 3)
        return flat_palette[final_idx]

    # --- Plane Sampling Helper (Zero Loops!) ---
    def _render_scroll_plane(self, base_addr, h_offsets, v_offsets, screen_x, screen_y, tiles):
        pw = self.regs.plane_width_tiles
        ph = self.regs.plane_height_tiles

        plane = VDPPlane(self.vram, base_addr=base_addr, width=pw, height=ph).entries

        # Wrap screen pixels into plane texture coordinates
        map_x = (screen_x - h_offsets[:, None]) % (pw * 8)
        map_y = (screen_y + v_offsets[None, :]) % (ph * 8)

        return self._sample_nametable(plane, map_x, map_y, tiles)

    def _render_window_plane(self, screen_x, screen_y, tiles):
        # Window plane width is always 64 tiles in H40 mode, 32 tiles in H32 mode
        win_w = 64 if self.regs.h40_mode else 32
        plane = VDPPlane(self.vram, base_addr=self.regs.window_addr, width=win_w, height=32).entries
        return self._sample_nametable(plane, screen_x, screen_y, tiles)

    def _sample_nametable(self, entries, map_x, map_y, tiles):
        """Samples tile pixels, applies H/V flips, and combines palette line across all pixels at once."""
        tile_col = map_x >> 3   # map_x // 8
        tile_row = map_y >> 3   # map_y // 8
        px_x = map_x & 0x07     # map_x % 8
        px_y = map_y & 0x07     # map_y % 8

        # Look up entry attributes for every screen pixel simultaneously
        cell = entries[tile_row, tile_col]
        tile_ids = cell.tile_idx
        pal_lines = cell.pal_line
        priority = cell.priority

        # Apply Horizontal & Vertical flip cleanly via XOR with 7
        px_x = np.where(cell.h_flip == 1, 7 - px_x, px_x)
        px_y = np.where(cell.v_flip == 1, 7 - px_y, px_y)

        # Fetch 4-bit pixel color index (0..15) and combine with 2-bit palette line (0..3) -> 0..63
        color_nibble = tiles[tile_ids, px_y, px_x]
        cram_idx = ((pal_lines << 4) | color_nibble).astype(np.uint8)
        return cram_idx, priority

    # --- Window Split Region Mask (Regs 17 & 18) ---
    def _compute_window_mask(self, screen_x, screen_y) -> np.ndarray:
        h_edge = self.regs.window_h_pos * 16
        v_edge = self.regs.window_v_pos * 8

        in_h = (screen_x >= h_edge) if self.regs.window_right else (screen_x < h_edge)
        in_v = (screen_y >= v_edge) if self.regs.window_down  else (screen_y < v_edge)
        return in_h | in_v

    # --- Sprite Linked-List Compositor ---
    def _render_sprites(self, h: int, w: int, tiles: np.ndarray):
        spr_table = SpriteAttributeTable(self.vram, base_addr=self.regs.sprite_addr)
        spr_lo = np.zeros((h, w), dtype=np.uint8)
        spr_hi = np.zeros((h, w), dtype=np.uint8)

        # Traverse the hardware sprite link list starting at Sprite 0 (max 80 sprites)
        order = []
        idx = 0
        visited = set()
        max_sprites = 80 if self.regs.h40_mode else 64

        while idx < max_sprites and idx not in visited:
            visited.add(idx)
            order.append(idx)
            next_idx = int(spr_table.link[idx])
            if next_idx == 0:
                break
            idx = next_idx

        # Draw in reverse order so earlier sprites in the link list appear on top
        for s_idx in reversed(order):
            sx = int(spr_table.x[s_idx])
            sy = int(spr_table.y[s_idx])
            wt = int(spr_table.width_tiles[s_idx])
            ht = int(spr_table.height_tiles[s_idx])
            sw, sh = wt * 8, ht * 8

            # Cull off-screen sprites immediately
            if sx + sw <= 0 or sx >= w or sy + sh <= 0 or sy >= h:
                continue

            # Clip sprite bounding box to screen edges
            x0, x1 = max(0, sx), min(w, sx + sw)
            y0, y1 = max(0, sy), min(h, sy + sh)

            local_y, local_x = np.meshgrid(np.arange(y0 - sy, y1 - sy), np.arange(x0 - sx, x1 - sx), indexing="ij")

            attrs = spr_table.attrs[s_idx]
            if attrs.h_flip:
                local_x = (sw - 1) - local_x
            if attrs.v_flip:
                local_y = (sh - 1) - local_y

            # Genesis sprites are stored in column-major tile order!
            tile_col = local_x >> 3
            tile_row = local_y >> 3
            tile_id = (attrs.tile_idx + tile_col * ht + tile_row) & 0x07FF

            px_x = local_x & 0x07
            px_y = local_y & 0x07
            color_nibble = tiles[tile_id, px_y, px_x]
            cram_idx = ((attrs.pal_line << 4) | color_nibble).astype(np.uint8)

            target_buf = spr_hi if attrs.priority else spr_lo
            opaque = color_nibble != 0
            target_buf[y0:y1, x0:x1][opaque] = cram_idx[opaque]

        return spr_lo, spr_hi