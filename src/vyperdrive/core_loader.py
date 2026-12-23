# SPDX-License-Identifier: MIT

from __future__ import annotations
import ctypes
import os
from pathlib import Path
from .libretro_core import LibretroCore
from .vyper_native_core import VyperNativeCore
from .native_library import release_library_reference

def load_emulation_core(core_path: str | Path, **kwargs) -> LibretroCore | VyperNativeCore:
    resolved = str(Path(core_path).expanduser().resolve())
    # Suyu uses AppData itself rather than just RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY.
    # Keep its firmware and writes inside the private VyperDrive profile.
    previous = None
    if os.name == "nt" and Path(resolved).name.casefold() == "suyu_libretro.dll":
        runtime = Path(os.environ.get("VYPERDRIVE_SWITCH_RUNTIME") or (Path.home()/"switch-runtime")).resolve()
        runtime.mkdir(parents=True, exist_ok=True)
        previous = {k: os.environ.get(k) for k in ("APPDATA", "LOCALAPPDATA")}
        for k in previous: os.environ[k] = str(runtime)
    probe = None
    try:
        probe = ctypes.CDLL(resolved)
        is_vyper = hasattr(probe, "vyper_get_system_info")
        result = VyperNativeCore(resolved, **kwargs) if is_vyper else LibretroCore(resolved, **kwargs)
        if previous is not None: result._switch_runtime_previous_env = previous
        return result
    except BaseException:
        if previous is not None:
            for k,v in previous.items():
                if v is None: os.environ.pop(k, None)
                else: os.environ[k] = v
        raise
    finally:
        if probe is not None: release_library_reference(probe)
