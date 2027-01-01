from __future__ import annotations
import ast, hashlib, json, operator, struct, zipfile, zlib
from pathlib import Path
from typing import Any
from .paths import config_dir, data_dir

TYPE_MAP = {"u8": ("B", 1), "s8": ("b", 1), "u16": ("H", 2), "s16": ("h", 2), "u32": ("I", 4), "s32": ("i", 4)}
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.BitAnd: operator.and_, ast.BitOr: operator.or_, ast.RShift: operator.rshift, ast.LShift: operator.lshift}

def _eval_expr(expr: str, env: dict[str, int]) -> int:
    def _ev(n):
        if isinstance(n, ast.Expression): return _ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, int): return int(n.value)
        if isinstance(n, ast.Name) and n.id in env: return int(env[n.id])
        if isinstance(n, ast.BinOp) and type(n.op) in OPS: return int(OPS[type(n.op)](_ev(n.left), _ev(n.right)))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub): return -_ev(n.operand)
        raise ValueError("unsafe expr")
    return _ev(ast.parse(expr, mode="eval"))

def _parse_int(v: Any) -> int:
    return int(v, 0) if isinstance(v, str) else int(v)

def _rom_hashes(rom_path: Path) -> tuple[str, str]:
    data = b""
    if rom_path.suffix.lower() == ".zip":
        with zipfile.ZipFile(rom_path, "r") as zf:
            for n in zf.namelist():
                if not n.endswith("/"):
                    data = zf.read(n); break
    else:
        data = rom_path.read_bytes()
    if rom_path.suffix.lower() in {".smc", ".sfc", ".fig", ".swc"} and (len(data) % 1024) == 512:
        data = data[512:]
    return f"{zlib.crc32(data) & 0xFFFFFFFF:08x}", hashlib.md5(data).hexdigest().lower()

class WramProfile:
    def __init__(self, data: dict[str, Any], source: Path):
        self.data = data
        self.source = source
        self.game = str(data.get("game", source.stem))
        self.system = str(data.get("system", ""))
        mem = data.get("memory", {})
        dom = str(mem.get("domain", "SYSTEM_RAM")).upper()
        self.domain_id = {"SAVE_RAM": 0, "RTC": 1, "SYSTEM_RAM": 2, "VIDEO_RAM": 3}.get(dom, 2)
        self.big_endian = str(mem.get("endian", "little")).lower().startswith("big")
        self.base_offset = _parse_int(mem.get("base_offset", 0))
        self.ptr_mask = _parse_int(mem.get("pointer_mask", "0xFFFFFFFF"))
        self.fields: dict[str, dict[str, Any]] = data.get("fields", {})
        self.active_if: dict[str, Any] = data.get("active_if", {})
        self.stages: dict[int, str] = {_parse_int(k): str(v) for k, v in data.get("stage_lookup", {}).items()}
        self.formats: dict[str, str] = data.get("formats", {})

    def _read_one(self, view: memoryview, spec: dict[str, Any]) -> int:
        pfx = ">" if self.big_endian else "<"
        if "chain" in spec:
            cur = 0
            for idx, step in enumerate(spec["chain"]):
                off = _parse_int(step)
                addr = (off - self.base_offset) if idx == 0 else (cur + off)
                if not (0 <= addr <= len(view) - 4): return 0
                cur = struct.unpack_from(pfx + "I", view, addr)[0] & self.ptr_mask
            addr = cur
        else:
            addr = _parse_int(spec["addr"]) - self.base_offset
        fmt, sz = TYPE_MAP[spec.get("type", "u16")]
        if not (0 <= addr <= len(view) - sz): return 0
        val = struct.unpack_from(pfx + fmt, view, addr)[0]
        if "mask" in spec: val &= _parse_int(spec["mask"])
        if "shift" in spec: val >>= int(spec["shift"])
        return int(val)

    def read(self, wram: bytes | memoryview) -> dict[str, Any] | None:
        view = wram if isinstance(wram, memoryview) else memoryview(wram)
        vals: dict[str, int] = {}
        for k, spec in self.fields.items():
            if "expr" not in spec:
                vals[k] = self._read_one(view, spec)
        for k, expected in self.active_if.items():
            if vals.get(k) != _parse_int(expected):
                return None
        for k, spec in self.fields.items():
            if "expr" in spec:
                vals[k] = _eval_expr(str(spec["expr"]), vals)
        sid = int(vals.get("stage", vals.get("zone", 0)))
        out: dict[str, Any] = dict(vals)
        out["stage_id"] = sid
        out["stage_name"] = self.stages.get(sid, f"Stage {sid}")
        out["x"] = int(vals.get("world_x", vals.get("x", 0)))
        out["y"] = int(vals.get("world_y", vals.get("y", 0)))
        out["cx"] = int(vals.get("cam_x", out["x"]))
        out["cy"] = int(vals.get("cam_y", out["y"]))
        if "node_tag" in self.formats:
            try: out["node_tag"] = self.formats["node_tag"].format(**out)
            except Exception: pass
        return out

class WramProfileResolver:
    def __init__(self) -> None:
        self._cache_rom: str = ""
        self._cached: WramProfile | None = None

    def reload(self) -> None:
        self._cache_rom = ""
        self._cached = None

    def _search_dirs(self) -> list[Path]:
        repo_dir = Path(__file__).resolve().parents[2] / "profiles"
        return [config_dir() / "profiles", data_dir() / "profiles", repo_dir]

    def resolve(self, rom_path: Path | None) -> WramProfile | None:
        if rom_path is None or not rom_path.is_file(): return None
        key = str(rom_path)
        if key == self._cache_rom: return self._cached
        self._cache_rom = key
        self._cached = None
        try: crc, md5 = _rom_hashes(rom_path)
        except Exception: return None
        slug = "".join(c.lower() if c.isalnum() else "_" for c in rom_path.stem).strip("_")
        for root in self._search_dirs():
            if not root.is_dir(): continue
            for p in sorted(root.rglob("*.json")):
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    hashes = data.get("hashes", {})
                    crcs = [str(c).lower() for c in hashes.get("crc32", [])]
                    md5s = [str(m).lower() for m in hashes.get("md5", [])]
                    if crc in crcs or md5 in md5s or p.stem.lower() == slug:
                        self._cached = WramProfile(data, p)
                        return self._cached
                except Exception:
                    continue
        return None
