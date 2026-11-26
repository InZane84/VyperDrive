import numpy as np


class VDP:

    def __init__(self):
        # Core VDP memories (exact sizes of Sega Mega Drive VDP)
        self.vram = np.zeros(0x10000, dtype=np.uint8)  # 64 KB Video RAM
        self.cram = np.zeros(0x80, dtype=np.uint8)  # 128 B Color RAM (64 colors)
        self.vsram = np.zeros(0x50, dtype=np.uint8)  # 80 B Vertical Scroll RAM
        self.regs = np.zeros(24, dtype=np.uint8)  # 24 VDP Control Registers

        self.v_counter: int = 0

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

    def read_hv(self) -> int:
        # Upper byte = V-counter (scanline 0-255), Lower byte = H-counter
        return ((self.v_counter & 0xFF) << 8) | 0x00


    def read_control(self) -> int:
        self.control_latch = False
        status = self.status
        # Clear V-Blank flag on read (bit 7)
        self.status &= ~0x0080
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
            # Check if this is a VDP Register Write (bits 15-14 == 10)
            if (value & 0xC000) == 0x8000:
                reg_idx = (value >> 8) & 0x1F
                reg_val = value & 0xFF
                if reg_idx < 24:
                    self.regs[reg_idx] = reg_val
                self.control_latch = False
                return

            # First word of 32-bit VRAM/CRAM/VSRAM address setup
            self.address_reg = (self.address_reg & 0xC000) | (value & 0x3FFF)
            self.control_code = (self.control_code & 0x3C) | (
                (value >> 14) & 0x03
            )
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

    def write_data(self, value: int):
        self.control_latch = False
        value &= 0xFFFF
        addr = self.address_reg
        auto_inc = int(self.regs[15])

        target = self.control_code & 0x0F
        if target == 0x01:  # VRAM Write (Big-Endian)
            self.vram[addr & 0xFFFF] = (value >> 8) & 0xFF
            self.vram[(addr + 1) & 0xFFFF] = value & 0xFF
        elif target == 0x03:  # CRAM Write
            cram_addr = addr & 0x7E
            self.cram[cram_addr] = (value >> 8) & 0xFF
            self.cram[cram_addr + 1] = value & 0xFF
        elif target == 0x05:  # VSRAM Write
            vsram_addr = addr & 0x4E
            if vsram_addr < 0x50:
                self.vsram[vsram_addr] = (value >> 8) & 0xFF
                self.vsram[vsram_addr + 1] = value & 0xFF

        self.address_reg = (self.address_reg + auto_inc) & 0xFFFF

        # Handle pending VRAM Fill DMA triggered by this data port write
        if self.dma_fill_pending:
            self.dma_fill_pending = False
            self._execute_dma_fill(value)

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
                    self.vram[addr & 0xFFFF] = (word >> 8) & 0xFF
                    self.vram[(addr + 1) & 0xFFFF] = word & 0xFF
                elif target == 0x03:  # CRAM
                    cram_addr = addr & 0x7E
                    self.cram[cram_addr] = (word >> 8) & 0xFF
                    self.cram[cram_addr + 1] = word & 0xFF
                elif target == 0x05:  # VSRAM
                    vsram_addr = addr & 0x4E
                    if vsram_addr < 0x50:
                        self.vsram[vsram_addr] = (word >> 8) & 0xFF
                        self.vsram[vsram_addr + 1] = word & 0xFF

                self.address_reg = (self.address_reg + auto_inc) & 0xFFFF

        # Mode 3 (0b11): VRAM-to-VRAM Copy
        elif dma_mode == 0x03:
            src_addr = int(self.regs[21]) | (int(self.regs[22]) << 8)
            for _ in range(length):
                byte_val = self.vram[src_addr & 0xFFFF]
                self.vram[self.address_reg & 0xFFFF] = byte_val
                src_addr = (src_addr + 1) & 0xFFFF
                self.address_reg = (self.address_reg + auto_inc) & 0xFFFF

    def _execute_dma_fill(self, fill_word: int):
        length = int(self.regs[19]) | (int(self.regs[20]) << 8)
        if length == 0:
            length = 0x10000

        auto_inc = int(self.regs[15])
        fill_high = (fill_word >> 8) & 0xFF

        for _ in range(length):
            # VRAM Fill writes the upper byte to the XOR-1 adjacent address
            self.vram[(self.address_reg ^ 1) & 0xFFFF] = fill_high
            self.address_reg = (self.address_reg + auto_inc) & 0xFFFF

    def render_frame(self) -> np.ndarray:
        """
        Called once per frame (60 Hz).
        If neural_renderer is attached, dispatches VDP state tensors to GPU.
        """
        if self.neural_renderer is not None:
            return self.neural_renderer(
                self.vram, self.cram, self.vsram, self.regs
            )

        # Fallback blank/debug frame (320x224 RGB) using CRAM background color
        bg_idx = (self.regs[7] & 0x3F) * 2
        raw_color = (int(self.cram[bg_idx]) << 8) | int(self.cram[bg_idx + 1])
        # Genesis BGR 3-3-3 format -> 8-bit RGB
        r = ((raw_color >> 1) & 0x07) * 36
        g = ((raw_color >> 5) & 0x07) * 36
        b = ((raw_color >> 9) & 0x07) * 36

        frame = np.zeros((224, 320, 3), dtype=np.uint8)
        frame[:, :] = (r, g, b)
        return frame
