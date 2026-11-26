# Project: vyperdrive

## Overview
- **Purpose:** A SEGA Mega Drive / Genesis emulator written in Python.
- **Python Version:** Python >= 3.14 (managed strictly via `uv`).
- **Core Stack:**
  - `unicorn` (>= 2.1.4): Motorola 68000 (M68K) CPU core emulation (`UC_ARCH_M68K`).
  - `numpy` (>= 2.5.5): Fast array/buffer manipulation for VRAM, CRAM, VSRAM, and framebuffer rendering.
  - `pysdl2` & `pysdl2-dll`: Window creation, rendering, audio output, and input handling.

## Project Structure
- `src/vyperdrive/` - Main emulator package source code:
  - `__init__.py` - Package initialization and entry point exports.
  - `main.py` - CLI argument parsing (ROM file loading), main emulation loop, and subsystem orchestration.
  - `m68k.py` - Unicorn Engine M68K CPU initialization, register state, interrupt hooks (`UC_HOOK_INTR`), and memory fault hooks.
  - `bus.py` - M68K 24-bit memory map, SRAM mapping, Z80/YM2612 address space stubs, MMIO routing, and `read8`/`read16`/`read32` & `write8`/`write16`/`write32` handlers.
  - `vdp.py` - Video Display Processor (registers, DMA, VRAM/CRAM/VSRAM, 4bpp tile decoding, scanline/frame rendering).
  - `display.py` - PySDL2 window management, framebuffer presentation, and host input handling.
- `pyproject.toml` - Project dependencies and `uv_build` configuration.

## Build, Run & Test Commands
Always execute Python commands inside the `uv`-managed environment:
- **Install / sync dependencies:** `uv sync`
- **Add a dependency:** `uv add <package>`
- **Run the emulator:** `uv run python -m vyperdrive.main "<path/to/rom>"` (e.g., `uv run python -m vyperdrive.main ~/emu/"Columns 3 (U).md"`)

## Mega Drive Hardware & Emulation Conventions
- **Endianness:** The Motorola 68000 and VDP are strictly **Big-Endian** (`>`), whereas the host Linux x86_64 architecture is Little-Endian. Always enforce explicit big-endian byte ordering (`int.from_bytes(..., "big")`, `struct.pack(">...")`, or NumPy `>u2`/`>u4` dtypes) on bus reads/writes and VRAM transfers.
- **Unicorn Engine Specifics:**
  - Keep Unicorn memory hooks (`UC_HOOK_MEM_READ` / `UC_HOOK_MEM_WRITE`) lightweight and avoid heavy Python object allocations inside tight instruction/memory callbacks.
  - Handle 32-bit bus accesses (`read32`/`write32`) cleanly as paired 16-bit upper/lower word operations on the 16-bit Mega Drive data bus where hardware quirks apply (such as VDP data/control ports).
- **VDP & Graphics:**
  - Mega Drive tiles are 8x8 pixels in **4bpp planar/packed nibble format** (32 bytes per tile, 4 bytes per row).
  - Vectorize tile decoding and framebuffer compositing with `numpy` rather than pure Python nested pixel loops whenever possible.

## Authoritative Hardware References
- **VDP Specification:** Before proposing or editing VDP registers, control/data port behavior, DMA transfers, nametables, scroll tables, or sprite attributes, read `docs/vdp_quickref.md` and cross-check every bitmask and quirk against it.
- NEVER edit, modify, or delete any files inside docs/! They are read-only
hardware references!

## Coding & Workflow Rules
- **Python 3.14 Style:** Use modern type hints (`list[int]`, `dict[str, Any]`, `X | None`) and clean, readable modular design.
- **No Unapproved Dependencies:** Do not modify `pyproject.toml` or `uv.lock` without asking first.
- **ROM & Binary Hygiene:** Never commit commercial ROM binaries or large memory dumps.
- **Verification:** When modifying `bus.py`, `vdp.py`, or `m68k.py`, verify bitmasks, address mirroring (e.g., 24-bit M68K address masking `& 0xFFFFFF`), and endianness edge cases.
- **DO NOT run pytest unless explicitlyy asked.
- **Never invent code:** Only reference code that exists in files you have
read this turn. If you haven't read a file, use the read tool first. If the
file isn't in context, say so instead of guess what it contains!
