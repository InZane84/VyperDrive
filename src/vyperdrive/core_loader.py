# SPDX-License-Identifier: MIT

from __future__ import annotations

import sys
import ctypes
from pathlib import Path
from .libretro_core import LibretroCore
from .vyper_native_core import VyperNativeCore

def load_emulation_core(core_path: str | Path, **kwargs) -> LibretroCore | VyperNativeCore:
    resolved = str(Path(core_path).expanduser().resolve())
    probe = ctypes.CDLL(resolved, winmode=0) if sys.platform == "win32" else ctypes.CDLL(resolved)
    is_vyper = hasattr(probe, "vyper_get_system_info")
    del probe
    return VyperNativeCore(resolved, **kwargs) if is_vyper else LibretroCore(resolved, **kwargs)
