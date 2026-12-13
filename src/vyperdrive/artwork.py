from __future__ import annotations

import json
import os
import re
import socket
import threading
import urllib.parse
import urllib.request
from pathlib import Path

import socks

proxy_url = os.environ.get("ALL_PROXY") or os.environ.get("all_proxy")
if proxy_url and proxy_url.startswith("socks5"):
    try:
        import socks

        parsed = urllib.parse.urlparse(proxy_url)
        socks.set_default_proxy(
            socks.SOCKS5,
            parsed.hostname or "127.0.0.1",
            parsed.port or 1080,
            rdns=(parsed.scheme == "socks5h"),
            username=parsed.username,
            password=parsed.password,
        )
        socket.socket = socks.socksocket
        # Bypass local DNS so socks5h:// resolves hostnames remotely via the proxy
        if parsed.scheme == "socks5h":

            def _socks_getaddrinfo(host, port, *args, **kwargs):
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (host, port))]

            socket.getaddrinfo = _socks_getaddrinfo

        urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))
    except ImportError:
        pass

DEFAULT_THUMBNAIL_BASE_URL = "https://github.com/libretro-thumbnails"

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
    "flycast": "Sega - Dreamcast",
    "mednafen_saturn": "Sega - Saturn",
    "yabause": "Sega - Saturn",
    "kronos": "Sega - Saturn",
    "fbneo": "FBNeo - Arcade Games",
}

ART_CATEGORIES = ("Named_Boxarts", "Named_Titles", "Named_Snaps")


def resolve_system_name(core_name: str, rom_path: Path | None = None) -> str | None:
    low = core_name.lower()
    for key, sys_name in CORE_TO_LIBRETRO_SYSTEM.items():
        if key in low:
            return sys_name
    if rom_path is not None:
        ext = rom_path.suffix.lower()
        if ext in (".nds", ".dsi"):
            return "Nintendo - Nintendo DS"
        if ext in (".z64", ".n64", ".v64"):
            return "Nintendo - Nintendo 64"
        if ext in (".md", ".gen", ".smd"):
            return "Sega - Mega Drive - Genesis"
        if ext in (".sms", ".sg"):
            return "Sega - Master System - Mark III"
        if ext in (".sfc", ".smc"):
            return "Nintendo - Super Nintendo Entertainment System"
        if ext in (".nes", ".fds"):
            return "Nintendo - Nintendo Entertainment System"
        if ext == ".gba":
            return "Nintendo - Game Boy Advance"
        if ext in (".gb", ".gbc"):
            return "Nintendo - Game Boy"
        if ext in (".cdi", ".gdi"):
            return "Sega - Dreamcast"
        if ext in (".cue", ".chd", ".pbp"):
            return "Sony - PlayStation"
        if ext in (".iso", ".cso", ".zso"):
            return "Sony - PlayStation 2"
    return None


def system_to_github_repo(sys_name: str) -> str:
    """Converts 'Sega - Mega Drive - Genesis' -> 'Sega_-_Mega_Drive_-_Genesis'."""
    return sys_name.replace(" ", "_").replace("&", "_")


def sanitize_libretro_name(stem: str) -> str:
    """Replaces characters forbidden by libretro-thumbnails with underscores."""
    stem = re.sub(r"\s*\(Track\s*\d+\)", "", stem, flags=re.IGNORECASE).strip()
    for ch in "&*/:`<>?\\|":
        stem = stem.replace(ch, "_")
    return stem


def normalize_title_key(stem: str) -> str:
    """Strips parenthetical/bracketed tags like (USA), (Rev 1), [!], and punctuation for fuzzy matching."""
    base = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", stem)
    return re.sub(r"[^a-z0-9]+", "", base.lower())


class ArtworkManager:
    def __init__(
        self,
        cache_dir: Path | None = None,
        base_url: str = DEFAULT_THUMBNAIL_BASE_URL,
    ) -> None:
        self.cache_dir = cache_dir or (
            Path.home() / ".local" / "share" / "vyperdrive" / "thumbnails"
        )
        self.base_url = base_url.rstrip("/")
        self._in_flight: set[str] = set()
        self._missing: set[str] = set()
        self._unknown_logged: set[tuple[str, str]] = set()
        # sys_name -> {category: {normalized_base_title: exact_repo_stem}}
        self._tree_index: dict[str, dict[str, dict[str, str]]] = {}
        self._tree_fetched: set[str] = set()
        self._lock = threading.Lock()

    def _build_url(self, sys_name: str, category: str, exact_stem: str) -> str:
        encoded_file = urllib.parse.quote(f"{exact_stem}.png", safe="()")
        if "https://github.com" in self.base_url:
            repo = system_to_github_repo(sys_name)
            host = "raw." + "githubusercontent.com"
            url = f"https://{host}/libretro-thumbnails/{repo}/HEAD/{category}/{encoded_file}"
        else:
            url = f"{self.base_url}/{urllib.parse.quote(sys_name, safe='()')}/{category}/{encoded_file}"
        print(f"[Artwork] Built URL: {url}")
        return url

    def get_artwork_path(
        self,
        core_name: str,
        rom_path: Path,
        category: str = "Named_Boxarts",
        auto_download: bool = True,
    ) -> Path | None:
        sys_name = resolve_system_name(core_name, rom_path)
        if not sys_name:
            return None
        clean_stem = sanitize_libretro_name(rom_path.stem)
        local_path = self.cache_dir / sys_name / category / f"{clean_stem}.png"
        if local_path.exists():
            return local_path

        # Also check local ROM folder overrides (e.g., <rom_dir>/boxart/<stem>.png)
        for sub in ("boxart", "media", "Named_Boxarts"):
            local_override = rom_path.parent / sub / f"{rom_path.stem}.png"
            if local_override.exists():
                return local_override

        key = f"{sys_name}/{category}/{clean_stem}"
        with self._lock:
            if not auto_download or key in self._in_flight or key in self._missing:
                return None
            self._in_flight.add(key)

        threading.Thread(
            target=self._download_worker,
            args=(key, sys_name, category, clean_stem, local_path),
            daemon=True,
        ).start()
        return None

    def _try_fetch_png(self, url: str, dest: Path, _depth: int = 0) -> bool:
        if _depth > 3:
            return False
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "VyperDrive/0.5"})
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                if resp.status == 200:
                    data = resp.read()
                    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                        # Handle Git symlinks (e.g. b"Ghouls'n Ghosts (Japan, USA) (En).png")
                        if len(data) < 300 and b"\n" not in data:
                            target = data.decode("utf-8", errors="ignore").strip()
                            if target.endswith(".png"):
                                base_dir = url.rsplit("/", 1)[0]
                                encoded_target = urllib.parse.quote(target, safe="()/")
                                next_url = f"{base_dir}/{encoded_target}"
                                print(f"[Artwork] Following symlink -> {target}")
                                return self._try_fetch_png(next_url, dest, _depth + 1)
                        print(f"[Artwork] Invalid PNG payload ({len(data)} bytes) from {url}")
                        return False

                    dest.parent.mkdir(parents=True, exist_ok=True)
                    tmp = dest.with_suffix(".tmp")
                    tmp.write_bytes(data)
                    tmp.replace(dest)
                    print(f"[Artwork] Saved: {dest.name} ({len(data)} bytes)")
                    return True
        except Exception as exc:
            print(f"[Artwork] Failed {url} -> {exc}")
        return False

    def _ensure_tree_index(self, sys_name: str) -> dict[str, dict[str, str]]:
        with self._lock:
            if sys_name in self._tree_fetched:
                return self._tree_index.get(sys_name, {})

        repo = system_to_github_repo(sys_name)
        api_host = "api." + "github.com"
        tree_url = f"https://{api_host}/repos/libretro-thumbnails/{repo}/git/trees/HEAD?recursive=1"
        index: dict[str, dict[str, str]] = {cat: {} for cat in ART_CATEGORIES}
        try:
            req = urllib.request.Request(
                tree_url,
                headers={
                    "User-Agent": "VyperDrive/0.5",
                    "Accept": "application/vnd.github+json",
                },
            )
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                if resp.status == 200:
                    payload = json.loads(resp.read().decode("utf-8"))
                    for item in payload.get("tree", []):
                        path_str: str = item.get("path", "")
                        if not path_str.endswith(".png") or "/" not in path_str:
                            continue
                        cat, fname = path_str.split("/", 1)
                        if cat in index:
                            repo_stem = fname[:-4]
                            norm = normalize_title_key(repo_stem)
                            # Prefer (USA) / (World) variants when multiple regions exist
                            if (
                                norm not in index[cat]
                                or "(USA" in repo_stem
                                or "(World" in repo_stem
                            ):
                                index[cat][norm] = repo_stem
        except Exception:
            pass

        with self._lock:
            self._tree_index[sys_name] = index
            self._tree_fetched.add(sys_name)
        return index

    def _download_worker(
        self, key: str, sys_name: str, category: str, clean_stem: str, dest: Path
    ) -> None:
        try:
            # 1. Direct exact match against https://githubusercontent.com
            exact_url = self._build_url(sys_name, category, clean_stem)
            if self._try_fetch_png(exact_url, dest):
                return

            # 2. Fuzzy title match via GitHub Git Trees API (handles region/revision tag mismatches)
            tree = self._ensure_tree_index(sys_name)
            norm_target = normalize_title_key(clean_stem)
            matched_stem = tree.get(category, {}).get(norm_target)
            if matched_stem and matched_stem != clean_stem:
                fuzzy_url = self._build_url(sys_name, category, matched_stem)
                if self._try_fetch_png(fuzzy_url, dest):
                    return

            with self._lock:
                self._missing.add(key)
        finally:
            with self._lock:
                self._in_flight.discard(key)
