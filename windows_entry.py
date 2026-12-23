# SPDX-License-Identifier: MIT
"""Portable Windows launcher for the experimental PC port (source distribution)."""
from pathlib import Path
import os
import sys
import traceback

ROOT = Path(__file__).resolve().parent
PROFILE = Path(os.environ.get("VYPERDRIVE_DATA_HOME", str(ROOT / "pc-profile"))).expanduser().resolve()
PROFILE.mkdir(parents=True, exist_ok=True)
os.environ["USERPROFILE"] = os.environ["HOME"] = str(PROFILE)
os.environ.setdefault("VYPERDRIVE_SYSTEM_DIR", str(PROFILE / ".local/share/vyperdrive/system"))
os.environ.setdefault("VYPERDRIVE_ARTWORK_DIR", str(PROFILE / ".local/share/vyperdrive/thumbnails"))
os.environ.setdefault("VYPERDRIVE_CORE_DIR", str(ROOT / "cores"))
os.environ.setdefault("VYPERDRIVE_ROM_ROOT", str(ROOT / "roms"))
os.environ["VYPERDRIVE_WINDOWS_ENTRY"] = str(Path(__file__).resolve())
CORE_DIR = Path(os.environ["VYPERDRIVE_CORE_DIR"]).expanduser().resolve()
ROM_ROOT = Path(os.environ["VYPERDRIVE_ROM_ROOT"]).expanduser().resolve()
CORE_DIR.mkdir(parents=True, exist_ok=True)
ROM_ROOT.mkdir(parents=True, exist_ok=True)
os.environ["VYPERDRIVE_CORE_DIR"] = str(CORE_DIR)
os.environ["VYPERDRIVE_ROM_ROOT"] = str(ROM_ROOT)

# Keep these handles alive for the session. Extra dependency directories are
# optional and explicit; never assume a RetroArch installation or drive letter.
_dll_dirs = []
if os.name == "nt":
    _dll_dirs.append(os.add_dll_directory(str(CORE_DIR)))
    for entry in os.environ.get("VYPERDRIVE_DLL_PATHS", "").split(os.pathsep):
        if entry:
            directory = Path(entry).expanduser().resolve()
            if directory.is_dir():
                _dll_dirs.append(os.add_dll_directory(str(directory)))

def run():
    from vyperdrive import frontend
    import sdl2
    if "--windowed" in sys.argv:
        sys.argv.remove("--windowed")
    else:
        original = sdl2.SDL_CreateWindow

        def create_borderless(title, x, y, w, h, flags):
            if isinstance(title, bytes) and title.startswith(b"VyperDrive - version"):
                flags |= sdl2.SDL_WINDOW_FULLSCREEN_DESKTOP
            return original(title, x, y, w, h, flags)

        sdl2.SDL_CreateWindow = create_borderless
    os.chdir(ROM_ROOT)
    default = CORE_DIR / "fceumm_libretro.dll"
    if len(sys.argv) < 2 and default.is_file():
        sys.argv = ["vyperdrive", "--core", str(default)]
    frontend.main()

if __name__ == "__main__":
    with (PROFILE / "launcher.log").open("a", encoding="utf-8", buffering=1) as log:
        sys.stdout = sys.stderr = log
        try:
            run()
        except BaseException:
            traceback.print_exc()
            raise
