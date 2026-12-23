# SPDX-License-Identifier: MIT

from __future__ import annotations

import re
import os
from pathlib import Path
from .artwork_download import ThumbnailDownloader

CORE_TO_LIBRETRO_SYSTEM: dict[str, str] = {
    "genesis_plus_gx": "Sega - Mega Drive - Genesis",
    "blastem": "Sega - Mega Drive - Genesis",
    "picodrive": "Sega - Mega Drive - Genesis",
    "mupen64plus": "Nintendo - Nintendo 64",
    "parallel_n64": "Nintendo - Nintendo 64",
    "parallel ps2": "Sony - PlayStation 2",
    "pcsx2": "Sony - PlayStation 2",
    "lrps2": "Sony - PlayStation 2",
    "pcee2": "Sony - PlayStation 2",
    "swanstation": "Sony - PlayStation",
    "duckstation": "Sony - PlayStation",
    "pcsx": "Sony - PlayStation",
    "mednafen_psx": "Sony - PlayStation",
    "ppsspp": "Sony - PlayStation Portable",
    "snes9x": "Nintendo - Super Nintendo Entertainment System",
    "bsnes": "Nintendo - Super Nintendo Entertainment System",
    "nestopia": "Nintendo - Nintendo Entertainment System",
    "fceumm": "Nintendo - Nintendo Entertainment System",
    "mgba": "Nintendo - Game Boy Advance",
    "gambatte": "Nintendo - Game Boy",
    "melonds": "Nintendo - Nintendo DS",
    "desmume": "Nintendo - Nintendo DS",
    "azahar": "Nintendo - Nintendo 3DS",
    "citra": "Nintendo - Nintendo 3DS",
    "dolphin": "Nintendo - GameCube",
    "flycast": "Sega - Dreamcast",
    "mednafen_saturn": "Sega - Saturn",
    "yabause": "Sega - Saturn",
    "kronos": "Sega - Saturn",
    "fbneo": "FBNeo - Arcade Games",
}

ART_CATEGORIES = ("Named_Boxarts", "Named_Titles", "Named_Snaps")


def resolve_system_name(core_name: str, rom_path: Path | None = None) -> str | None:
    low = core_name.lower()
    for key, sys_name in CORE_TO_LIBRETRO_SYSTEM.items():
        if key in low:
            return sys_name
    if rom_path is not None:
        ext = rom_path.suffix.lower()
        if ext in (".nds", ".dsi"):
            return "Nintendo - Nintendo DS"
        if ext in (".z64", ".n64", ".v64"):
            return "Nintendo - Nintendo 64"
        if ext in (".md", ".gen", ".smd"):
            return "Sega - Mega Drive - Genesis"
        if ext in (".sms", ".sg"):
            return "Sega - Master System - Mark III"
        if ext in (".sfc", ".smc"):
            return "Nintendo - Super Nintendo Entertainment System"
        if ext in (".nes", ".fds"):
            return "Nintendo - Nintendo Entertainment System"
        if ext == ".gba":
            return "Nintendo - Game Boy Advance"
        if ext in (".gb", ".gbc"):
            return "Nintendo - Game Boy"
        if ext in (".cdi", ".gdi"):
            return "Sega - Dreamcast"
        if ext in (".cue", ".chd", ".pbp"):
            return "Sony - PlayStation"
        if ext in (".iso", ".cso", ".zso"):
            return "Sony - PlayStation 2"
    return None


def sanitize_libretro_name(stem: str) -> str:
    """Replaces characters forbidden in thumbnail filenames with underscores."""
    stem = re.sub(r"\s*\(Track\s*\d+\)", "", stem, flags=re.IGNORECASE).strip()
    for ch in "&*/:`<>?\\|":
        stem = stem.replace(ch, "_")
    return stem


def normalize_title_key(stem: str) -> str:
    """Strips parenthetical/bracketed tags like (USA), (Rev 1), [!], and punctuation for fuzzy matching."""
    base = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", stem)
    return re.sub(r"[^a-z0-9]+", "", base.lower())


class ArtworkManager:
    """Loads locally stored box art, title screens, and snaps from disk."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self.cache_dir = cache_dir or (Path(os.environ["VYPERDRIVE_ARTWORK_DIR"]) if os.environ.get("VYPERDRIVE_ARTWORK_DIR") else None) or (
            Path.home() / ".local" / "share" / "vyperdrive" / "thumbnails"
        )
        # (sys_name, category) -> {normalized_base_title: Path}
        self._local_index: dict[tuple[str, str], dict[str, Path]] = {}
        self._resolved_local={}
        self.auto_download=False  # Explicit opt-in; no background requests by default.
        private=Path.home()/".local/share/vyperdrive/downloaded-thumbnails"
        self.downloader=ThumbnailDownloader(private,self.cache_dir.parent/"playlists")
    def clear_local_index(self):
        self._local_index.clear()
        self._resolved_local.clear()
    def close(self):
        self.downloader.close()

    def _get_category_index(self, sys_name: str, category: str) -> dict[str, Path]:
        key = (sys_name, category)
        if key in self._local_index:
            return self._local_index[key]

        index: dict[str, Path] = {}
        cat_dir = self.cache_dir / sys_name / category
        if cat_dir.is_dir():
            for png in sorted(cat_dir.glob("*.png")):
                norm = normalize_title_key(png.stem)
                if norm not in index or "(USA" in png.stem or "(World" in png.stem:
                    index[norm] = png
        self._local_index[key] = index
        return index

    def get_artwork_path(
        self,
        core_name: str,
        rom_path: Path,
        category: str = "Named_Boxarts",
        *,
        system_name: str | None = None,
    ) -> Path | None:
        sys_name=system_name or resolve_system_name(core_name,rom_path)
        key=(sys_name,category,str(rom_path))
        lookup_stem=rom_path.stem
        if sys_name=="Microsoft - Xbox" and rom_path.name.casefold().endswith(".xiso.iso"):
            lookup_stem=rom_path.name[:-len(".xiso.iso")]
        clean_stem=sanitize_libretro_name(lookup_stem)
        if key not in self._resolved_local:
            found=None
            for sub in (category,"boxart","media","Named_Boxarts"):
                local_override=rom_path.parent/sub/f"{rom_path.stem}.png"
                if local_override.is_file():found=local_override;break
            if found is None and sys_name:
                local_path=self.cache_dir/sys_name/category/f"{clean_stem}.png"
                if local_path.is_file():found=local_path
                else:
                    norm_target=normalize_title_key(clean_stem)
                    if norm_target:found=self._get_category_index(sys_name,category).get(norm_target)
            self._resolved_local[key]=found
        cached=self._resolved_local[key]
        if cached is not None:return cached
        if not sys_name:return None
        return self.downloader.lookup(sys_name,category,lookup_stem,rom_path,enabled=self.auto_download)
