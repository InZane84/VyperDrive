# SPDX-License-Identifier: MIT

import os
import struct
import traceback
from typing import Callable, Optional

try:
    import lupa
except ImportError:
    lupa = None

RETROPAD_KEYS = {
    0: "b", 1: "y", 2: "select", 3: "start",
    4: "up", 5: "down", 6: "left", 7: "right",
    8: "a", 9: "x", 10: "l", 11: "r",
    12: "l2", 13: "r2", 14: "l3", 15: "r3",
}


class MemoryAPI:
    def __init__(self, view: Optional[memoryview], default_endian: str = ">"):
        self.view = view.cast("B") if view is not None else None
        self.size = len(self.view) if self.view is not None else 0
        self.endian = default_endian

    def _ok(self, addr: int, width: int) -> bool:
        return self.view is not None and 0 <= addr <= (self.size - width)

    def read_u8(self, addr: int) -> int:
        return int(self.view[addr]) if self._ok(addr, 1) else 0

    def write_u8(self, addr: int, val: int) -> None:
        if self._ok(addr, 1):
            self.view[addr] = int(val) & 0xFF

    def read_s8(self, addr: int) -> int:
        v = self.read_u8(addr)
        return v - 256 if v >= 128 else v

    def write_s8(self, addr: int, val: int) -> None:
        self.write_u8(addr, int(val) & 0xFF)

    def read_u16(self, addr: int, endian: Optional[str] = None) -> int:
        if not self._ok(addr, 2):
            return 0
        e = endian or self.endian
        return struct.unpack(f"{e}H", bytes(self.view[addr : addr + 2]))[0]

    def write_u16(self, addr: int, val: int, endian: Optional[str] = None) -> None:
        if self._ok(addr, 2):
            e = endian or self.endian
            self.view[addr : addr + 2] = struct.pack(f"{e}H", int(val) & 0xFFFF)

    def read_s16(self, addr: int, endian: Optional[str] = None) -> int:
        if not self._ok(addr, 2):
            return 0
        e = endian or self.endian
        return struct.unpack(f"{e}h", bytes(self.view[addr : addr + 2]))[0]

    def write_s16(self, addr: int, val: int, endian: Optional[str] = None) -> None:
        if self._ok(addr, 2):
            e = endian or self.endian
            v = max(-32768, min(32767, int(val)))
            self.view[addr : addr + 2] = struct.pack(f"{e}h", v)

    def read_bytes(self, addr: int, length: int) -> bytes:
        return bytes(self.view[addr : addr + length]) if self._ok(addr, length) else b""

    def write_bytes(self, addr: int, data: bytes) -> None:
        if self._ok(addr, len(data)):
            self.view[addr : addr + len(data)] = data


class LiveScriptEngine:
    def __init__(self, on_status: Optional[Callable[[str], None]] = None):
        self.wram: Optional[MemoryAPI] = None
        self.port_states: dict[int, dict[str, bool]] = {0: {}, 1: {}}
        self.solo_route_p1_to_p2: bool = False
        self.script_path: str = ""
        self.last_mtime: float = 0.0
        self.on_frame_cb: Optional[Callable] = None
        self.active_ns: dict = {}
        self.lua_rt = None
        self.last_error: str = ""
        self.logs: list[str] = []
        self.frame_count: int = 0
        self.on_status = on_status or (lambda msg: None)
        self.debugger_api: dict = {}
        self.draw_cmds: list[tuple] = []

    def log(self, *args) -> None:
        msg = " ".join(str(a) for a in args)
        self.logs.append(msg)
        if len(self.logs) > 80:
            self.logs.pop(0)
        self.on_status(msg)

    def bind_wram(self, view: Optional[memoryview], endian: str = ">") -> None:
        self.wram = MemoryAPI(view, default_endian=endian) if view is not None else None
        self.frame_count = 0

    def bind_debugger(self, api: dict) -> None:
        self.debugger_api = dict(api)

    def update_bits(self, p1_bits: int, p2_bits: int) -> None:
        d0 = {name: bool(p1_bits & (1 << idx)) for idx, name in RETROPAD_KEYS.items()}
        d1 = {name: bool(p2_bits & (1 << idx)) for idx, name in RETROPAD_KEYS.items()}
        self.port_states[0] = d0
        self.port_states[1] = dict(d0) if self.solo_route_p1_to_p2 else d1

    def get_input(self, port: int = 2) -> dict[str, bool]:
        idx = 0 if port == 0 else (1 if port in (1, 2) else 0)
        return dict(self.port_states.get(idx, {}))

    def _build_env(self) -> dict:
        assert self.wram is not None
        env = {
            "wram": self.wram,
            "read_u8": self.wram.read_u8, "write_u8": self.wram.write_u8,
            "read_s8": self.wram.read_s8, "write_s8": self.wram.write_s8,
            "read_u16": self.wram.read_u16, "write_u16": self.wram.write_u16,
            "read_s16": self.wram.read_s16, "write_s16": self.wram.write_s16,
            "get_input": self.get_input,
            "set_endian": lambda e: setattr(self.wram, "endian", e),
            "log": self.log, "print": self.log,
            "frame": lambda: self.frame_count,
        }
        env.update({
            "draw_rect": lambda x, y, w, h, color="#00FF66", thickness=1.5: self.draw_cmds.append(("rect", float(x), float(y), float(w), float(h), str(color), float(thickness))),
            "draw_box": lambda x, y, w, h, color="#00FF6644": self.draw_cmds.append(("box", float(x), float(y), float(w), float(h), str(color))),
            "draw_line": lambda x1, y1, x2, y2, color="#FFCC00", thickness=1.5: self.draw_cmds.append(("line", float(x1), float(y1), float(x2), float(y2), str(color), float(thickness))),
            "draw_text": lambda x, y, text, color="#FFFFFF": self.draw_cmds.append(("text", float(x), float(y), str(text), str(color))),
        })
        env.update(self.debugger_api)
        return env

    def load_script(self, path: str) -> bool:
        self.script_path = path
        self.on_frame_cb = None
        self.last_error = ""
        if not path or not os.path.exists(path):
            self.last_error = f"Script not found: {path}"
            return False
        try:
            self.last_mtime = os.path.getmtime(path)
            with open(path, "r", encoding="utf-8") as f:
                code = f.read()
            ok = self.inject_code(code, lang="lua" if path.lower().endswith(".lua") else "python", source=path)
            if ok:
                self.log(f"[Script] Loaded {os.path.basename(path)}")
            return ok
        except Exception:
            self.last_error = traceback.format_exc()
            return False

    def unload_script(self) -> None:
        self.script_path = ""
        self.on_frame_cb = None
        self.lua_rt = None
        self.draw_cmds.clear()
        self.last_error = ""
        self.log("[Script] Unloaded hook")

    def inject_code(self, code: str, lang: str = "python", source: str = "<live>") -> bool:
        if self.wram is None or self.wram.view is None:
            self.last_error = "WRAM unavailable (boot a ROM first)"
            return False
        self.last_error = ""
        env = self._build_env()
        try:
            if lang == "lua":
                if lupa is None:
                    self.last_error = "Lua requires lupa (uv add lupa / pip install lupa)"
                    return False
                self.lua_rt = lupa.LuaRuntime(unpack_returned_tuples=True)
                g = self.lua_rt.globals()
                for k, v in env.items():
                    g[k] = v
                self.lua_rt.execute(code)
                fn = g["on_frame"]
                self.on_frame_cb = fn if fn is not None else None
            else:
                ns = dict(env)
                self.active_ns = ns
                exec(compile(code, source, "exec"), ns, ns)
                self.on_frame_cb = ns.get("on_frame") if callable(ns.get("on_frame")) else None
            return True
        except Exception:
            self.last_error = traceback.format_exc()
            self.on_frame_cb = None
            return False

    def step_frame(self) -> None:
        self.frame_count += 1
        self.draw_cmds.clear()
        if self.script_path and os.path.exists(self.script_path):
            mtime = os.path.getmtime(self.script_path)
            if mtime != self.last_mtime:
                self.load_script(self.script_path)
        if self.on_frame_cb is not None and self.wram is not None:
            try:
                self.on_frame_cb()
            except Exception:
                self.last_error = traceback.format_exc()
                self.on_frame_cb = None
