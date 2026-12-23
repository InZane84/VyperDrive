"""Game Boy / Game Boy Color hardware register reference (Pan Docs)."""

# (name, access, model, summary, bits)
GB_HW_REGS: dict[int, tuple[str, str, str, str, tuple[str, ...]]] = {
    0xFF00: ("JOYP", "Mixed", "All", "Joypad input (active-low: 0 = selected/pressed).", (
        "5: Select buttons (R/W, 0=on)", "4: Select d-pad (R/W, 0=on)",
        "3: Start / Down (R, 0=pressed)", "2: Select / Up (R, 0=pressed)",
        "1: B / Left (R, 0=pressed)", "0: A / Right (R, 0=pressed)",
    )),
    0xFF01: ("SB", "R/W", "All", "Serial transfer data byte.", ()),
    0xFF02: ("SC", "R/W", "All/CGB", "Serial transfer control.", (
        "7: Transfer enable / start", "1: Clock speed (CGB, 1=fast)", "0: Clock select (1=internal)",
    )),
    0xFF04: ("DIV", "R/W", "All", "Divider register (upper 8 bits of 16-bit counter; write resets to 0).", ()),
    0xFF05: ("TIMA", "R/W", "All", "Timer counter (reloads from TMA and requests IRQ on overflow).", ()),
    0xFF06: ("TMA", "R/W", "All", "Timer modulo (reload value loaded into TIMA on overflow).", ()),
    0xFF07: ("TAC", "R/W", "All", "Timer control.", (
        "2: Timer enable", "1-0: Clock (00=4096 01=262144 10=65536 11=16384 Hz)",
    )),
    0xFF0F: ("IF", "R/W", "All", "Interrupt flag (pending interrupt requests).", (
        "4: Joypad", "3: Serial", "2: Timer", "1: LCD STAT", "0: VBlank",
    )),
    0xFF10: ("NR10", "R/W", "All", "CH1 pulse sweep.", (
        "6-4: Sweep pace", "3: Direction (0=add 1=sub)", "2-0: Individual step",
    )),
    0xFF11: ("NR11", "Mixed", "All", "CH1 length timer & wave duty cycle.", (
        "7-6: Wave duty (R/W)", "5-0: Initial length timer (W)",
    )),
    0xFF12: ("NR12", "R/W", "All", "CH1 volume & envelope.", (
        "7-4: Initial volume", "3: Envelope dir (0=down 1=up)", "2-0: Sweep pace",
    )),
    0xFF13: ("NR13", "W", "All", "CH1 period low byte (write-only).", ()),
    0xFF14: ("NR14", "Mixed", "All", "CH1 period high & control.", (
        "7: Trigger (W)", "6: Sound length enable (R/W)", "2-0: Period[10:8] (W)",
    )),
    0xFF16: ("NR21", "Mixed", "All", "CH2 length timer & wave duty cycle.", (
        "7-6: Wave duty (R/W)", "5-0: Initial length timer (W)",
    )),
    0xFF17: ("NR22", "R/W", "All", "CH2 volume & envelope.", (
        "7-4: Initial volume", "3: Envelope dir (0=down 1=up)", "2-0: Sweep pace",
    )),
    0xFF18: ("NR23", "W", "All", "CH2 period low byte (write-only).", ()),
    0xFF19: ("NR24", "Mixed", "All", "CH2 period high & control.", (
        "7: Trigger (W)", "6: Sound length enable (R/W)", "2-0: Period[10:8] (W)",
    )),
    0xFF1A: ("NR30", "R/W", "All", "CH3 wave DAC enable.", ("7: DAC on/off",)),
    0xFF1B: ("NR31", "W", "All", "CH3 initial length timer (write-only).", ()),
    0xFF1C: ("NR32", "R/W", "All", "CH3 output level.", ("6-5: Level (00=mute 01=100% 10=50% 11=25%)",)),
    0xFF1D: ("NR33", "W", "All", "CH3 period low byte (write-only).", ()),
    0xFF1E: ("NR34", "Mixed", "All", "CH3 period high & control.", (
        "7: Trigger (W)", "6: Sound length enable (R/W)", "2-0: Period[10:8] (W)",
    )),
    0xFF20: ("NR41", "W", "All", "CH4 initial length timer (write-only).", ("5-0: Initial length timer",)),
    0xFF21: ("NR42", "R/W", "All", "CH4 volume & envelope.", (
        "7-4: Initial volume", "3: Envelope dir (0=down 1=up)", "2-0: Sweep pace",
    )),
    0xFF22: ("NR43", "R/W", "All", "CH4 frequency & randomness (LFSR).", (
        "7-4: Clock shift", "3: LFSR width (0=15-bit 1=7-bit)", "2-0: Clock divider",
    )),
    0xFF23: ("NR44", "Mixed", "All", "CH4 control.", (
        "7: Trigger (W)", "6: Sound length enable (R/W)",
    )),
    0xFF24: ("NR50", "R/W", "All", "Master volume & VIN panning.", (
        "7: VIN left", "6-4: Left volume", "3: VIN right", "2-0: Right volume",
    )),
    0xFF25: ("NR51", "R/W", "All", "Sound panning (per-channel L/R routing).", (
        "7-4: CH4..CH1 left", "3-0: CH4..CH1 right",
    )),
    0xFF26: ("NR52", "Mixed", "All", "Audio master control.", (
        "7: Audio on (R/W)", "3: CH4 on (R)", "2: CH3 on (R)", "1: CH2 on (R)", "0: CH1 on (R)",
    )),
    0xFF40: ("LCDC", "R/W", "All", "LCD control.", (
        "7: LCD & PPU enable", "6: Window tile map (1=$9C00 0=$9800)",
        "5: Window enable", "4: BG/WIN tiles (1=$8000 0=$8800)",
        "3: BG tile map (1=$9C00 0=$9800)", "2: OBJ size (1=8x16 0=8x8)",
        "1: OBJ enable", "0: BG/WIN enable (CGB: priority)",
    )),
    0xFF41: ("STAT", "Mixed", "All", "LCD status & STAT interrupt sources.", (
        "6: LYC int select", "5: Mode 2 int select", "4: Mode 1 int select",
        "3: Mode 0 int select", "2: LYC==LY (R)", "1-0: PPU mode (R, 0=HB 1=VB 2=OAM 3=Xfer)",
    )),
    0xFF42: ("SCY", "R/W", "All", "Background viewport Y scroll (0-255).", ()),
    0xFF43: ("SCX", "R/W", "All", "Background viewport X scroll (0-255).", ()),
    0xFF44: ("LY", "R", "All", "LCD Y coordinate (current scanline 0-153; 144-153 = VBlank).", ()),
    0xFF45: ("LYC", "R/W", "All", "LY compare (sets STAT bit 2 & optional STAT IRQ when LY==LYC).", ()),
    0xFF46: ("DMA", "R/W", "All", "OAM DMA transfer source high byte ($XX00-$XX9F -> $FE00-$FE9F).", ()),
    0xFF47: ("BGP", "R/W", "DMG", "BG palette data (2 bits per color).", (
        "7-6: Color 3", "5-4: Color 2", "3-2: Color 1", "1-0: Color 0",
    )),
    0xFF48: ("OBP0", "R/W", "DMG", "OBJ palette 0 data (color 0 is transparent).", (
        "7-6: Color 3", "5-4: Color 2", "3-2: Color 1",
    )),
    0xFF49: ("OBP1", "R/W", "DMG", "OBJ palette 1 data (color 0 is transparent).", (
        "7-6: Color 3", "5-4: Color 2", "3-2: Color 1",
    )),
    0xFF4A: ("WY", "R/W", "All", "Window Y position (top edge screen Y).", ()),
    0xFF4B: ("WX", "R/W", "All", "Window X position + 7 (left edge screen X = WX - 7).", ()),
    0xFF4D: ("KEY1", "Mixed", "CGB", "Prepare speed switch (triggers on STOP).", (
        "7: Current speed (R, 0=1x 1=2x)", "0: Speed switch armed (R/W)",
    )),
    0xFF4F: ("VBK", "R/W", "CGB", "VRAM bank select.", ("0: VRAM bank (0 or 1)",)),
    0xFF50: ("BANK", "W", "All", "Boot ROM disable (writing non-zero unmaps boot ROM).", ()),
    0xFF51: ("HDMA1", "W", "CGB", "VRAM DMA source address high byte.", ()),
    0xFF52: ("HDMA2", "W", "CGB", "VRAM DMA source address low byte (bits 3-0 ignored).", ()),
    0xFF53: ("HDMA3", "W", "CGB", "VRAM DMA destination high byte (maps to $8000-$9FF0).", ()),
    0xFF54: ("HDMA4", "W", "CGB", "VRAM DMA destination low byte (bits 3-0 ignored).", ()),
    0xFF55: ("HDMA5", "R/W", "CGB", "VRAM DMA length / mode / start.", (
        "7: Mode (W: 0=GDMA 1=HDMA; R: 1=inactive)", "6-0: Length in 16B blocks - 1",
    )),
    0xFF56: ("RP", "Mixed", "CGB", "Infrared communications port.", (
        "7-6: Data read enable (11=on)", "1: IR read (R, 0=light)", "0: IR LED write",
    )),
    0xFF68: ("BCPS", "R/W", "CGB", "BG color palette specification / index.", (
        "7: Auto-increment on write", "5-0: Palette RAM byte address (0-63)",
    )),
    0xFF69: ("BCPD", "R/W", "CGB", "BG color palette RAM data (RGB555 little-endian).", ()),
    0xFF6A: ("OCPS", "R/W", "CGB", "OBJ color palette specification / index.", (
        "7: Auto-increment on write", "5-0: Palette RAM byte address (0-63)",
    )),
    0xFF6B: ("OCPD", "R/W", "CGB", "OBJ color palette RAM data (RGB555 little-endian).", ()),
    0xFF6C: ("OPRI", "R/W", "CGB", "Object priority mode.", ("0: 0=OAM order 1=X coord",)),
    0xFF70: ("SVBK", "R/W", "CGB", "WRAM bank select ($D000-$DFFF).", (
        "2-0: Bank 1-7 (0 selects bank 1)",
    )),
    0xFF76: ("PCM12", "R", "CGB", "Audio digital outputs 1 & 2.", ("7-4: CH2", "3-0: CH1")),
    0xFF77: ("PCM34", "R", "CGB", "Audio digital outputs 3 & 4.", ("7-4: CH4", "3-0: CH3")),
    0xFFFF: ("IE", "R/W", "All", "Interrupt enable mask.", (
        "4: Joypad", "3: Serial", "2: Timer", "1: LCD STAT", "0: VBlank",
    )),
}

for _i in range(16):
    GB_HW_REGS[0xFF30 + _i] = (
        f"WAVE{_i:X}", "R/W", "All", f"CH3 wave pattern RAM byte {_i} (two 4-bit samples).", ()
    )


def gb_hw_label(addr: int) -> str:
    info = GB_HW_REGS.get(addr & 0xFFFF)
    return info[0] if info is not None else ""


def get_gb_hw_reg(addr: int) -> tuple[str, str, str, str, tuple[str, ...]] | None:
    return GB_HW_REGS.get(addr & 0xFFFF)


def decode_gb_hw_live(addr: int, val: int) -> list[str]:
    a = addr & 0xFFFF
    v = val & 0xFF
    if a == 0xFF00:
        btn_sel = (v & 0x20) == 0
        pad_sel = (v & 0x10) == 0
        parts = []
        if btn_sel:
            parts.append("Buttons: " + (" ".join(n for b, n in ((8, "Start"), (4, "Sel"), (2, "B"), (1, "A")) if not (v & b)) or "none"))
        if pad_sel:
            parts.append("D-Pad: " + (" ".join(n for b, n in ((8, "Down"), (4, "Up"), (2, "Left"), (1, "Right")) if not (v & b)) or "none"))
        if not parts:
            parts.append("Neither matrix selected")
        return parts
    if a in (0xFF0F, 0xFFFF):
        active = [n for b, n in ((1, "VBlank"), (2, "STAT"), (4, "Timer"), (8, "Serial"), (16, "Joypad")) if v & b]
        return ["Active: " + (", ".join(active) if active else "none")]
    if a == 0xFF41:
        modes = ("0:HBlank", "1:VBlank", "2:OAM", "3:Transfer")
        return [f"Mode={modes[v & 3]}  LYC==LY={int(bool(v & 4))}"]
    if a == 0xFF4D:
        return [f"Speed={"2x" if v & 0x80 else "1x"}  Armed={v & 1}"]
    return []
