# SPDX-License-Identifier: MIT
"""Local, atomic favorite and recently-played library metadata."""
from __future__ import annotations

import json
import os
from pathlib import Path
from .save_io import atomic_write_bytes

RECENT_LIMIT = 50

def rom_key(path: str | Path) -> str:
    """Normalize an absolute original-content path without touching the disk.

    Keep distinct content paths distinct (including explicitly selected
    symlink/junction locations); Windows case variants and dot segments
    normalize to the same key. Never deduplicate by title.
    """
    return os.path.normcase(os.path.abspath(os.fspath(Path(path).expanduser())))

class GamePreferences:
    def __init__(self, path: Path | None = None):
        self.path = path if path is not None else Path.home()/".local/share/vyperdrive/library-preferences.json"
        self.favorites: set[str] = set()
        self.recent: list[str] = []
        self._load()
    def _read(self):
        try:
            if self.path.stat().st_size > 8 * 1024 * 1024:
                raise ValueError("Library preferences too large")
            obj=json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(obj,dict) or obj.get("version")!=1:
                raise ValueError("Unknown library preferences format")
            fav=obj.get("favorites",[])
            recent=obj.get("recent",[])
            if not isinstance(fav,list) or not isinstance(recent,list):
                raise ValueError("Malformed library preferences")
            if not all(isinstance(item,str) and item for item in fav+recent):
                raise ValueError("Malformed ROM identity")
            return set(fav),list(dict.fromkeys(recent))[:RECENT_LIMIT]
        except FileNotFoundError:
            return set(),[]
    def _load(self):
        # Never replace malformed metadata without explicit user intervention.
        try:
            self.favorites,self.recent=self._read()
        except (OSError,ValueError) as exc:
            print("[LIBRARY] Could not read saved preferences:",exc)
    def _commit(self,favorites,recent):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        body={"version":1,"favorites":sorted(favorites),"recent":recent[:RECENT_LIMIT]}
        atomic_write_bytes(self.path,json.dumps(body,ensure_ascii=False,indent=2).encode("utf-8"))
        self.favorites=set(favorites);self.recent=list(body["recent"])
    def is_favorite(self,path):
        return bool(self.favorites and rom_key(path) in self.favorites)
    def toggle(self,path):
        key=rom_key(path)
        favorites,recent=self._read()
        enabled=key not in favorites
        if enabled:favorites.add(key)
        else:favorites.remove(key)
        self._commit(favorites,recent)
        return enabled
    def mark_played(self,path):
        key=rom_key(path)
        favorites,recent=self._read()
        recent=[key]+[item for item in recent if item!=key]
        self._commit(favorites,recent)
    def filter_entries(self,entries,view):
        if view=="Favorites":
            return [game for game in entries if rom_key(game.path) in self.favorites]
        if view=="Recently Played":
            by_key={rom_key(game.path):game for game in entries}
            return [by_key[key] for key in self.recent if key in by_key]
        return entries
