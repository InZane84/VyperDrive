# SPDX-License-Identifier: MIT
"""User-confirmed Windows core management for the controller game library.

Only mapped software cores may be installed automatically. The generic core
browser is independent. The active core directory is fixed by the launcher,
not by the desktop folder browser. No ROM paths/titles are sent to Buildbot.
"""
from __future__ import annotations
from pathlib import Path
from dataclasses import dataclass
import hashlib
import os
import tempfile
import threading
from .core_downloader import BUILDBOT_URL, CORE_NAME, _fetch_bytes, _install_core_zip
from .console_library import SYSTEMS

SOFTWARE_CORES=frozenset({
    "fceumm", "snes9x", "gambatte", "mgba", "genesis_plus_gx",
    "stella", "a5200", "prosystem", "handy", "mednafen_pce_fast",
    "mednafen_ngp", "pcsx_rearmed", "fbneo", "dosbox_pure",
    "mednafen_vb", "mednafen_wswan",
})
# Windows hardware render support is upgraded independently. Merely downloading
# the DLL is not equivalent to supporting the required renderer or ABI.
HARDWARE_PENDING=frozenset({"mupen64plus_next","pcsx2","ppsspp","xemu","suyu"})
DISPLAY_NAMES={
    "fceumm":"FCEUmm","snes9x":"Snes9x","gambatte":"Gambatte",
    "mgba":"mGBA","genesis_plus_gx":"Genesis Plus GX",
    "stella":"Stella","a5200":"Atari 5200","prosystem":"ProSystem",
    "handy":"Handy","mednafen_pce_fast":"Beetle PCE Fast",
    "mednafen_ngp":"Beetle Neo Geo Pocket","pcsx_rearmed":"PCSX ReARMed",
    "fbneo":"FinalBurn Neo","dosbox_pure":"DOSBox Pure",
    "mednafen_vb":"Beetle Virtual Boy","mednafen_wswan":"Beetle WonderSwan",
    "mupen64plus_next":"Mupen64Plus Next","pcsx2":"LRPS2 / PCSX2",
    "ppsspp":"PPSSPP","xemu":"xemu","suyu":"Suyu (experimental)",
}

@dataclass(frozen=True)
class CoreStatus:
    state: str
    label: str
    detail: str

def install_directory() -> Path:
    return Path(os.environ.get("VYPERDRIVE_CORE_DIR") or
                (Path.home()/".local/share/vyperdrive/cores")).expanduser().resolve()

class AutomaticCoreManager:
    def __init__(self,core_dir:Path|None=None, *,fetch=None):
        # The private launcher pins VYPERDRIVE_CORE_DIR; the user can still use
        # manual browser paths separately without redirecting automated writes.
        self.core_dir=(Path(core_dir).expanduser().resolve() if core_dir is not None
                       else install_directory())
        self._fetch=fetch or _fetch_bytes
        self._lock=threading.Lock()
        self._jobs={}
        self._busy=None

    @staticmethod
    def name(core):
        return DISPLAY_NAMES.get(core,core or "No mapped core")

    @staticmethod
    def filename(core):
        return f"{core}_libretro.dll" if os.name=="nt" else f"{core}_libretro.so"

    def path(self,core):
        if not core or core not in DISPLAY_NAMES:return None
        p=self.core_dir/self.filename(core)
        return p if p.is_file() else None

    def status(self,core):
        if not core:return CoreStatus("unmapped","No supported core","No compatible core mapped")
        name=self.name(core)
        with self._lock:
            job=self._jobs.get(core)
        if job and job.state=="downloading":return job
        if self.path(core):
            return CoreStatus("installed","Installed",name)
        if os.name!="nt":
            return CoreStatus("unsupported","Unavailable","Automatic installer is Windows-only")
        if core in HARDWARE_PENDING:
            return CoreStatus("blocked","Hardware pending",name+" needs verified Windows rendering")
        if core not in SOFTWARE_CORES:
            return CoreStatus("unmapped","No supported core","No approved Windows core mapped")
        if job:return job
        return CoreStatus("missing","Missing",name+" - choose Download")

    def systems(self):
        return [(system,core,self.status(core)) for system,_art,_folders,_extensions,core in SYSTEMS]

    def start(self,core):
        """Invoke only from the explicit in-app Download action. Never auto-run."""
        if os.name!="nt" or core not in SOFTWARE_CORES:
            return False
        filename=self.filename(core)
        if not CORE_NAME.fullmatch(filename):
            return False
        # Existing verified core always wins; no replacement or update.
        with self._lock:
            if self.path(core) or self._busy is not None:
                return False
            self._busy=core
            self._jobs[core]=CoreStatus("downloading","Downloading",self.name(core)+" from Libretro")
        def worker():
            try:
                self.core_dir.mkdir(parents=True,exist_ok=True)
                # Reuse the checked installer, but extract into a separate
                # directory. Promote with non-overwriting Windows rename.
                with tempfile.TemporaryDirectory(prefix=".auto-core-",dir=self.core_dir) as tmp:
                    payload=self._fetch(BUILDBOT_URL+filename+".zip",timeout=60)
                    staged=_install_core_zip(payload,filename,Path(tmp))
                    sha=hashlib.sha256()
                    with staged.open("rb") as fp:
                        while chunk:=fp.read(1024*1024):sha.update(chunk)
                    target=self.core_dir/filename
                    try:os.rename(staged,target)
                    except FileExistsError:
                        if not target.is_file():raise
                    print(f"[CORE MANAGER] Available {filename}; downloaded SHA-256 {sha.hexdigest()}",flush=True)
                final=CoreStatus("installed","Installed",self.name(core))
            except Exception as exc:
                final=CoreStatus("failed","Download failed",str(exc).replace("\n"," ")[:240])
            finally:
                with self._lock:
                    self._jobs[core]=final
                    self._busy=None
        threading.Thread(target=worker,name="VyperDrive-auto-core",daemon=True).start()
        return True

    def busy(self):
        with self._lock:return self._busy
