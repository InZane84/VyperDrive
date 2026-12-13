# VyperDrive

![VyperDrive Idle Splash](images/idle_splash.png)

**VyperDrive** is a lightweight, hardware-accelerated Libretro frontend written in Python, powered by SDL2, OpenGL, Vulkan, and Dear ImGui.

## Features

* **Multi-System Libretro Support:** Run 2D and 3D Libretro cores across Sega, Nintendo, Sony, and Arcade platforms (`.md`, `.bin`, `.gen`, `.sms`, `.nes`, `.sfc`, `.z64`, `.nds`, `.3ds`, `.cue`, `.chd`, `.iso`, `.zip`, and more).
* **OpenGL & Vulkan Hardware Rendering:** Supports native `RETRO_HW_CONTEXT_OPENGL` and `RETRO_HW_CONTEXT_VULKAN` cores alongside software-rendered cores.
* **Libretro Shaders & Post-Processing:** Load single-pass `.glsl` and multi-pass `.glslp` shader presets, toggle CRT scanlines, and adjust live gamma and brightness across both 3D hardware and 2D software cores.
* **Modern Dear ImGui Overlay:** Press `Esc` at any time to browse ROMs, swap cores, configure per-core input mappings, manage 10 save-state slots, and tweak live core options.
* **Built-In Core Downloader:** Fetch and extract Libretro cores directly from the `Core -> Core Downloader...` menu.
* **Quality-of-Life Tools:**
  * Per-core battery-backed `.srm` SRAM persistence
  * `lz4`-compressed save states and real-time rewind buffer (`Backspace`)
  * Local box art, title screen, and snap previewing in the ROM browser
  * Automatic USB/Bluetooth gamepad detection via SDL2 GameController mappings

## Requirements

* **Python:** 3.11 or higher
* **Package Manager:** [uv](https://astral.sh) (recommended) or `pip`
* **OS:** Linux (with OpenGL 3.3+ / Vulkan drivers and SDL2)

## Installation & Usage

### Using `uv` (Recommended)

1. **Clone the repository:**
   ```bash
   git clone https://github.com
   cd vyperdrive
   ```

2. **Install dependencies and launch:**
   ```bash
   uv sync
   uv run vyperdrive
   ```

3. **Optional — Launch directly with a ROM and Core:**
   ```bash
   uv run vyperdrive /path/to/game.md /path/to/genesis_plus_gx_libretro.so
   ```

### Using `pip`

```bash
git clone https://github.com
cd vyperdrive
python -m venv .venv
source .venv/bin/activate
pip install .
vyperdrive
```

## Default Controls

All keyboard and controller bindings can be customized per core under **Controls** in the `Esc` menu.

| Action / Function | Default Keyboard | Default Controller |
| :--- | :--- | :--- |
| **Toggle Overlay Menu** | `Esc` | — |
| **D-Pad** | `Arrow Keys` | `D-Pad` / `Left Stick` (2D cores) |
| **RetroPad B / A / Y / X** | `X` / `C` / `Z` / `S` | `Cross` / `Circle` / `Square` / `Triangle` |
| **RetroPad L / R** | `A` / `D` | `L1` / `R1` |
| **RetroPad L2 / R2** | `Q` / `E` | `L2` / `R2` Triggers |
| **RetroPad L3 / R3** | `1` / `2` | `L3` / `R3` |
| **Select / Start** | `Right Shift` / `Enter` | `Share` / `Options` |
| **Save / Load State** | `F5` / `F8` | — |
| **Rewind / Fast-Forward** | `Backspace` (hold) / `Tab` (hold) | — |

## Local Box Art & Thumbnails

VyperDrive does not bundle or automatically download copyrighted artwork. To display box art, title screens, and snaps in the ROM browser, place `.png` files in either location:

* **Standard Thumbnail Directory:**
  ```text
  ~/.local/share/vyperdrive/thumbnails/<System Name>/<Category>/<Game Title>.png
  ```
  *(Categories: `Named_Boxarts`, `Named_Titles`, `Named_Snaps`)*
* **Per-Folder Override:**
  ```text
  <ROM Directory>/boxart/<ROM Filename>.png
  ```

## Legal Disclaimer

* **No ROMs or BIOS Included:** VyperDrive does not include any copyrighted game ROMs, BIOS dumps, or proprietary system firmware. You must use your own legally obtained game backups.
* **Trademarks:** All console, system, and core names are trademarks of their respective owners. This project is an independent open-source effort and is not affiliated with or endorsed by any hardware manufacturer or the Libretro team.

## License

This project is licensed under the **GNU General Public License v2.0 (GPL-2.0)** — see the [LICENSE](LICENSE) file for details.
