# PC Port — changed-file map

Diff base: `06c6bdb0616d04e5cf3ece5896df4a5f6e1ce897`. Ranges refer to the added/modified lines in this review branch before any upstream rebase. GitHub’s Files changed view is the authoritative complete patch.

### `.gitignore`
- Before L51,0 → after L52,24 (eos_secrets.py)

### `README.md`
- Before L31 → after L31 (Currently targetting Linux systems. Some shaders are bugged. Not all cores have)

### `docs/PC_PORT.md`
- Before L0,0 → after L1,109

### `launcher.c`
- Before L0,0 → after L1,22

### `src/vyperdrive/archive_rom.py`
- Before L0,0 → after L1,337

### `src/vyperdrive/artwork.py`
- Before L5,0 → after L6 (import re)
- Before L6,0 → after L8 (from pathlib import Path)
- Before L94 → after L96 (class ArtworkManager:)
- Before L98,0 → after L101,9 (class ArtworkManager:)
- Before L119,0 → after L131,2 (class ArtworkManager:)
- Before L121,19 → after L134,22 (class ArtworkManager:)

### `src/vyperdrive/artwork_download.py`
- Before L0,0 → after L1,146

### `src/vyperdrive/automatic_core_manager.py`
- Before L0,0 → after L1,133

### `src/vyperdrive/console_library.py`
- Before L0,0 → after L1,83

### `src/vyperdrive/controller_keyboard.py`
- Before L0,0 → after L1,72

### `src/vyperdrive/controller_menu.py`
- Before L0,0 → after L1,599

### `src/vyperdrive/controller_wheel.py`
- Before L0,0 → after L1,468

### `src/vyperdrive/core_downloader.py`
- Before L4,0 → after L5 (import json)
- Before L5,0 → after L7,2 (import re)
- Before L6,0 → after L10 (import subprocess)
- Before L9 → after L13 (import zipfile)
- Before L13 → after L17 (from imgui_bundle import hello_imgui, imgui)
- Before L14,0 → after L19,3 (CONFIG_PATH = Path.home() / ".config" / "vyperdrive" / "core_downloader.json")
- Before L23,0 → after L31,3 (def _fetch_bytes(url: str, timeout: int = 30) -> bytes:)
- Before L31,0 → after L42 (def _fetch_bytes(url: str, timeout: int = 30) -> bytes:)
- Before L38,0 → after L50,63 (def _fetch_bytes(url: str, timeout: int = 30) -> bytes:)
- Before L94 → after L168 (class CoreDownloaderPanel:)
- Before L111,0 → after L186,3 (class CoreDownloaderPanel:)
- Before L130,9 → after L207 (class CoreDownloaderPanel:)
- Before L156 → after L225 (class CoreDownloaderPanel:)
- Before L207 → after L276 (class CoreDownloaderPanel:)

### `src/vyperdrive/core_loader.py`
- Before L4,0 → after L5 (import ctypes)
- Before L7,0 → after L9 (from .vyper_native_core import VyperNativeCore)
- Before L11,4 → after L13,23 (def load_emulation_core(core_path: str | Path, **kwargs) -> LibretroCore | Vyper)

### `src/vyperdrive/frontend.py`
- Before L10,0 → after L11 (import os)
- Before L51,0 → after L53,3 (from .core_loader import load_emulation_core)
- Before L1852,0 → after L1857 (def run_core()
- Before L1862,2 → after L1867,14 (def run_core()
- Before L1924 → after L1941,2 (def run_core()
- Before L1948 → after L1966,3 (def run_core()
- Before L1956,0 → after L1977 (def run_core()
- Before L1968,0 → after L1990,4 (def run_core()
- Before L1999,0 → after L2025,12 (def run_core()
- Before L2001,12 → after L2038 (def run_core()
- Before L2015,8 → after L2041,45 (def run_core()
- Before L2081,0 → after L2145 (def run_core()
- Before L2098,0 → after L2163,5 (def run_core()
- Before L2108 → after L2177,2 (def run_core()
- Before L2118 → after L2188,7 (def run_core()
- Before L2120 → after L2196 (def run_core()
- Before L2122,0 → after L2199 (def run_core()
- Before L2135,2 → after L2212,17 (def run_core()
- Before L2138,3 → after L2230,5 (def run_core()
- Before L2166,0 → after L2261,13 (def run_core()
- Before L2168,2 → after L2275,18 (def run_core()
- Before L2255,0 → after L2379,6 (def run_core()
- Before L2267,0 → after L2397,33 (def run_core()
- Before L2302,28 → after L2464 (def run_core()
- Before L2335,8 → after L2470,4 (def run_core()
- Before L2345,7 → after L2476,4 (def run_core()
- Before L2353,0 → after L2482 (def run_core()
- Before L2356 → after L2485 (def run_core()
- Before L2357,0 → after L2487,9 (def run_core()
- Before L2412 → after L2550 (def run_core()
- Before L2416 → after L2554 (def run_core()
- Before L2438 → after L2576 (def run_core()
- Before L2447,0 → after L2586,2 (def run_core()
- Before L2456 → after L2596,5 (def run_core()
- Before L2458 → after L2602,2 (def run_core()
- Before L2492 → after L2637,2 (def run_core()
- Before L2538,0 → after L2685,3 (def run_core()
- Before L2539,0 → after L2689,2 (def run_core()
- Before L2548 → after L2699,4 (def run_core()
- Before L2661,2 → after L2815,2 (def run_core()
- Before L2671,0 → after L2826,2 (def run_core()
- Before L2688,0 → after L2845 (def run_core()
- Before L2705,0 → after L2863,17 (def run_core()
- Before L2711,0 → after L2886 (def run_core()
- Before L2712,0 → after L2888,4 (def run_core()
- Before L2716 → after L2895,37 (def run_core()
- Before L2736 → after L2951,13 (def run_core()
- Before L2746 → after L2973,4 (def run_core()
- Before L2752,0 → after L2983 (def run_core()
- Before L2767,0 → after L2999 (def run_core()
- Before L2782,0 → after L3015,38 (def run_core()
- Before L2784,0 → after L3055,6 (def run_core()
- Before L2859,0 → after L3136 (def run_core()
- Before L3026 → after L3303 (def run_core()
- Before L3390,4 → after L3667,6 (def run_core()
- Before L3395,17 → after L3674,7 (def run_core()
- Before L3413,2 → after L3682,20 (def run_core()
- Before L3432 → after L3719,5 (def run_core()
- Before L3434 → after L3725,5 (def run_core()
- Before L3462 → after L3757 (def run_core()
- Before L3468,0 → after L3764 (def run_core()
- Before L3477,0 → after L3774,2 (def run_core()

### `src/vyperdrive/game_carousel.py`
- Before L0,0 → after L1,148

### `src/vyperdrive/game_preferences.py`
- Before L0,0 → after L1,75

### `src/vyperdrive/images/LICENSE`
- Before L0,0 → after L1,21

### `src/vyperdrive/images/snakebit.png`
Binary or metadata-only change; original author asset, where applicable.

### `src/vyperdrive/libretro_core.py`
- Before L7,0 → after L8 (from pathlib import Path)
- Before L497,0 → after L499 (class LibretroCore:)
- Before L532,0 → after L535,9 (class LibretroCore:)
- Before L544,0 → after L556,19 (class LibretroCore:)
- Before L545,0 → after L576,4 (class LibretroCore:)
- Before L570,0 → after L605 (class LibretroCore:)
- Before L573 → after L608 (class LibretroCore:)
- Before L615,0 → after L651 (class LibretroCore:)
- Before L618 → after L654 (class LibretroCore:)
- Before L681,0 → after L718,2 (class LibretroCore:)
- Before L686 → after L724,4 (class LibretroCore:)
- Before L758 → after L799 (class LibretroCore:)
- Before L833,0 → after L875 (class LibretroCore:)
- Before L835,2 → after L877,2 (class LibretroCore:)
- Before L854 → after L896 (class LibretroCore:)
- Before L866,0 → after L909,3 (class LibretroCore:)
- Before L887,0 → after L933 (class LibretroCore:)
- Before L892,0 → after L939,2 (class LibretroCore:)
- Before L906,0 → after L955,2 (class LibretroCore:)
- Before L1127 → after L1177 (class LibretroCore:)
- Before L1150,0 → after L1201,2 (class LibretroCore:)
- Before L1156 → after L1208 (class LibretroCore:)
- Before L1158,0 → after L1211 (class LibretroCore:)
- Before L1160,8 → after L1213,7 (class LibretroCore:)

### `src/vyperdrive/native_library.py`
- Before L0,0 → after L1,22

### `src/vyperdrive/overlay.py`
- Before L21,0 → after L22 (import sdl2)
- Before L672 → after L673,4 (class UIFontManager:)
- Before L680,0 → after L685 (class UIFontManager:)
- Before L686,0 → after L692,13 (class UIFontManager:)
- Before L864,0 → after L883,7 (class SDL2ImGuiRenderer:)
- Before L1010 → after L1035,2 (class SDL2ImGuiRenderer:)
- Before L1210,0 → after L1237 (class VyperOverlay:)
- Before L1212,0 → after L1240,2 (class VyperOverlay:)
- Before L1782 → after L1811 (class VyperOverlay:)
- Before L1907 → after L1936 (class VyperOverlay:)
- Before L1994 → after L2023 (class VyperOverlay:)
- Before L1997,0 → after L2027,34 (class VyperOverlay:)
- Before L2045 → after L2108,3 (class VyperOverlay:)
- Before L2060,24 → after L2125,25 (class VyperOverlay:)
- Before L2141 → after L2207 (class VyperOverlay:)
- Before L2178 → after L2244 (class VyperOverlay:)
- Before L2373 → after L2439 (class VyperOverlay:)
- Before L3093 → after L3159 (class VyperOverlay:)
- Before L3095,8 → after L3161,2 (class VyperOverlay:)
- Before L5342,0 → after L5403 (class VyperOverlay:)

### `src/vyperdrive/save_identity.py`
- Before L0,0 → after L1,179

### `src/vyperdrive/save_io.py`
- Before L0,0 → after L1,51

### `src/vyperdrive/vyper_native_core.py`
- Before L8,0 → after L9 (from dataclasses import dataclass)
- Before L471 → after L472,2 (class VyperNativeCore:)

### `tests/pc_port/test_atomic_helper.py`
- Before L0,0 → after L1,58

### `tests/pc_port/test_catalog_and_archive.py`
- Before L0,0 → after L1,59

### `tests/pc_port/test_save_identity.py`
- Before L0,0 → after L1,202

### `windows_entry.py`
- Before L0,0 → after L1,62
