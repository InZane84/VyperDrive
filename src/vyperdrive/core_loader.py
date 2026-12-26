# SPDX-License-Identifier: MIT

from __future__ import annotations

import struct
import sys
import ctypes
from pathlib import Path
from .libretro_core import LibretroCore
from .vyper_native_core import VyperNativeCore

def _clear_elf_execstack(so_path: str) -> None:
    if not sys.platform.startswith("linux"):
        return
    try:
        with open(so_path, "r+b") as f:
            hdr = f.read(64)
            if len(hdr) < 64 or hdr[:4] != b"\x7fELF" or hdr[4] != 2 or hdr[5] != 1:
                return
            e_phoff = struct.unpack_from("<Q", hdr, 0x20)[0]
            e_phentsize, e_phnum = struct.unpack_from("<HH", hdr, 0x36)
            for i in range(e_phnum):
                off = e_phoff + i * e_phentsize
                f.seek(off)
                phdr = f.read(8)
                if len(phdr) < 8:
                    break
                p_type, p_flags = struct.unpack("<II", phdr)
                if p_type == 0x6474E551 and (p_flags & 0x1):
                    f.seek(off + 4)
                    f.write(struct.pack("<I", p_flags & ~0x1))
                    break
    except OSError:
        pass


def load_emulation_core(core_path: str | Path, **kwargs) -> LibretroCore | VyperNativeCore:
    resolved = str(Path(core_path).expanduser().resolve())
    _clear_elf_execstack(resolved)
    probe = ctypes.CDLL(resolved, winmode=0) if sys.platform == "win32" else ctypes.CDLL(resolved)
    is_vyper = hasattr(probe, "vyper_get_system_info")
    del probe
    return VyperNativeCore(resolved, **kwargs) if is_vyper else LibretroCore(resolved, **kwargs)
