# Project: vyperdrive

## Overview
- **Purpose:** A SEGA Mega Drive / Genesis emulator written in Python.
- **Python Version:** Python >= 3.14 (managed strictly via `uv`).
- **Core Stack:**
  - `unicorn` (>= 2.1.4): Motorola 68000 (M68K) CPU core emulation (`UC_ARCH_M68K`).
  - `numpy` (>= 2.5.5): Fast array/buffer manipulation for VRAM, CRAM, VSRAM, and framebuffer rendering.
  - `pysdl2` & `pysdl2-dll`: Window creation, rendering, audio output, and input handling.

## Project Structure
- `src/vyperdrive/` - Main package source code (entry point: `vyperdrive:main`).
  - `bus.py` - M68K 24-bit memory map, MMIO routing, and `read8`/`read16`/`read32` & `write8`/`write16`/`write32` handlers.
  - `vdp.py` - Video Display Processor (registers, DMA, VRAM/CRAM/VSRAM, 4bpp tile decoding, scanline/frame rendering).
- `tests/` - Unit tests and hardware/instruction validation suites.
- `pyproject.toml` - Project dependencies and `uv_build` configuration.

## Build, Run & Test Commands
Always execute Python commands inside the `uv`-managed environment:
- **Install / sync dependencies:** `uv sync`
- **Add a dependency:** `uv add <package>`
- **Run the emulator:** uv run python -m vyperdrive.main "<path/to/rom>"` (e.g., `uv run python -m vyperdrive.main ~/emu/"Columns 3 (U).md"`)
- **Run tests:** `uv run pytest` (if pytest is installed) or `uv run python -m unittest`

## Mega Drive Hardware & Emulation Conventions
- **Endianness:** The Motorola 68000 and VDP are strictly **Big-Endian** (`>`), whereas the host Linux x86_64 architecture is Little-Endian. Always enforce explicit big-endian byte ordering (`int.from_bytes(..., "big")`, `struct.pack(">...")`, or NumPy `>u2`/`>u4` dtypes) on bus reads/writes and VRAM transfers.
- **Unicorn Engine Specifics:**
  - Keep Unicorn memory hooks (`UC_HOOK_MEM_READ` / `UC_HOOK_MEM_WRITE`) lightweight and avoid heavy Python object allocations inside tight instruction/memory callbacks.
  - Handle 32-bit bus accesses (`read32`/`write32`) cleanly as paired 16-bit upper/lower word operations on the 16-bit Mega Drive data bus where hardware quirks apply (such as VDP data/control ports).
- **VDP & Graphics:**
  - Mega Drive tiles are 8x8 pixels in **4bpp planar/packed nibble format** (32 bytes per tile, 4 bytes per row).
  - Vectorize tile decoding and framebuffer compositing with `numpy` rather than pure Python nested pixel loops whenever possible.

## Coding & Workflow Rules
- **Python 3.14 Style:** Use modern type hints (`list[int]`, `dict[str, Any]`, `X | None`) and clean, readable modular design.
- **No Unapproved Dependencies:** Do not modify `pyproject.toml` or `uv.lock` without asking first.
- **ROM & Binary Hygiene:** Never commit commercial ROM binaries or large memory dumps. Keep test fixtures synthetic or minimal.
- **Verification:** When modifying `bus.py`, `vdp.py`, or CPU hooks, verify bitmasks, address mirroring (e.g., 24-bit M68K address masking `& 0xFFFFFF`), and endianness edge cases.
