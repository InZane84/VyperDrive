# SPDX-License-Identifier: MIT
"""Read-only catalog of console folders; never alters game files."""
from dataclasses import dataclass
from pathlib import Path
import os

# Group aliases that describe the same system. Only recognized game extensions
# are included, not save files, artwork, configs, or executable programs.
SYSTEMS = (
 ("NES", "Nintendo - Nintendo Entertainment System", ("nes","nesh"), "nes fds unf unif zip", "fceumm"),
 ("Super Nintendo", "Nintendo - Super Nintendo Entertainment System", ("snes","sfc"), "sfc smc fig bs zip", "snes9x"),
 ("Nintendo 64", "Nintendo - Nintendo 64", ("n64",), "n64 z64 v64 zip", "mupen64plus_next"),
 ("Game Boy", "Nintendo - Game Boy", ("gb",), "gb dmg zip", "gambatte"),
 ("Game Boy Color", "Nintendo - Game Boy Color", ("gbc",), "gbc gb zip", "gambatte"),
 ("Game Boy Advance", "Nintendo - Game Boy Advance", ("gba",), "gba zip", "mgba"),
 ("Nintendo Switch", "Nintendo - Switch", ("switch",), "nsp xci nro", "suyu"),
 ("Genesis / Mega Drive", "Sega - Mega Drive - Genesis", ("genesis","megadrive"), "md gen smd bin zip", "genesis_plus_gx"),
 ("Game Gear", "Sega - Game Gear", ("gamegear",), "gg zip", "genesis_plus_gx"),
 ("Atari 2600", "Atari - 2600", ("atari2600",), "a26 bin zip", "stella"),
 ("Atari 5200", "Atari - 5200", ("atari5200",), "a52 bin rom zip", "a5200"),
 ("Atari 7800", "Atari - 7800", ("atari7800",), "a78 bin zip", "prosystem"),
 ("Atari Lynx", "Atari - Lynx", ("atarilynx",), "lnx lyx zip", "handy"),
 ("PC Engine", "NEC - PC Engine - TurboGrafx 16", ("pcengine",), "pce sgx chd cue zip", "mednafen_pce_fast"),
 ("Neo Geo Pocket", "SNK - Neo Geo Pocket Color", ("ngpc",), "ngp ngc zip", "mednafen_ngp"),
 ("PlayStation", "Sony - PlayStation", ("psx",), "chd cue pbp iso img m3u", "pcsx_rearmed"),
 ("PlayStation 2", "Sony - PlayStation 2", ("ps2",), "iso chd cso bin", "pcsx2"),
 ("PSP", "Sony - PlayStation Portable", ("psp",), "iso cso chd pbp", "ppsspp"),
 ("Xbox", "Microsoft - Xbox", ("xbox",), "iso xiso", "xemu"),
 ("Arcade", "FBNeo - Arcade Games", ("arcade","cps1","cps2","cps3","fbneo","mame"), "zip 7z chd", "fbneo"),
 ("PC", "DOS", ("pc",), "iso zip", "dosbox_pure"),
 ("Virtual Boy", "Nintendo - Virtual Boy", ("virtualboy",), "vb vboy zip", "mednafen_vb"),
 ("WonderSwan", "Bandai - WonderSwan Color", ("wonderswan",), "ws wsc zip", "mednafen_wswan"),
)
def game_title(path:Path,system:str)->str:
    """Strip the compound Xbox disc extension without changing the filename."""
    if system=="Xbox" and path.name.casefold().endswith(".xiso.iso"):
        return path.name[:-len(".xiso.iso")]
    return path.stem

@dataclass(frozen=True)
class Game:
 path: Path
 system: str
 art_system: str
 core: str
 @property
 def label(self):
     return game_title(self.path,self.system)
class ConsoleLibrary:
 def __init__(self,root):
     self.root=Path(root)
     self.games={}
     self.refresh()
 def refresh(self):
     result={}
     for system,art,folders,extensions,core in SYSTEMS:
         allowed={"."+x for x in extensions.split()}
         items=[]
         for folder in folders:
             base=self.root/folder
             if not base.is_dir():continue
             try:
                 paths=[p for p in base.iterdir() if p.is_file() and p.suffix.lower() in allowed and not p.name.startswith(".")]
             except OSError:continue
             # Prefer a directly playable copy over an identically named archive.
             raw={game_title(p,system).casefold() for p in paths if p.suffix.lower() not in (".zip",".7z")}
             for p in paths:
                 if p.suffix.lower() in (".zip",".7z") and game_title(p,system).casefold() in raw:continue
                 items.append(Game(p,system,art,core))
         if items:result[system]=sorted(items,key=lambda x:(x.label.casefold(),str(x.path).casefold()))
     self.games=result
     self.all=sorted((g for items in result.values() for g in items),key=lambda g:(g.label.casefold(),g.system,str(g.path)))
 @property
 def filters(self):return ["All Games",*self.games]
 def entries(self,system,query=""):
     items=self.all if system=="All Games" else self.games.get(system,[])
     q=query.casefold().strip()
     return [g for g in items if q in g.label.casefold()]
 def core_path(self,game,core_dir):
     if not game.core:return None
     ext=".dll" if os.name=="nt" else ".so"
     p=Path(core_dir)/(game.core+"_libretro"+ext)
     return p if p.is_file() else None
