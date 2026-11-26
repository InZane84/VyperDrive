# Sega Mega Drive VDP Hardware Quick Reference (Charles MacDonald / Genesis Plus GX)

## 1. Control Port & Address/Code Latch (`CD5..CD0`, `A15..A0`)
- First 16-bit write (`w0`): sets `A13..A0 = w0 & 0x3FFF` and `CD1..CD0 = (w0 >> 14) & 0x03`. Sets `latch = True`.
  - **Register Write Exception:** If `(w0 & 0xC000) == 0x8000` AND `latch == False`:
    - Writes `reg = (w0 >> 8) & 0x1F`, `val = w0 & 0xFF`.
    - Still updates `A13..A0 = w0 & 0x3FFF` and `CD1..CD0 = 0b10` (`(w0 >> 14) & 0x03`), and leaves `latch = False`.
- Second 16-bit write (`w1`): sets `A15..A14 = w1 & 0x03` and `CD5..CD2 = (w1 >> 4) & 0x0F` (bits 7..4 of `w1`). Clears `latch = False`.
- Any read from Control Port or read/write to Data Port clears `latch = False`.
- **Code Register (`CD3..CD0`) Targets:**
  - `0000` (`0x0`): VRAM Read | `0001` (`0x1`): VRAM Write
  - `0011` (`0x3`): CRAM Write | `1000` (`0x8`): CRAM Read
  - `0101` (`0x5`): VSRAM Write | `0100` (`0x4`): VSRAM Read
  - `CD5` (`0x20`): DMA Trigger flag (executes immediately on 2nd control word when Reg 1 bit 4 = `1` and DMA mode is 68K-to-VDP or VRAM Copy; for VRAM Fill, waits for next Data Port write).

## 2. Data Port Writes & Auto-Increment (`Reg 15 / 0x8F`)
- **VRAM Write (`CD=0x1`):** Writes 16-bit word to `addr & 0xFFFE`. If `addr` is odd (`addr & 1 == 1`), upper and lower bytes are **swapped** before writing (`VRAM[addr ^ 1] = val & 0xFF`, `VRAM[addr] = (val >> 8) & 0xFF`).
- **CRAM Write (`CD=0x3`):** 64 entries x 16-bit (`addr & 0x7E`), format `0000 BBB0 GGG0 RRR0`.
- **VSRAM Write (`CD=0x5`):** 40 entries x 16-bit (`addr & 0x7E`). Valid range is `0x00..0x4E` (80 bytes); writes to `0x50..0x7E` are **ignored** on real hardware.
- After every Data Port read/write, `addr = (addr + Reg15) & 0xFFFF`.

## 3. DMA Modes (`Reg 23 / 0x97` bits 7–6) & Length (`Reg 19, 20`)
- DMA Length (`words` or `bytes`): `length = Reg19 | (Reg20 << 8)`. **If `length == 0`, it transfers `0x10000` (65,536) units!**
- **Mode `0x` (`Reg23 & 0x80 == 0`) — 68K Memory to VDP DMA:**
  - Source byte address: `(Reg21 | (Reg22 << 8) | ((Reg23 & 0x7F) << 16)) << 1` (all 7 low bits of Reg 23 are address bits `23..17`, required for Work RAM `$E00000–$FFFFFF`).
  - **128 KB Boundary Wrap:** Only the low 17 bits (`0x1FFFF`) increment per word; upper bits `(src & 0xFE0000)` stay fixed.
  - Transfers `length` 16-bit words into current `CD` target (VRAM, CRAM, or VSRAM), incrementing `addr += Reg15` after each word.
- **Mode `10` (`(Reg23 >> 6) == 2`) — VRAM Fill:**
  - Triggered by the **Data Port write** (`val`) following the DMA control command (NOT on the 2nd control word!).
  - The trigger Data Port write first performs a normal 16-bit VRAM write of `val` (storing both bytes, with odd-address byte swap if `addr & 1`), and increments `addr = (addr + Reg15) & 0xFFFF`.
  - Then loops `length` times writing **high byte** `(val >> 8) & 0xFF` to `VRAM[addr ^ 1]` and incrementing `addr = (addr + Reg15) & 0xFFFF`.
- **Mode `11` (`(Reg23 >> 6) == 3`) — VRAM Copy:**
  - Source VRAM address: `src = Reg21 | (Reg22 << 8)`.
  - Copies `length` bytes from `VRAM[src ^ 1]` to `VRAM[addr ^ 1]`, incrementing `src = (src + 1) & 0xFFFF` and `addr = (addr + Reg15) & 0xFFFF`.

## 4. Status Register (`read_control`)
- Bit 9 (`0x0200`): FIFO Empty | Bit 8 (`0x0100`): FIFO Full
- Bit 7 (`0x0080`): V-Int Pending (**cleared on M68K interrupt acknowledge**, NOT cleared by status register read!).
- Bit 6 (`0x0040`): Sprite Overflow (**cleared on status register read**).
- Bit 5 (`0x0020`): Sprite Collision (**cleared on status register read**).
- Bit 4 (`0x0010`): Odd Frame (interlace mode)
- Bit 3 (`0x0008`): V-Blank Active (set during V-Blank scanlines, NOT cleared on status read).
- Bit 2 (`0x0004`): H-Blank Active.
- Bit 1 (`0x0002`): DMA Busy (`0` when instant DMA completes).
- Bit 0 (`0x0001`): PAL Mode (`0` = NTSC, `1` = PAL).
