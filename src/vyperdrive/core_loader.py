# SPDX-License-Identifier: MIT

from __future__ import annotations

import struct
import sys
import ctypes
from pathlib import Path
from .libretro_core import LibretroCore
from .vyper_native_core import VyperNativeCore

def _has_elf_execstack(so_path: str) -> bool:
    if not sys.platform.startswith("linux"):
        return False
    try:
        with open(so_path, "rb") as f:
            hdr = f.read(64)
            if len(hdr) < 64 or hdr[:4] != b"\x7fELF" or hdr[4] != 2 or hdr[5] != 1:
                return False
            e_phoff = struct.unpack_from("<Q", hdr, 0x20)[0]
            e_phentsize, e_phnum = struct.unpack_from("<HH", hdr, 0x36)
            if e_phentsize < 8:
                return False
            for i in range(e_phnum):
                f.seek(e_phoff + i * e_phentsize)
                phdr = f.read(8)
                if len(phdr) < 8:
                    break
                p_type, p_flags = struct.unpack("<II", phdr)
                if p_type == 0x6474E551:
                    return bool(p_flags & 0x1)
    except OSError:
        pass
    return False


def load_emulation_core(core_path: str | Path, **kwargs) -> LibretroCore | VyperNativeCore | None:
    resolved = str(Path(core_path).expanduser().resolve())
    try:
        probe = ctypes.CDLL(resolved, winmode=0) if sys.platform == "win32" else ctypes.CDLL(resolved)
    except OSError as exc:
        if _has_elf_execstack(resolved):
            print(f"[WARNING] {Path(resolved).name} requests an executable stack (PF_X on PT_GNU_STACK) from an older toolchain/build and is unsupported by this runtime ({exc}).")
        else:
            print(f"[WARNING] Failed to load core {Path(resolved).name}: {exc}")
        return None
    is_vyper = hasattr(probe, "vyper_get_system_info")
    del probe
    return VyperNativeCore(resolved, **kwargs) if is_vyper else LibretroCore(resolved, **kwargs)
