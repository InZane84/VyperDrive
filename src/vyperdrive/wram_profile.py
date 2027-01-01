from __future__ import annotations
import ast, hashlib, json, operator, struct, zipfile, zlib
from pathlib import Path
from typing import Any
from .paths import config_dir, data_dir

TYPE_MAP = {
    "u8": ("B", 1), "s8": ("b", 1), "i8": ("b", 1),
    "u16": ("H", 2), "s16": ("h", 2), "i16": ("h", 2),
    "u32": ("I", 4), "s32": ("i", 4), "i32": ("i", 4),
    "bcd8": ("B", 1), "bcd16": ("H", 2), "bcd32": ("I", 4),
}
OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.BitAnd: operator.and_,
    ast.BitOr: operator.or_,
    ast.BitXor: operator.xor,
    ast.RShift: operator.rshift,
    ast.LShift: operator.lshift,
}
CMPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}

def _eval_expr(expr: str, env: dict[str, int]) -> int:
    def _ev(n: ast.AST) -> Any:
        if isinstance(n, ast.Expression):
            return _ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, bool)):
            return int(n.value)
        if isinstance(n, ast.Name) and n.id in env:
            return int(env[n.id])
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            return int(OPS[type(n.op)](_ev(n.left), _ev(n.right)))
        if isinstance(n, ast.UnaryOp):
            if isinstance(n.op, ast.USub): return -int(_ev(n.operand))
            if isinstance(n.op, ast.Invert): return ~int(_ev(n.operand))
            if isinstance(n.op, ast.Not): return int(not bool(_ev(n.operand)))
        if isinstance(n, ast.BoolOp):
            if isinstance(n.op, ast.And):
                return int(all(bool(_ev(v)) for v in n.values))
            if isinstance(n.op, ast.Or):
                return int(any(bool(_ev(v)) for v in n.values))
        if isinstance(n, ast.Compare):
            left = _ev(n.left)
            for op, comp in zip(n.ops, n.comparators):
                if type(op) not in CMPS:
                    raise ValueError("unsafe expr")
                right = _ev(comp)
                if not CMPS[type(op)](left, right):
                    return 0
                left = right
            return 1
        if isinstance(n, (ast.Tuple, ast.List)):
            return tuple(_ev(elt) for elt in n.elts)
        if isinstance(n, ast.IfExp):
            return int(_ev(n.body) if bool(_ev(n.test)) else _ev(n.orelse))
        raise ValueError("unsafe expr")
    return int(_ev(ast.parse(expr, mode="eval")))

def _parse_int(v: Any) -> int:
    return int(v, 0) if isinstance(v, str) else int(v)

def _decode_bcd(val: int, nbytes: int) -> int:
    out = 0
    mult = 1
    for _ in range(nbytes * 2):
        out += (val & 0xF) * mult
        val >>= 4
        mult *= 10
    return out

def _rom_hashes(rom_path: Path) -> tuple[str, str]:
    data = b""
    ext = rom_path.suffix.lower()
    if ext == ".zip":
        with zipfile.ZipFile(rom_path, "r") as zf:
            infos = [zi for zi in zf.infolist() if not zi.is_dir()]
            if infos:
                best = max(infos, key=lambda zi: zi.file_size)
                ext = Path(best.filename).suffix.lower()
                data = zf.read(best.filename)
    else:
        data = rom_path.read_bytes()
    if ext in {".smc", ".sfc", ".fig", ".swc"} and (len(data) % 1024) == 512:
        data = data[512:]
    return f"{zlib.crc32(data) & 0xFFFFFFFF:08x}", hashlib.md5(data).hexdigest().lower()

class WramProfile:
    def __init__(self, data: dict[str, Any], source: Path):
        self.data = data
        self.source = source
        self.schema_version = int(data.get("schema_version", 1))
        self.game = str(data.get("game", source.stem))
        self.system = str(data.get("system", ""))
        mem = data.get("memory", {})
        dom = str(mem.get("domain", "SYSTEM_RAM")).upper()
        self.domain_id = {"SAVE_RAM": 0, "RTC": 1, "SYSTEM_RAM": 2, "VIDEO_RAM": 3}.get(dom, 2)
        self.big_endian = str(mem.get("endian", "little")).lower().startswith("big")
        self.base_offset = _parse_int(mem.get("base_offset", 0))
        self.ptr_mask = _parse_int(mem.get("pointer_mask", "0xFFFFFFFF"))
        self.fields: dict[str, dict[str, Any]] = data.get("fields", {})
        self.active_if: dict[str, Any] | str = data.get("active_if", {})
        self.map_cfg: dict[str, Any] = data.get("map", {})
        self.stages: dict[int, str] = {_parse_int(k): str(v) for k, v in data.get("stage_lookup", {}).items()}
        self.formats: dict[str, str] = data.get("formats", {})

    def _read_one(self, view: memoryview, spec: dict[str, Any]) -> int:
        big = str(spec["endian"]).lower().startswith("big") if "endian" in spec else self.big_endian
        base_off = _parse_int(spec["base_offset"]) if "base_offset" in spec else self.base_offset
        pfx = ">" if big else "<"
        if "chain" in spec:
            cur = 0
            for idx, step in enumerate(spec["chain"]):
                off = _parse_int(step)
                addr = (off - base_off) if idx == 0 else (cur + off)
                if not (0 <= addr <= len(view) - 4): return 0
                cur = struct.unpack_from(pfx + "I", view, addr)[0] & self.ptr_mask
            addr = cur
        else:
            addr = _parse_int(spec["addr"]) - base_off
        tname = str(spec.get("type", "u16"))
        fmt, sz = TYPE_MAP[tname]
        if not (0 <= addr <= len(view) - sz): return 0
        val = struct.unpack_from(pfx + fmt, view, addr)[0]
        if "mask" in spec: val &= _parse_int(spec["mask"])
        if "shift" in spec: val >>= int(spec["shift"])
        if tname.startswith("bcd") or spec.get("bcd"):
            val = _decode_bcd(int(val), sz)
        return int(val)

    def _check_active(self, vals: dict[str, int]) -> bool:
        if not self.active_if:
            return True
        if isinstance(self.active_if, str):
            return bool(_eval_expr(self.active_if, vals))
        for k, cond in self.active_if.items():
            v = vals.get(k)
            if v is None:
                return False
            if isinstance(cond, dict):
                if "eq" in cond and v != _parse_int(cond["eq"]): return False
                if "ne" in cond and v == _parse_int(cond["ne"]): return False
                if "min" in cond and v < _parse_int(cond["min"]): return False
                if "max" in cond and v > _parse_int(cond["max"]): return False
                if "in" in cond and v not in [_parse_int(x) for x in cond["in"]]: return False
                if "not_in" in cond and v in [_parse_int(x) for x in cond["not_in"]]: return False
            elif isinstance(cond, (list, tuple)):
                if v not in [_parse_int(x) for x in cond]:
                    return False
            elif v != _parse_int(cond):
                return False
        return True

    def _resolve_map_int(self, key: str, vals: dict[str, int], default: int) -> int:
        spec = self.map_cfg.get(key)
        if spec is None:
            return default
        if isinstance(spec, int):
            return spec
        s = str(spec).strip()
        if s in vals:
            return int(vals[s])
        return _eval_expr(s, vals)

    def read(self, wram: bytes | memoryview) -> dict[str, Any] | None:
        view = wram if isinstance(wram, memoryview) else memoryview(wram)
        vals: dict[str, int] = {}
        for k, spec in self.fields.items():
            if "expr" not in spec:
                vals[k] = self._read_one(view, spec)
        is_act = self._check_active(vals)
        for k, spec in self.fields.items():
            if "expr" in spec:
                try: vals[k] = _eval_expr(str(spec["expr"]), vals)
                except Exception: vals[k] = 0
        sid = self._resolve_map_int("stage_id", vals, int(vals.get("stage", vals.get("zone", 0))))
        out: dict[str, Any] = dict(vals)
        out["active"] = is_act
        out["stage_id"] = sid
        out["stage_name"] = self.stages.get(sid, f"Stage {sid}")
        if "zone_key" in self.map_cfg:
            try: out["zone_key"] = str(self.map_cfg["zone_key"]).format(**vals)
            except Exception: out["zone_key"] = str(sid)
        else:
            out["zone_key"] = str(sid)
        out["x"] = self._resolve_map_int("x", vals, int(vals.get("world_x", vals.get("x", 0))))
        out["y"] = self._resolve_map_int("y", vals, int(vals.get("world_y", vals.get("y", 0))))
        out["cx"] = self._resolve_map_int("cam_x", vals, int(vals.get("cam_x", out["x"])))
        out["cy"] = self._resolve_map_int("cam_y", vals, int(vals.get("cam_y", out["y"])))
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

    _SKIP_DISC_EXTS = {".iso", ".chd", ".cue", ".rvz", ".gcm", ".wbfs", ".cso", ".pbp", ".3ds", ".cci", ".cia", ".nsp", ".xci"}

    def resolve(self, rom_path: Path | str | None) -> WramProfile | None:
        if rom_path is None:
            return None
        rom_path = Path(rom_path)
        if rom_path.suffix.lower() in self._SKIP_DISC_EXTS:
            return None
        try:
            if rom_path.stat().st_size > 64 * 1024 * 1024:
                return None
        except OSError:
            return None
        if not rom_path.is_file(): return None
        key = str(rom_path)
        if key == self._cache_rom: return self._cached
        self._cache_rom = key
        self._cached = None
        try: crc, md5 = _rom_hashes(rom_path)
        except Exception: return None
        slug = "".join(c.lower() if c.isalnum() else "_" for c in rom_path.stem).strip("_")
        candidates: list[tuple[Path, dict[str, Any]]] = []
        for root in self._search_dirs():
            if not root.is_dir(): continue
            for p in sorted(root.rglob("*.json")):
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    hashes = data.get("hashes", {})
                    crcs = [str(c).lower() for c in hashes.get("crc32", [])]
                    md5s = [str(m).lower() for m in hashes.get("md5", [])]
                    if crc in crcs or md5 in md5s:
                        self._cached = WramProfile(data, p)
                        return self._cached
                    candidates.append((p, data))
                except Exception:
                    continue
        for p, data in candidates:
            if p.stem.lower() == slug:
                self._cached = WramProfile(data, p)
                return self._cached
        return None
