# SPDX-License-Identifier: MIT

import io
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import zipfile
from pathlib import Path, PurePosixPath

from imgui_bundle import hello_imgui, imgui

BUILDBOT_URL = "https://buildbot.libretro.com/nightly/windows/x86_64/latest/" if os.name == "nt" else "https://buildbot.libretro.com/nightly/linux/x86_64/latest/"
CONFIG_PATH = Path.home() / ".config" / "vyperdrive" / "core_downloader.json"
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_CORE_BYTES = 512 * 1024 * 1024
CORE_NAME = re.compile(r"[A-Za-z0-9_.-]+_libretro\.dll" if os.name == "nt" else r"[A-Za-z0-9_.-]+_libretro\.so")


def _fetch_bytes(url: str, timeout: int = 30) -> bytes:
    """Fetch raw bytes via curl so SOCKS5/HTTP proxy env vars work natively."""
    try:
        res = subprocess.run(
            [
                "curl",
                "-fsSL",
                "--proto", "=https",
                "--proto-redir", "=https",
                "--max-filesize", str(MAX_ARCHIVE_BYTES),
                "--max-time",
                str(timeout),
                "-A",
                "VyperDrive-CoreDownloader/1.0",
                url,
            ],
            capture_output=True,
            check=True,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0,
        )
        return res.stdout
    except subprocess.CalledProcessError as e:
        stderr = e.stderr.decode("utf-8", errors="ignore").strip()
        raise RuntimeError(stderr or f"curl exited with status {e.returncode}") from e


def _install_core_zip(zip_bytes: bytes, so_filename: str, dest_dir: Path) -> Path:
    """Install only the requested Linux x86-64 shared object, atomically.

    ZIP CRC and ELF header checks detect corruption and format mistakes, not
    malicious binaries. Authenticity still depends on the trusted HTTPS source.
    """
    if not CORE_NAME.fullmatch(so_filename):
        raise ValueError("Invalid core filename")
    if len(zip_bytes) > MAX_ARCHIVE_BYTES:
        raise ValueError("Core archive exceeds the configured size limit")

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        matches = [
            member for member in archive.infolist()
            if not member.is_dir() and PurePosixPath(member.filename).name == so_filename
        ]
        if len(matches) != 1:
            raise ValueError("Archive must contain exactly one copy of the requested core")
        member = matches[0]
        member_path = PurePosixPath(member.filename)
        if member_path.is_absolute() or ".." in member_path.parts or "\\" in member.filename:
            raise ValueError("Illegal core archive path")
        if stat.S_IFMT(member.external_attr >> 16) not in (0, stat.S_IFREG):
            raise ValueError("Requested core is not a regular file")
        if not 64 <= member.file_size <= MAX_CORE_BYTES:
            raise ValueError("Core file size is outside the allowed range")

        with archive.open(member) as core_file:
            header = core_file.read(4096 if os.name == "nt" else 64)
            if os.name == "nt":
                offset = int.from_bytes(header[60:64], "little") if len(header) >= 64 else -1
                valid = (header[:2] == b"MZ" and 64 <= offset <= len(header)-26 and header[offset:offset+4] == b"PE\0\0" and int.from_bytes(header[offset+4:offset+6], "little") == 0x8664 and int.from_bytes(header[offset+22:offset+24], "little") & 0x2000 and int.from_bytes(header[offset+24:offset+26], "little") == 0x20B)
                if not valid: raise ValueError("Expected x86-64 PE32+ DLL")
            elif (
                len(header) != 64
                or header[:6] != b"\x7fELF\x02\x01"
                or header[6] != 1
                or int.from_bytes(header[16:18], "little") != 3
                or int.from_bytes(header[18:20], "little") != 62
            ):
                raise ValueError("Expected a 64-bit little-endian x86-64 ELF shared object")
            dest_dir.mkdir(parents=True, exist_ok=True)
            target = dest_dir / so_filename
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="wb", dir=dest_dir, prefix=f".{so_filename}.", suffix=".tmp", delete=False
                ) as staged:
                    temporary = Path(staged.name)
                    staged.write(header)
                    # Reading to EOF validates the selected ZIP member's CRC.
                    shutil.copyfileobj(core_file, staged, length=1024 * 1024)
                    if staged.tell() != member.file_size:
                        raise ValueError("Extracted core size does not match ZIP metadata")
                    staged.flush()
                    os.fsync(staged.fileno())
                os.replace(temporary, target)
                return target
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)


class CoreDownloaderPanel:
    def __init__(self, default_core_dir: str | Path | None = None) -> None:
        self.core_dir: str = str(
            default_core_dir or (Path.home() / ".local" / "share" / "vyperdrive" / "cores")
        )
        self._load_config()

        self.available_cores: list[str] = []
        self.search_query: str = ""
        self.show_installed_only: bool = False
        self.status_msg: str = "Click 'Refresh List' to fetch cores from buildbot."
        self.is_fetching_list: bool = False
        self.downloading: set[str] = set()
        self._lock = threading.Lock()

        # Auto-fetch list on creation
        self.refresh_core_list()

    def _load_config(self) -> None:
        if CONFIG_PATH.exists():
            try:
                data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                if data.get("core_dir"):
                    self.core_dir = data["core_dir"]
            except Exception:
                pass

    def _save_config(self) -> None:
        cleaned = self.core_dir.strip()
        if not cleaned:
            self.status_msg = "Please enter a valid core directory path first."
            return
        self.core_dir = cleaned
        try:
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            CONFIG_PATH.write_text(
                json.dumps({"core_dir": self.core_dir}, indent=2),
                encoding="utf-8",
            )
            self.status_msg = f"Saved core directory: {self.core_dir}"
        except Exception as e:
            self.status_msg = f"Failed to save config: {e}"

    def refresh_core_list(self) -> None:
        if self.is_fetching_list:
            return
        self.is_fetching_list = True
        self.status_msg = "Fetching core index from buildbot..."

        def _worker() -> None:
            try:
                html = _fetch_bytes(BUILDBOT_URL, timeout=15).decode("utf-8", errors="ignore")

                # Parse all *_libretro.so.zip links from the h5ai directory index
                matches = re.findall(
                    r'href=["\'](?:[^"\']*/)?([A-Za-z0-9_.\-]+_libretro\.dll)\.zip["\']',
                    html,
                )
                cores = sorted(set(matches), key=str.lower)

                with self._lock:
                    self.available_cores = cores
                    self.status_msg = f"Found {len(cores)} cores on buildbot."
            except Exception as e:
                with self._lock:
                    self.status_msg = f"Error fetching list: {e}"
            finally:
                with self._lock:
                    self.is_fetching_list = False

        threading.Thread(target=_worker, daemon=True).start()

    def download_and_extract(self, so_filename: str) -> None:
        if not CORE_NAME.fullmatch(so_filename):
            self.status_msg = "Invalid core filename."
            return
        cleaned_dir = self.core_dir.strip()
        if not cleaned_dir:
            self.status_msg = "Set and save a Core Directory before downloading."
            return

        with self._lock:
            if so_filename in self.downloading:
                return
            self.downloading.add(so_filename)
            self.status_msg = f"Downloading {so_filename}.zip..."

        dest_dir = Path(cleaned_dir).expanduser()

        def _worker() -> None:
            url = f"{BUILDBOT_URL}{so_filename}.zip"
            try:
                zip_bytes = _fetch_bytes(url, timeout=60)

                _install_core_zip(zip_bytes, so_filename, dest_dir)

                with self._lock:
                    self.status_msg = f"Installed {so_filename} -> {dest_dir}"
            except Exception as e:
                with self._lock:
                    self.status_msg = f"Failed {so_filename}: {e}"
            finally:
                with self._lock:
                    self.downloading.discard(so_filename)

        threading.Thread(target=_worker, daemon=True).start()

    def draw(self) -> None:
        # --- Config Section: Destination Directory ---
        imgui.separator_text("Core Directory Config")
        imgui.set_next_item_width(-130)
        changed, new_dir = imgui.input_text_with_hint(
            "##core_dir", "Enter destination folder for .dll cores...", self.core_dir
        )
        if changed:
            self.core_dir = new_dir

        imgui.same_line()
        if imgui.button("Save Path", imgui.ImVec2(120, 0)):
            self._save_config()

        # --- Filter & Refresh Controls ---
        imgui.separator_text("Libretro Buildbot Cores")
        imgui.set_next_item_width(240)
        _, self.search_query = imgui.input_text_with_hint(
            "##filter", "Filter cores (e.g. mesen, flycast)...", self.search_query
        )
        imgui.same_line()
        _, self.show_installed_only = imgui.checkbox("Installed only", self.show_installed_only)
        imgui.same_line()
        imgui.begin_disabled(self.is_fetching_list)
        if imgui.button("Refresh List"):
            self.refresh_core_list()
        imgui.end_disabled()

        # Status bar
        imgui.text_wrapped(self.status_msg)
        imgui.spacing()

        # --- Scrollable Core Table ---
        cleaned_dir = self.core_dir.strip()
        has_valid_dir = bool(cleaned_dir)
        dest_dir = Path(cleaned_dir).expanduser() if has_valid_dir else None
        query = self.search_query.strip().lower()

        with self._lock:
            cores_snapshot = list(self.available_cores)
            downloading_snapshot = set(self.downloading)

        table_flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.sizing_stretch_prop
        )

        if imgui.begin_table("cores_table", 3, table_flags, imgui.ImVec2(0, 0)):
            imgui.table_setup_column("Core Name", imgui.TableColumnFlags_.width_stretch)
            imgui.table_setup_column("Status", imgui.TableColumnFlags_.width_fixed, 100)
            imgui.table_setup_column("Action", imgui.TableColumnFlags_.width_fixed, 110)
            imgui.table_headers_row()

            for so_name in cores_snapshot:
                display_name = so_name.removesuffix("_libretro.dll")
                if query and query not in display_name.lower() and query not in so_name.lower():
                    continue

                is_installed = bool(dest_dir and (dest_dir / so_name).exists())
                if self.show_installed_only and not is_installed:
                    continue

                is_busy = so_name in downloading_snapshot

                imgui.table_next_row()
                imgui.table_set_column_index(0)
                imgui.text(display_name)
                if imgui.is_item_hovered():
                    imgui.set_tooltip(so_name)

                imgui.table_set_column_index(1)
                if is_busy:
                    imgui.text_colored(imgui.ImVec4(1.0, 0.8, 0.2, 1.0), "Downloading")
                elif is_installed:
                    imgui.text_colored(imgui.ImVec4(0.3, 0.9, 0.4, 1.0), "Installed")
                else:
                    imgui.text_disabled("Not installed")

                imgui.table_set_column_index(2)
                imgui.begin_disabled(is_busy or not has_valid_dir)
                btn_label = f"{'Update' if is_installed else 'Download'}##{so_name}"
                if imgui.button(btn_label, imgui.ImVec2(100, 0)):
                    self.download_and_extract(so_name)
                imgui.end_disabled()

            imgui.end_table()


def main() -> None:
    panel = CoreDownloaderPanel()

    def gui() -> None:
        panel.draw()

    hello_imgui.run(
        gui_function=gui,
        window_title="VyperDrive — Libretro Core Downloader",
        window_size=(760, 560),
    )


if __name__ == "__main__":
    main()
