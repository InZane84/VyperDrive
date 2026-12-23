# VyperDrive


<p align="center">
  <img src="images/vypr_pyboy_debug.png", width = "75%">
</p>

<p align="center">
  <img src="images/vypr_theme1.png", width = "25%">
  <img src="images/vypr_theme2.png", width = "25%">
  <img src="images/vypr_theme3.png", width = "25%">
</p>

<p align="center">
  <img src="images/core_options_menu.png" width="25%" alt="Core Options Menu">
  <img src="images/rom_selection_menu.png" width="25%" alt="ROM Selection Menu">
  <img src="images/shaders_menu.png" width="25%" alt="Shaders Menu">
</p>

<p align="center">
  <img src="images/vypr_theme_red.png", width = "75%">
</p>

This project is powered by Libretro and the amazing people who work
on emulators and their associated Libretro cores!!!!


**VyperDrive** is a multi-ABI Libretro and native-core frontend written in Python, powered by SDL2, OpenGL, Vulkan, and Dear ImGui.

Currently targetting Linux systems. Some shaders are bugged. Not all cores have been thoroughly tested.
Windows(win86_64) support is in the works. This experimental contribution is documented in [PC Port (Windows x64)](docs/PC_PORT.md); it does not replace the original Linux setup.

Cores which have had the most testing and run well are:

Azahar - Flycast - PCEE2 - MelonDS - Mupen64Plus_Next -
Genesis_Plus_GX - SNES9x - SwanStaion - PCSX_ReArmed

Developed and tested on a KDE Plasma (Wayland), archlinux system.
I haven't tested it on X11. It should work?

## Features

* **Multi-System Libretro Support:** Run 2D and 3D Libretro cores.

* **VyperHost - Core ABI(WIP):** Supports a second first-party C ABI designed for async, multi-threaded emulators so shared libraries can compile directly against upstream repositories.
 
  >Please do not direct any issues you encounter while building or running VyperHost cores to the maintainers or communities of their upstream projects (such as PCSX2, RPCS3, or PyBoy). Unless a bug can be reproduced in the official standalone emulator, please report all VyperDrive core issues here in this repository's issue tracker.

* **OpenGL & Vulkan Hardware Rendering:** Supports native `RETRO_HW_CONTEXT_OPENGL` and `RETRO_HW_CONTEXT_VULKAN` cores alongside software-rendered cores.

* **Libretro Shaders & Post-Processing:** Load single-pass `.glsl` and multi-pass `.glslp` shader presets, toggle CRT scanlines, and adjust live gamma and brightness across both 3D hardware and 2D software cores.

* **Modern Dear ImGui Overlay:** Press `Esc` at any time to browse ROMs, swap cores, configure per-core input mappings, manage 10 save-state slots, and tweak live core options.

### Xbox System Link Multiplayer (xemu_libretro)

Play original Xbox System Link games locally, over LAN, or via external UDP hubs using the `xemu` libretro core:

* **Enable UDP Tunneling:** Open **Core → Network Backend** (`xemu_network_backend`) and set it to `udp` (**UDP Tunnel**).
* **Configure Endpoints:** Open **Network** in the top menu bar to set your **Local Bind** (`bind_addr`) and **Remote Peer** (`remote_addr`) addresses, or select a built-in preset for local P1/P2, XLink Kai, or `xemu` public hubs. VyperDrive automatically writes these to `system/xemu/net.cfg` on boot.
* **Single-PC Two-Player Testing:** Click **Network → Launch 2nd Instance (Isolated P2 Link)** to automatically clone your Xbox BIOS/HDD into an isolated `system_p2` directory with a randomized `xbox_eeprom.bin` MAC address and pre-configured local UDP ports (`9998 ↔ 9999`).


## Notes

* Found a bug or have an idea? Feel free to open an [Issue](https://github.com/InZane84/VyperDrive/issues)
* Netplay (WIP): Delayed by a few months. Wild animals recently destroyed the internet line to my house, and a 4G LTE tether has too much latency to properly test it.

## Requirements

* **Python:** 3.11 or higher
* **Package Manager:** [uv](https://astral.sh) (recommended) or `pip`
* **OS:** Linux (with OpenGL 3.3+ / Vulkan drivers and SDL2)

## Installation & Usage

### Using `uv` (Recommended)

1. **Clone the repository:**
   ```bash
   git clone https://github.com/InZane84/VyperDrive.git
   cd vyperdrive
   ```

2. **Install dependencies and launch:**
   ```bash
   uv sync
   uv run vyperdrive
   ```

3. **Optional — Launch directly with a ROM and Core:**
   ```bash
   uv run vyperdrive /path/to/game /path/to/system_core_libretro.so
   ```

### Using `pip`

```bash
git clone https://github.com/InZane84/VyperDrive.git
cd vyperdrive
python -m venv .venv
source .venv/bin/activate
pip install .
vyperdrive
```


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

This project is licensed under the **MIT License** — see the [LICENSE](LICENSE) file for details.

## Credits
All those who have/are contributing/maintaining:

* LibRetro/RetroArch
* PCSX2
* PyBoy
* RPCS3
* Python
* NumPy
* PySDL2
* ImGui
* lz4
* uv
* ipython
* nuitka
* pysocks
---
* Google's Gemini assisted with the development of VyperDrive
<br>

150+ hours of work went into getting VyperDrive to it's current state. If you enjoy it and want to help fund continued development and upcoming server (for network/netplay features) costs, consider blessing me with some needed caffeine...

<a href='https://ko-fi.com/F4S32CFJJN' target='_blank'><img height='36' style='border:0px;height:36px;' src='https://storage.ko-fi.com/cdn/kofi6.png?v=6' border='0' alt='Buy Me a Coffee at ko-fi.com' /></a>
