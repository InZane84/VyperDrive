# SPDX-FileCopyrightText: 2026 <InZane>
# SPDX-License-Identifier: GPL-2.0-only
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; version 2 of the License.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License along
# with this program; if not, write to the Free Software Foundation, Inc.,
# 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.


import io
import json
import re
import subprocess
import threading
import zipfile
from pathlib import Path

from imgui_bundle import hello_imgui, imgui

BUILDBOT_URL = "https://buildbot.libretro.com/nightly/linux/x86_64/latest/"
CONFIG_PATH = Path.home() / ".config" / "vyperdrive" / "core_downloader.json"


def _fetch_bytes(url: str, timeout: int = 30) -> bytes:
    """Fetch raw bytes via curl so SOCKS5/HTTP proxy env vars work natively."""
    try:
        res = subprocess.run(
            [
                "curl",
                "-fsSL",
                "--max-time",
                str(timeout),
                "-A",
                "VyperDrive-CoreDownloader/1.0",
                url,
            ],
            capture_output=True,
            check=True,
        )
        return res.stdout
    except subprocess.CalledProcessError as e:
        stderr = e.stderr.decode("utf-8", errors="ignore").strip()
        raise RuntimeError(stderr or f"curl exited with status {e.returncode}") from e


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
                    r'href=["\'](?:[^"\']*/)?([A-Za-z0-9_.\-]+_libretro\.so)\.zip["\']',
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

                # Unzip completely in memory before writing extracted .so to disk
                dest_dir.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
                    for member in zf.infolist():
                        if member.is_dir():
                            continue
                        target_file = dest_dir / Path(member.filename).name
                        extracted_bytes = zf.read(member.filename)
                        target_file.write_bytes(extracted_bytes)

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
            "##core_dir", "Enter destination folder for .so cores...", self.core_dir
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
                display_name = so_name.removesuffix("_libretro.so")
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
