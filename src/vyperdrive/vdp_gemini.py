# vdp_gemini.py
import numpy as np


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
        # self._h_counter = (self._h_counter + 37) & 0xFF
        return ((self.v_counter & 0xFF) << 8) | self._h_counter & 0xFF

    def read_control(self) -> int:
        self.control_latch = False
        status = self.status
        # Clear sprite overflow/collision flags on read (0x0060) and toggle H-Blank bit (0x0004) for raster polling loops (leave V-Int Pending bit 7 untouched)
        self.status &= ~0x0060
        self.status ^= 0x0004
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
            self.dma_fill_pending = False

            # First word of 32-bit VRAM/CRAM/VSRAM address setup
            self.address_reg = (self.address_reg & 0xC000) | (value & 0x3FFF)
            self.control_code = (self.control_code & 0x3C) | ((value >> 14) & 0x03)

            # VDP Register Write (bits 15-13 == 100b)
            if (value & 0xE000) == 0x8000:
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

        # Mode 3 (0b11): VRAM-to-VRAM Copy (XOR-1 byte-swapped addressing)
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
                source_index = (src_addr & 0xFFFF) ^ 1
                dest_index = (self.address_reg & 0xFFFF) ^ 1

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

                self.vram[dest_index] = byte_val

                dest_after = int(self.vram[dest_index])
                print(f"             DST_AFTER=0x{dest_after:02X}")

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
            self.vram[(self.address_reg & 0xFFFF) ^ 1] = fill_high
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
            addrs = (hscroll_base + ((lines >> 3) * 4) + sub_offset) & 0xFFFE
            h_scroll = ((self.vram[addrs].astype(np.int32) << 8) | self.vram[addrs + 1].astype(np.int32)) & 0x03FF
        else:  # Per-scanline H-scroll (0x03)
            addrs = (hscroll_base + (lines * 4) + sub_offset) & 0xFFFE
            h_scroll = ((self.vram[addrs].astype(np.int32) << 8) | self.vram[addrs + 1].astype(np.int32)) & 0x03FF
        #Vertical Scroll: Full-screen (Reg 11 bit 2 == 0) vs Per-2-Cell / 16px columns (Reg 11 bit 2 == 1)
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
        seen_non_zero_x = False

        for _ in range(max_sprites):
            addr = (sat_base + idx * 8) & 0xFFF8
            y_pos = (((int(self.vram[addr]) << 8) | int(self.vram[addr + 1])) & y_mask) - 128
            size_byte = int(self.vram[addr + 2])
            link = int(self.vram[addr + 3]) & 0x7F
            attr = (int(self.vram[addr + 4]) << 8) | int(self.vram[addr + 5])
            raw_x = ((int(self.vram[addr + 6]) << 8) | int(self.vram[addr + 7])) & 0x01FF
            x_pos = raw_x - 128

            w_tiles = ((size_byte >> 2) & 0x03) + 1
            h_tiles = (size_byte & 0x03) + 1
            base_tile = attr & 0x07FF
            h_flip = (attr >> 11) & 1
            v_flip = (attr >> 12) & 1
            pal_line = (attr >> 13) & 0x03
            prio = ((attr >> 15) & 1) == 1

            spr_w = w_tiles * 8
            spr_h = h_tiles * 8

    # Sprite Masking: raw X == 0 (after a sprite with X != 0) masks lower-priority
            # sprites on the scanlines covered by this sprite's Y range.
            if raw_x == 0:
                if seen_non_zero_x:
                    y0 = max(0, y_pos)
                    y1 = min(screen_h, y_pos + spr_h)
                    if y0 < y1:
                        occupied[y0:y1, :] = True
            else:
                seen_non_zero_x = True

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