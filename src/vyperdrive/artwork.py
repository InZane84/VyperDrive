# SPDX-License-Identifier: MIT

from __future__ import annotations

import email.utils
import html
import http.client
import json
import queue
import re
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Callable

from vyperdrive.paths import config_dir as _vd_cfg_dir, data_dir as _vd_data_dir

from vyperdrive import __version__ as _APP_VERSION

USER_AGENT = f"VyperDrive/{_APP_VERSION}"
PRIMARY_BASE_URL = "https://thumbnails.libretro.com"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MISSING_TTL_SECONDS = 14 * 24 * 3600
PNG_END_MARKER = bytes.fromhex("49454e44ae426082")
MAX_PNG_BYTES = 8 * 1024 * 1024
TEMP_ERROR_TTL_SECONDS = 24 * 3600
REQUEST_DELAY_SECONDS = 0.35
MISSING_FLUSH_COUNT = 10
MISSING_FLUSH_SECONDS = 15.0
INDEX_TTL_SECONDS = 14 * 24 * 3600
MAX_INDEX_BYTES = 16 * 1024 * 1024

CORE_TO_LIBRETRO_SYSTEM: dict[str, str] = {
    "genesis_plus_gx": "Sega - Mega Drive - Genesis",
    "blastem": "Sega - Mega Drive - Genesis",
    "picodrive": "Sega - Mega Drive - Genesis",
    "mupen64plus": "Nintendo - Nintendo 64",
    "parallel_n64": "Nintendo - Nintendo 64",
    "parallel ps2": "Sony - PlayStation 2",
    "pcsx2": "Sony - PlayStation 2",
    "lrps2": "Sony - PlayStation 2",
    "pcee2": "Sony - PlayStation 2",
    "playstation 2": "Sony - PlayStation 2",
    "swanstation": "Sony - PlayStation",
    "duckstation": "Sony - PlayStation",
    "pcsx": "Sony - PlayStation",
    "mednafen_psx": "Sony - PlayStation",
    "ppsspp": "Sony - PlayStation Portable",
    "snes9x": "Nintendo - Super Nintendo Entertainment System",
    "bsnes": "Nintendo - Super Nintendo Entertainment System",
    "nestopia": "Nintendo - Nintendo Entertainment System",
    "fceumm": "Nintendo - Nintendo Entertainment System",
    "mgba": "Nintendo - Game Boy Advance",
    "gambatte": "Nintendo - Game Boy",
    "melonds": "Nintendo - Nintendo DS",
    "desmume": "Nintendo - Nintendo DS",
    "azahar": "Nintendo - Nintendo 3DS",
    "citra": "Nintendo - Nintendo 3DS",
    "dolphin": "Nintendo - GameCube",
    "gamecube": "Nintendo - GameCube",
    "xemu": "Microsoft - Xbox",
    "xbox": "Microsoft - Xbox",
    "flycast": "Sega - Dreamcast",
    "mednafen_saturn": "Sega - Saturn",
    "yabause": "Sega - Saturn",
    "kronos": "Sega - Saturn",
    "fbneo": "FBNeo - Arcade Games",
    "finalburn neo": "FBNeo - Arcade Games",
    "final burn neo": "FBNeo - Arcade Games",
    "finalburn": "FBNeo - Arcade Games",
    "geolith": "SNK - Neo Geo",
    "neogeo": "SNK - Neo Geo",
    "neo geo": "SNK - Neo Geo",
    "beetle psx": "Sony - PlayStation",
    "beetle saturn": "Sega - Saturn",
}

ART_CATEGORIES = ("Named_Boxarts", "Named_Titles", "Named_Snaps")


_INFO_DB_RE = re.compile(r"^\s*database\s*=\s*(?:\x22([^\x22]*)\x22|(.+?))\s*$", re.MULTILINE)
_INFO_CACHE: dict[Path, tuple[int, list[str]]] = {}
_DISC_EXTS = (".cue", ".chd", ".iso", ".cso", ".zso", ".pbp", ".rvz", ".m3u")
_DISC_HINTS = ("cd", "playstation", "saturn", "dreamcast", "gamecube", "wii", "3do", "pc-fx")
_EXT_TO_SYSTEM_HINTS: dict[str, tuple[str, ...]] = {
    ".gba": ("Nintendo - Game Boy Advance",),
    ".gba2": ("Nintendo - Game Boy Advance",),
    ".gbc": ("Nintendo - Game Boy Color",),
    ".gb": ("Nintendo - Game Boy",),
    ".gb2": ("Nintendo - Game Boy",),
    ".duck": ("Welback - Mega Duck",),
    ".md0": ("Welback - Mega Duck",),
    ".md1": ("Welback - Mega Duck",),
    ".md2": ("Welback - Mega Duck",),
    ".md20s": ("Welback - Mega Duck",),
    ".md25s": ("Welback - Mega Duck",),
    ".nds": ("Nintendo - Nintendo DS",),
    ".dsi": ("Nintendo - Nintendo DS",),
    ".3ds": ("Nintendo - Nintendo 3DS",),
    ".cci": ("Nintendo - Nintendo 3DS",),
    ".cia": ("Nintendo - Nintendo 3DS",),
    ".z64": ("Nintendo - Nintendo 64",),
    ".n64": ("Nintendo - Nintendo 64",),
    ".v64": ("Nintendo - Nintendo 64",),
    ".md": ("Sega - Mega Drive - Genesis",),
    ".gen": ("Sega - Mega Drive - Genesis",),
    ".smd": ("Sega - Mega Drive - Genesis",),
    ".gg": ("Sega - Game Gear",),
    ".sms": ("Sega - Master System - Mark III",),
    ".sg": ("Sega - Master System - Mark III",),
    ".sfc": ("Nintendo - Super Nintendo Entertainment System",),
    ".smc": ("Nintendo - Super Nintendo Entertainment System",),
    ".nes": ("Nintendo - Nintendo Entertainment System",),
    ".fds": ("Nintendo - Nintendo Entertainment System",),
    ".cdi": ("Sega - Dreamcast",),
    ".gdi": ("Sega - Dreamcast",),
    ".gcm": ("Nintendo - GameCube",),
    ".gcz": ("Nintendo - GameCube",),
    ".pce": ("NEC - PC Engine - TurboGrafx 16",),
    ".ngp": ("SNK - Neo Geo Pocket",),
    ".ngc": ("SNK - Neo Geo Pocket Color",),
}


def parse_core_info_databases(info_path: Path | None) -> list[str]:
    if info_path is None:
        return []
    try:
        mtime = info_path.stat().st_mtime_ns
    except OSError:
        return []
    cached = _INFO_CACHE.get(info_path)
    if cached is not None and cached[0] == mtime:
        return list(cached[1])
    try:
        text = info_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    m = _INFO_DB_RE.search(text)
    if not m:
        _INFO_CACHE[info_path] = (mtime, [])
        return []
    raw = m.group(1) if m.group(1) is not None else m.group(2)
    dbs = [part.strip() for part in raw.split("|") if part.strip()]
    _INFO_CACHE[info_path] = (mtime, dbs)
    return list(dbs)


def resolve_system_candidates(
    core_name: str,
    rom_path: Path | None = None,
    info_path: Path | None = None,
) -> list[str]:
    ext = rom_path.suffix.lower() if rom_path is not None else ""
    dbs = parse_core_info_databases(info_path)
    if dbs:
        if len(dbs) == 1:
            return dbs
        ordered: list[str] = []
        for h in _EXT_TO_SYSTEM_HINTS.get(ext, ()):
            if h in dbs and h not in ordered:
                ordered.append(h)
        if not ordered and ext in _DISC_EXTS:
            for d in dbs:
                low_d = d.lower()
                if any(tok in low_d for tok in _DISC_HINTS) and d not in ordered:
                    ordered.append(d)
        low_core = re.sub(r"[^a-z0-9]+", " ", core_name.lower()).strip()
        for key, sys_name in CORE_TO_LIBRETRO_SYSTEM.items():
            norm_key = re.sub(r"[^a-z0-9]+", " ", key.lower()).strip()
            if norm_key in low_core and sys_name in dbs and sys_name not in ordered:
                ordered.append(sys_name)
                break
        for d in dbs:
            if d not in ordered:
                ordered.append(d)
        return ordered
    hints = _EXT_TO_SYSTEM_HINTS.get(ext)
    if hints:
        return list(hints)
    low = re.sub(r"[^a-z0-9]+", " ", core_name.lower()).strip()
    for key, sys_name in CORE_TO_LIBRETRO_SYSTEM.items():
        norm_key = re.sub(r"[^a-z0-9]+", " ", key.lower()).strip()
        if norm_key in low:
            return [sys_name]
    return []


def resolve_system_name(
    core_name: str,
    rom_path: Path | None = None,
    info_path: Path | None = None,
) -> str | None:
    cands = resolve_system_candidates(core_name, rom_path, info_path)
    return cands[0] if cands else None

def sanitize_libretro_name(stem: str) -> str:
    """Replaces characters forbidden in thumbnail filenames with underscores."""
    stem = re.sub(r"\s*\(Track\s*\d+\)", "", stem, flags=re.IGNORECASE).strip()
    stem = re.sub(r"\.(?:xiso|nkit)$", "", stem, flags=re.IGNORECASE).strip()
    for ch in "&*/:`<>?\\|" + chr(34):
        stem = stem.replace(ch, "_")
    return stem


def normalize_title_key(stem: str) -> str:
    """Strips parenthetical/bracketed tags like (USA), (Rev 1), [!], and punctuation for fuzzy matching."""
    base = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", stem)
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"[\x27\u2019]", "", base.lower())).strip()



_REGION_RE = re.compile(
    r"\b(USA|Europe|Japan|World|Korea|Australia|Brazil|France|Germany|Spain|Italy|Asia|China|Russia|Taiwan|Sweden|Netherlands|Canada|UK)\b",
    re.IGNORECASE,
)


def _is_nonempty_file(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _regions_compatible(stem_a: str, stem_b: str) -> bool:
    ra = {m.lower() for m in _REGION_RE.findall(stem_a)}
    rb = {m.lower() for m in _REGION_RE.findall(stem_b)}
    if not ra or not rb or "world" in ra or "world" in rb:
        return True
    return not ra.isdisjoint(rb)


_PAREN_REGION_RE = re.compile(
    r"\([^)]*\b(USA|Europe|Japan|World|Korea|Australia|Brazil|France|Germany|Spain|Italy|Asia|China|Russia|Taiwan|Sweden|Netherlands|Canada|UK)\b[^)]*\)",
    re.IGNORECASE,
)
_FALLBACK_REGIONS = ("USA", "World", "Europe", "Japan")


_HREF_PNG_RE = re.compile(r"href=[\x22\x27]([^\x22\x27]+\.png)[\x22\x27]", re.IGNORECASE)
_BAD_TAG_RE = re.compile(r"\((?:sample|beta|proto|demo|unl|pirate|hack|aftermarket|virtual console|switch|retro-bit|kiosk|test)\)|\[t-", re.IGNORECASE)
_PAREN_GROUP_RE = re.compile(r"\([^)]*\)")


def _rank_remote_stem(target_stem: str, cand_stem: str) -> tuple[int, int, int, int]:
    exact = 0 if cand_stem == target_stem else 1
    bad = 1 if _BAD_TAG_RE.search(cand_stem) else 0
    tags = " ".join(_PAREN_GROUP_RE.findall(cand_stem)).lower()
    reg = 0 if "usa" in tags else 1 if "world" in tags else 2 if "europe" in tags else 3 if "japan" in tags else 4
    return (exact, bad, reg, len(cand_stem))


def _token_sort_key(norm_key: str) -> str:
    parts = norm_key.split()
    return " ".join(sorted(parts)) if len(parts) >= 3 else ""


def _lookup_index_hits(ridx: dict[str, list[str]], clean_stem: str) -> list[str]:
    norm = normalize_title_key(clean_stem)
    if not norm:
        return []
    hits = list(ridx.get(norm, ()))
    if hits:
        return hits
    tkey = _token_sort_key(norm)
    if not tkey:
        return []
    out: list[str] = []
    for k, stems in ridx.items():
        if _token_sort_key(k) == tkey:
            out.extend(stems)
    return out


def _rank_index_candidates(clean_stem: str, norm_hits: list[str], limit: int = 3) -> list[str]:
    compat = sorted(
        (st for st in norm_hits if _regions_compatible(clean_stem, st)),
        key=lambda st: _rank_remote_stem(clean_stem, st),
    )
    other = sorted(
        (st for st in norm_hits if not _regions_compatible(clean_stem, st)),
        key=lambda st: _rank_remote_stem(clean_stem, st),
    )
    return (compat + other)[:limit]


def _stem_candidates(clean_stem: str) -> list[str]:
    if not clean_stem:
        return []
    if _PAREN_REGION_RE.search(clean_stem):
        return [clean_stem]
    return [*(f"{clean_stem} ({r})" for r in _FALLBACK_REGIONS), clean_stem]


class ArtworkManager:
    """Loads local box art, title screens, and snaps, with polite on-demand online fetching."""

    def __init__(
        self,
        cache_dir: Path | None = None,
        online_enabled: bool = True,
        on_downloaded: Callable[[Path], None] | None = None,
    ) -> None:
        self.cache_dir = cache_dir or (_vd_data_dir() / "thumbnails")
        self.online_enabled = online_enabled
        self.on_downloaded = on_downloaded
        self._lock = threading.Lock()
        self._local_index: dict[tuple[str, str], dict[str, list[Path]]] = {}
        self._core_info_paths: dict[str, Path] = {}
        self._missing_file = self.cache_dir / "missing_cache.json"
        self._missing_cache: dict[str, float] = self._load_missing_cache()
        self._in_flight: set[tuple[str, str, str]] = set()
        self._fail_counts: dict[str, int] = {}
        self._retry_not_before: dict[str, float] = {}
        self._consecutive_429 = 0
        self._global_pause_until = 0.0
        self._conn: http.client.HTTPConnection | None = None
        self._conn_host: tuple[str, str] | None = None
        self._remote_index: dict[tuple[str, str], dict[str, list[str]]] = {}
        self._index_retry_not_before: dict[tuple[str, str], float] = {}
        self._disk_index_checked: set[tuple[str, str]] = set()
        self._queue: queue.Queue[tuple[str, str, str] | None] = queue.Queue()
        self._stop_event = threading.Event()
        self._worker = threading.Thread(
            target=self._download_worker,
            name="vyperdrive-artwork-fetcher",
            daemon=True,
        )
        self._worker.start()

    def shutdown(self) -> None:
        self._stop_event.set()
        self._queue.put(None)
        if self._worker.is_alive():
            self._worker.join(timeout=1.5)

    def _load_missing_cache(self) -> dict[str, float]:
        if not self._missing_file.is_file():
            return {}
        try:
            data = json.loads(self._missing_file.read_text(encoding="utf-8"))
            now = time.time()
            return {
                k: float(ts)
                for k, ts in data.items()
                if (now - float(ts)) < MISSING_TTL_SECONDS
            }
        except Exception:
            return {}

    def _save_missing_cache(self) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = self._missing_file.with_suffix(".tmp")
            with self._lock:
                payload = json.dumps(self._missing_cache, indent=2)
            tmp.write_text(payload, encoding="utf-8")
            tmp.replace(self._missing_file)
        except Exception:
            pass

    def _is_known_missing(self, cache_key: str) -> bool:
        now = time.time()
        mono = time.monotonic()
        with self._lock:
            ts = self._missing_cache.get(cache_key)
            if ts is not None:
                if (now - ts) < MISSING_TTL_SECONDS:
                    return True
                self._missing_cache.pop(cache_key, None)
            nb = self._retry_not_before.get(cache_key)
            if nb is not None:
                if mono < nb:
                    return True
                self._retry_not_before.pop(cache_key, None)
        return False

    def _get_category_index(self, sys_name: str, category: str) -> dict[str, list[Path]]:
        key = (sys_name, category)
        with self._lock:
            if key in self._local_index:
                return self._local_index[key]
        index: dict[str, list[Path]] = {}
        cat_dir = self.cache_dir / sys_name / category
        if cat_dir.is_dir():
            for png in sorted(cat_dir.glob("*.png")):
                if not _is_nonempty_file(png):
                    continue
                norm = normalize_title_key(png.stem)
                if not norm:
                    continue
                bucket = index.setdefault(norm, [])
                if "(USA" in png.stem or "(World" in png.stem:
                    bucket.insert(0, png)
                else:
                    bucket.append(png)
        with self._lock:
            self._local_index[key] = index
        return index

    def _register_downloaded_file(self, sys_name: str, category: str, dest: Path) -> None:
        key = (sys_name, category)
        norm = normalize_title_key(dest.stem)
        if not norm:
            return
        with self._lock:
            idx = self._local_index.get(key)
            if idx is not None:
                bucket = idx.setdefault(norm, [])
                if dest not in bucket:
                    if "(USA" in dest.stem or "(World" in dest.stem:
                        bucket.insert(0, dest)
                    else:
                        bucket.append(dest)

    def set_core_info(self, core_name: str, info_path: Path | None) -> None:
        key = core_name.lower()
        with self._lock:
            if info_path is None:
                self._core_info_paths.pop(key, None)
            else:
                self._core_info_paths[key] = info_path

    def _resolve_info_path(self, core_name: str, info_path: Path | None) -> Path | None:
        if info_path is not None:
            return info_path
        with self._lock:
            return self._core_info_paths.get(core_name.lower())

    def get_artwork_path(
        self,
        core_name: str,
        rom_path: Path,
        category: str = "Named_Boxarts",
        info_path: Path | None = None,
    ) -> Path | None:
        override_dirs = (category, "boxart", "media") if category == "Named_Boxarts" else (category,)
        for sub in override_dirs:
            local_override = rom_path.parent / sub / f"{rom_path.stem}.png"
            if _is_nonempty_file(local_override):
                return local_override
        candidates = resolve_system_candidates(core_name, rom_path, self._resolve_info_path(core_name, info_path))
        if not candidates:
            return None
        clean_stem = sanitize_libretro_name(rom_path.stem)
        norm_target = normalize_title_key(clean_stem)
        for sys_name in candidates:
            local_path = self.cache_dir / sys_name / category / f"{clean_stem}.png"
            if _is_nonempty_file(local_path):
                return local_path
        fallback_local: Path | None = None
        if norm_target:
            for sys_name in candidates:
                cat_idx = self._get_category_index(sys_name, category)
                bucket = cat_idx.get(norm_target)
                if not bucket:
                    tkey = _token_sort_key(norm_target)
                    if tkey:
                        bucket = [fp for k, fps in cat_idx.items() if _token_sort_key(k) == tkey for fp in fps]
                for candidate in bucket or ():
                    if not _is_nonempty_file(candidate):
                        continue
                    if _regions_compatible(clean_stem, candidate.stem):
                        return candidate
                    if fallback_local is None:
                        fallback_local = candidate
        if self.online_enabled and clean_stem:
            self._enqueue_fetch(candidates[0], category, clean_stem)
        return fallback_local

    def _load_disk_index(self, sys_name: str, category: str) -> dict[str, list[str]] | None:
        key = (sys_name, category)
        with self._lock:
            if key in self._remote_index:
                return self._remote_index[key]
            if key in self._disk_index_checked:
                return None
            self._disk_index_checked.add(key)
        idx_file = self.cache_dir / sys_name / f"{category}.index.json"
        if not _is_nonempty_file(idx_file):
            return None
        try:
            payload = json.loads(idx_file.read_text(encoding="utf-8"))
            if (time.time() - float(payload.get("fetched_at", 0))) >= INDEX_TTL_SECONDS:
                return None
            stems = payload.get("stems", [])
            if not isinstance(stems, list) or not stems:
                return None
            bucket_map: dict[str, list[str]] = {}
            for st in stems:
                nk = normalize_title_key(st)
                if nk:
                    bucket_map.setdefault(nk, []).append(st)
            with self._lock:
                self._remote_index[key] = bucket_map
            return bucket_map
        except Exception:
            return None

    def _enqueue_fetch(self, sys_name: str, category: str, clean_stem: str) -> None:
        task = (sys_name, category, clean_stem)
        cands = _stem_candidates(clean_stem)
        if not cands:
            return
        ridx = self._load_disk_index(sys_name, category)
        nm_key = f"__nomatch__/{sys_name}/{category}/{clean_stem}"
        now = time.time()
        mono = time.monotonic()
        with self._lock:
            nm_ts = self._missing_cache.get(nm_key)
            if nm_ts is not None:
                if (now - nm_ts) < MISSING_TTL_SECONDS:
                    return
                self._missing_cache.pop(nm_key, None)
            if ridx is not None:
                norm_hits = _lookup_index_hits(ridx, clean_stem)
                check_cands = _rank_index_candidates(clean_stem, norm_hits, 3) if norm_hits else [clean_stem]
            else:
                check_cands = cands
            has_pending = False
            for cand in check_cands:
                if _is_nonempty_file(self.cache_dir / sys_name / category / f"{cand}.png"):
                    return
                ck = f"{sys_name}/{category}/{cand}.png"
                ts = self._missing_cache.get(ck)
                if ts is not None:
                    if (now - ts) < MISSING_TTL_SECONDS:
                        continue
                    self._missing_cache.pop(ck, None)
                nb = self._retry_not_before.get(ck)
                if nb is not None:
                    if mono < nb:
                        continue
                    self._retry_not_before.pop(ck, None)
                has_pending = True
                break
            if not has_pending or task in self._in_flight:
                return
            self._in_flight.add(task)
        self._queue.put(task)

    def _build_url(self, sys_name: str, category: str, clean_stem: str) -> str:
        enc_sys = urllib.parse.quote(sys_name, safe="")
        enc_cat = urllib.parse.quote(category, safe="")
        enc_file = urllib.parse.quote(f"{clean_stem}.png", safe="")
        return f"{PRIMARY_BASE_URL}/{enc_sys}/{enc_cat}/{enc_file}"

    def _close_conn(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None
            self._conn_host = None

    @staticmethod
    def _parse_retry_after(raw: str | None) -> float | None:
        if not raw:
            return None
        val = raw.strip()
        try:
            return max(0.0, min(float(val), 3600.0))
        except ValueError:
            pass
        try:
            dt = email.utils.parsedate_to_datetime(val)
            return max(0.0, min(dt.timestamp() - time.time(), 3600.0))
        except Exception:
            return None

    def _fetch_index_html(self, url: str) -> tuple[bytes | None, int, float | None]:
        cur = url
        headers = {"User-Agent": USER_AGENT, "Accept": "text/html,*/*;q=0.5", "Connection": "keep-alive"}
        for _ in range(4):
            parts = urllib.parse.urlsplit(cur)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                return None, 422, None
            path = parts.path or "/"
            host_key = (parts.scheme, parts.netloc)
            resp = None
            for attempt in range(2):
                try:
                    if self._conn is None or self._conn_host != host_key:
                        self._close_conn()
                        cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
                        self._conn = cls(parts.netloc, timeout=12.0)
                        self._conn_host = host_key
                    self._conn.request("GET", path, headers=headers)
                    resp = self._conn.getresponse()
                    break
                except (http.client.RemoteDisconnected, http.client.BadStatusLine, ConnectionResetError, BrokenPipeError) as exc:
                    self._close_conn()
                    if attempt == 1:
                        print(f"[artwork] IDX-ERR: {type(exc).__name__}: {exc} ({cur})", flush=True)
                        return None, 0, None
                except Exception as exc:
                    self._close_conn()
                    print(f"[artwork] IDX-ERR: {type(exc).__name__}: {exc} ({cur})", flush=True)
                    return None, 0, None
            if resp is None:
                return None, 0, None
            status = resp.status
            retry_after = self._parse_retry_after(resp.getheader("Retry-After"))
            if status in (301, 302, 303, 307, 308):
                loc = resp.getheader("Location")
                self._close_conn()
                if not loc:
                    return None, status, retry_after
                cur = urllib.parse.urljoin(cur, loc)
                continue
            if status != 200:
                self._close_conn()
                return None, status, retry_after
            try:
                data = resp.read(MAX_INDEX_BYTES + 1)
            except Exception as exc:
                self._close_conn()
                print(f"[artwork] IDX-READ-ERR: {type(exc).__name__}: {exc} ({cur})", flush=True)
                return None, 0, None
            if resp.will_close:
                self._close_conn()
            if len(data) > MAX_INDEX_BYTES:
                self._close_conn()
                return None, 422, None
            return data, status, None
        return None, 310, None

    def _get_remote_index(self, sys_name: str, category: str) -> dict[str, list[str]] | None:
        key = (sys_name, category)
        with self._lock:
            cached = self._remote_index.get(key)
            if cached is not None:
                return cached
            nb = self._index_retry_not_before.get(key)
            if nb is not None and time.monotonic() < nb:
                return None
        idx_file = self.cache_dir / sys_name / f"{category}.index.json"
        now = time.time()
        if _is_nonempty_file(idx_file):
            try:
                payload = json.loads(idx_file.read_text(encoding="utf-8"))
                if (now - float(payload.get("fetched_at", 0))) < INDEX_TTL_SECONDS:
                    stems = payload.get("stems", [])
                    if isinstance(stems, list) and stems:
                        bucket_map: dict[str, list[str]] = {}
                        for st in stems:
                            nk = normalize_title_key(st)
                            if nk:
                                bucket_map.setdefault(nk, []).append(st)
                        with self._lock:
                            self._remote_index[key] = bucket_map
                        return bucket_map
            except Exception:
                pass
        enc_sys = urllib.parse.quote(sys_name, safe="")
        enc_cat = urllib.parse.quote(category, safe="")
        raw_html, status, retry_after = self._fetch_index_html(f"{PRIMARY_BASE_URL}/{enc_sys}/{enc_cat}/")
        mono = time.monotonic()
        if raw_html is None:
            if status in (429, 503):
                self._consecutive_429 += 1
                backoff = retry_after if retry_after is not None else min(300.0, 5.0 * (2 ** min(self._consecutive_429 - 1, 6)))
                self._global_pause_until = mono + backoff
                cd = max(backoff, 60.0)
            elif status in (404, 410):
                cd = MISSING_TTL_SECONDS
            elif status in (403, 422):
                cd = TEMP_ERROR_TTL_SECONDS
            else:
                cd = 300.0
            with self._lock:
                self._index_retry_not_before[key] = mono + cd
            print(f"[artwork] INDEX-FAIL ({status}, retry in {cd:.0f}s): {sys_name}/{category}", flush=True)
            return None
        text = raw_html.decode("utf-8", errors="replace")
        seen: set[str] = set()
        stems_out: list[str] = []
        for href in _HREF_PNG_RE.findall(text):
            name = urllib.parse.unquote(html.unescape(href))
            if "/" in name or "\\" in name or not name.lower().endswith(".png"):
                continue
            stem = name[:-4]
            if stem and stem not in seen:
                seen.add(stem)
                stems_out.append(stem)
        if not stems_out:
            with self._lock:
                self._index_retry_not_before[key] = mono + TEMP_ERROR_TTL_SECONDS
            return None
        bucket_map = {}
        for st in stems_out:
            nk = normalize_title_key(st)
            if nk:
                bucket_map.setdefault(nk, []).append(st)
        try:
            idx_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = idx_file.with_suffix(".index.tmp")
            tmp.write_text(json.dumps({"fetched_at": now, "stems": stems_out}), encoding="utf-8")
            tmp.replace(idx_file)
        except Exception:
            pass
        with self._lock:
            self._remote_index[key] = bucket_map
        print(f"[artwork] INDEX ({len(stems_out)} files): {sys_name}/{category}", flush=True)
        return bucket_map

    def _fetch_png_bytes(self, url: str) -> tuple[bytes | None, int, float | None]:
        cur = url
        headers = {"User-Agent": USER_AGENT, "Accept": "image/png,image/*;q=0.8", "Connection": "keep-alive"}
        for _ in range(4):
            parts = urllib.parse.urlsplit(cur)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                return None, 422, None
            path = parts.path or "/"
            if parts.query:
                path = f"{path}?{parts.query}"
            host_key = (parts.scheme, parts.netloc)
            resp = None
            for attempt in range(2):
                try:
                    if self._conn is None or self._conn_host != host_key:
                        self._close_conn()
                        cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
                        self._conn = cls(parts.netloc, timeout=8.0)
                        self._conn_host = host_key
                    self._conn.request("GET", path, headers=headers)
                    resp = self._conn.getresponse()
                    break
                except (http.client.RemoteDisconnected, http.client.BadStatusLine, ConnectionResetError, BrokenPipeError) as exc:
                    self._close_conn()
                    if attempt == 1:
                        print(f"[artwork] CONN-ERR: {type(exc).__name__}: {exc} ({cur})", flush=True)
                        return None, 0, None
                except Exception as exc:
                    self._close_conn()
                    print(f"[artwork] REQ-ERR: {type(exc).__name__}: {exc} ({cur})", flush=True)
                    return None, 0, None
            if resp is None:
                return None, 0, None
            status = resp.status
            retry_after = self._parse_retry_after(resp.getheader("Retry-After"))
            if status in (301, 302, 303, 307, 308):
                loc = resp.getheader("Location")
                self._close_conn()
                if not loc:
                    return None, status, retry_after
                cur = urllib.parse.urljoin(cur, loc)
                continue
            if status != 200:
                try:
                    resp.read(4096)
                except Exception:
                    pass
                self._close_conn()
                return None, status, retry_after
            try:
                data = resp.read(MAX_PNG_BYTES + 1)
            except Exception as exc:
                self._close_conn()
                print(f"[artwork] READ-ERR: {type(exc).__name__}: {exc} ({cur})", flush=True)
                return None, 0, None
            if resp.will_close:
                self._close_conn()
            if len(data) > MAX_PNG_BYTES or not (data.startswith(PNG_MAGIC) and data.rstrip(b"\x00").endswith(PNG_END_MARKER)):
                self._close_conn()
                return None, 422, None
            return data, status, None
        return None, 310, None

    def _download_worker(self) -> None:
        dirty_missing = 0
        last_flush = time.monotonic()
        try:
            while not self._stop_event.is_set():
                pause_rem = self._global_pause_until - time.monotonic()
                if pause_rem > 0:
                    if self._stop_event.wait(min(pause_rem, 1.0)):
                        break
                    continue
                try:
                    task = self._queue.get(timeout=0.5)
                except queue.Empty:
                    if dirty_missing:
                        self._save_missing_cache()
                        dirty_missing = 0
                        last_flush = time.monotonic()
                    continue

                if task is None:
                    self._queue.task_done()
                    break

                sys_name, category, clean_stem = task
                nm_key = f"__nomatch__/{sys_name}/{category}/{clean_stem}"
                try:
                    ridx = self._get_remote_index(sys_name, category)
                    if ridx is not None:
                        norm_hits = _lookup_index_hits(ridx, clean_stem)
                        if not norm_hits:
                            with self._lock:
                                self._missing_cache[nm_key] = time.time()
                            dirty_missing += 1
                            print(f"[artwork] NO-MATCH (index, 14d): {sys_name}/{category}/{clean_stem}", flush=True)
                            if dirty_missing >= MISSING_FLUSH_COUNT or (time.monotonic() - last_flush) >= MISSING_FLUSH_SECONDS:
                                self._save_missing_cache()
                                dirty_missing = 0
                                last_flush = time.monotonic()
                            continue
                        stem_list = _rank_index_candidates(clean_stem, norm_hits, 3)
                    else:
                        stem_list = _stem_candidates(clean_stem)
                    for idx_c, cand_stem in enumerate(stem_list):
                        if self._stop_event.is_set() or self._global_pause_until > time.monotonic():
                            break
                        cache_key = f"{sys_name}/{category}/{cand_stem}.png"
                        dest = self.cache_dir / sys_name / category / f"{cand_stem}.png"
                        if _is_nonempty_file(dest):
                            break
                        if self._is_known_missing(cache_key):
                            continue
                        url = self._build_url(sys_name, category, cand_stem)
                        png_data, status, retry_after = self._fetch_png_bytes(url)
                        now = time.time()
                        mono = time.monotonic()
                        delay = REQUEST_DELAY_SECONDS
                        stop_cands = False
                        if png_data is not None:
                            self._consecutive_429 = 0
                            with self._lock:
                                self._fail_counts.pop(cache_key, None)
                                self._retry_not_before.pop(cache_key, None)
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            tmp_dest = dest.with_suffix(".png.tmp")
                            tmp_dest.write_bytes(png_data)
                            tmp_dest.replace(dest)
                            self._register_downloaded_file(sys_name, category, dest)
                            print(f"[artwork] OK ({status}, {len(png_data)}B): {cache_key}", flush=True)
                            if self.on_downloaded is not None:
                                try:
                                    self.on_downloaded(dest)
                                except Exception:
                                    pass
                            stop_cands = True
                        elif status in (404, 410) and not self._stop_event.is_set():
                            self._consecutive_429 = 0
                            with self._lock:
                                self._fail_counts.pop(cache_key, None)
                                self._retry_not_before.pop(cache_key, None)
                                self._missing_cache[cache_key] = now
                            print(f"[artwork] MISS ({status}, 14d): {cache_key}", flush=True)
                            dirty_missing += 1
                        elif status in (422, 403) and not self._stop_event.is_set():
                            exp_ts = now - (MISSING_TTL_SECONDS - TEMP_ERROR_TTL_SECONDS)
                            with self._lock:
                                self._missing_cache[cache_key] = exp_ts
                            print(f"[artwork] BAD ({status}, 24h): {cache_key}", flush=True)
                            dirty_missing += 1
                        elif status in (429, 503) and not self._stop_event.is_set():
                            self._consecutive_429 += 1
                            backoff = retry_after if retry_after is not None else min(300.0, 5.0 * (2 ** min(self._consecutive_429 - 1, 6)))
                            if self._consecutive_429 >= 5:
                                backoff = max(backoff, 600.0)
                            self._global_pause_until = mono + backoff
                            with self._lock:
                                self._retry_not_before[cache_key] = mono + max(backoff, 60.0)
                            print(f"[artwork] BACKOFF ({status}, {backoff:.0f}s): {cache_key}", flush=True)
                            delay = 0.0
                            stop_cands = True
                        elif not self._stop_event.is_set():
                            with self._lock:
                                cnt = self._fail_counts.get(cache_key, 0) + 1
                                self._fail_counts[cache_key] = cnt
                                self._retry_not_before[cache_key] = mono + min(3600.0, 30.0 * (2 ** min(cnt - 1, 7)))
                            print(f"[artwork] ERR ({status}, retry #{cnt}): {cache_key}", flush=True)
                            stop_cands = True

                        if dirty_missing >= MISSING_FLUSH_COUNT or (dirty_missing and (time.monotonic() - last_flush) >= MISSING_FLUSH_SECONDS):
                            self._save_missing_cache()
                            dirty_missing = 0
                            last_flush = time.monotonic()

                        if delay > 0 and not self._stop_event.is_set() and (not stop_cands or idx_c == len(stem_list) - 1):
                            self._stop_event.wait(delay)
                        if stop_cands:
                            break
                    if not self._stop_event.is_set() and self._global_pause_until <= time.monotonic():
                        self._stop_event.wait(REQUEST_DELAY_SECONDS)
                finally:
                    with self._lock:
                        self._in_flight.discard(task)
                    self._queue.task_done()
        finally:
            self._close_conn()
            if dirty_missing:
                self._save_missing_cache()
