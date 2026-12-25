# SPDX-License-Identifier: MIT
from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Callable

import sdl2
from imgui_bundle import imgui

STICK_DEADZONE = 11000


class GuideWheelOverlay:
    """PS / Guide button radial quick menu for Core actions and downward ROM browser drawer."""

    def __init__(
        self,
        *,
        on_reset: Callable[[], None],
        on_load_rom: Callable[[Path], None],
        on_load_core: Callable[[Path], None],
        get_rom_dir: Callable[[], Path],
        set_rom_dir: Callable[[Path], None],
        get_core_dir: Callable[[], Path],
        set_core_dir: Callable[[Path], None] | None = None,
        get_valid_exts: Callable[[], set[str]],
        set_paused: Callable[[bool], None],
        get_paused: Callable[[], bool],
    ) -> None:
        self.on_reset = on_reset
        self.on_load_rom = on_load_rom
        self.on_load_core = on_load_core
        self.get_rom_dir = get_rom_dir
        self.set_rom_dir = set_rom_dir
        self.get_core_dir = get_core_dir
        self.set_core_dir = set_core_dir
        self.get_valid_exts = get_valid_exts
        self.set_paused = set_paused
        self.get_paused = get_paused

        self.active: bool = False
        self._was_paused: bool = False
        self.mode: str = "root"  # "root" (Core/ROMs), "core" (Load Core/Reset Core)
        self.selected_idx: int = 0  # 0 = Top, 1 = Bottom

        self.drawer_kind: str | None = None
        self.drawer_entries: list[tuple[str, Path | None, str]] = []
        self.drawer_idx: int = 0
        self._anim_t: float = 0.0
        self._anim_target: float = 0.0

        self.ly: int = 0
        self._dpad_dir: int = 0
        self._nav_dir: int = 0
        self._nav_next_ts: float = 0.0
        self._page_size: int = 8
        self._marquee_idx: int = -1
        self._marquee_ts: float = 0.0

    def open(self) -> None:
        if self.active:
            return
        self._was_paused = bool(self.get_paused())
        self.set_paused(True)
        self.active = True
        self.mode = "root"
        self.selected_idx = 0
        self.drawer_kind = None
        self.drawer_entries = []
        self.drawer_idx = 0
        self._anim_t = 0.0
        self._anim_target = 0.0
        self.ly = 0
        self._dpad_dir = 0
        self._nav_dir = 0

    def close(self, *, restore_pause: bool = True) -> None:
        if not self.active:
            return
        self.active = False
        self.mode = "root"
        self.drawer_kind = None
        self.drawer_entries = []
        self._anim_t = 0.0
        self._anim_target = 0.0
        self.ly = 0
        self._nav_dir = 0
        if restore_pause:
            self.set_paused(self._was_paused)
        else:
            self.set_paused(False)

    def _populate_roms(self) -> None:
        rdir = Path(self.get_rom_dir())
        entries: list[tuple[str, Path | None, str]] = []
        if rdir.parent != rdir:
            entries.append(("up", rdir.parent, ".. (Parent Folder)"))
        valid_exts = self.get_valid_exts()
        if rdir.is_dir():
            dirs: list[Path] = []
            files: list[Path] = []
            for p in sorted(rdir.iterdir(), key=lambda x: x.name.lower()):
                if p.name.startswith("."):
                    continue
                if p.is_dir():
                    dirs.append(p)
                elif p.is_file():
                    ext = p.suffix.lower().lstrip(".")
                    if not valid_exts or ext in valid_exts or ext in {"zip", "7z"}:
                        files.append(p)
            for d in dirs:
                entries.append(("dir", d, f"[{d.name}]"))
            for f in files:
                entries.append(("rom", f, f.name))
        self.drawer_entries = entries
        self.drawer_idx = 0
        self._marquee_idx = 0
        self._marquee_ts = time.monotonic()

    def _populate_cores(self) -> None:
        cdir = Path(self.get_core_dir())
        entries: list[tuple[str, Path | None, str]] = []
        if cdir.parent != cdir:
            entries.append(("core_up", cdir.parent, ".. (Parent Folder)"))
        if cdir.is_dir():
            dirs: list[Path] = []
            files: list[Path] = []
            for p in sorted(cdir.iterdir(), key=lambda x: x.name.lower()):
                if p.name.startswith("."):
                    continue
                if p.is_dir():
                    dirs.append(p)
                elif p.is_file() and p.suffix.lower() in {".so", ".dll", ".dylib"}:
                    files.append(p)
            for d in dirs:
                entries.append(("core_dir", d, f"[{d.name}]"))
            for f in files:
                entries.append(("core", f, f.stem))
        self.drawer_entries = entries
        self.drawer_idx = 0
        self._marquee_idx = 0
        self._marquee_ts = time.monotonic()

    def _open_drawer(self, kind: str) -> None:
        self.drawer_kind = kind
        if kind == "roms":
            self._populate_roms()
        else:
            self._populate_cores()
        self._anim_target = 1.0
        self._nav_dir = 0

    def _close_drawer(self) -> None:
        if self.drawer_kind is not None:
            self._anim_target = 0.0
            self._nav_dir = 0

    def _move_nav(self, step: int) -> None:
        if self.drawer_kind is not None and self._anim_target > 0.5:
            if self.drawer_entries:
                self.drawer_idx = (self.drawer_idx + step) % len(self.drawer_entries)
        else:
            self.selected_idx = (self.selected_idx + step) % 2

    def _page_nav(self, direction: int) -> None:
        if self.drawer_kind is not None and self._anim_target > 0.5 and self.drawer_entries:
            jump = max(1, self._page_size)
            self.drawer_idx = max(0, min(len(self.drawer_entries) - 1, self.drawer_idx + direction * jump))

    def _step_stick_nav(self) -> None:
        if not self.active:
            return
        stick_nd = -1 if self.ly <= -STICK_DEADZONE else (1 if self.ly >= STICK_DEADZONE else 0)
        nd = self._dpad_dir if self._dpad_dir != 0 else stick_nd
        if nd == 0:
            self._nav_dir = 0
            return
        now = time.monotonic()
        if nd != self._nav_dir:
            self._nav_dir = nd
            self._move_nav(nd)
            self._nav_next_ts = now + 0.24
        elif now >= self._nav_next_ts:
            self._move_nav(nd)
            self._nav_next_ts = now + 0.045

    def _activate_current(self) -> None:
        if self.drawer_kind is not None and self._anim_target > 0.5:
            if not self.drawer_entries or not (0 <= self.drawer_idx < len(self.drawer_entries)):
                return
            kind, path, _ = self.drawer_entries[self.drawer_idx]
            if kind in ("up", "dir") and path is not None:
                self.set_rom_dir(path)
                self._populate_roms()
            elif kind in ("core_up", "core_dir") and path is not None:
                if callable(self.set_core_dir):
                    self.set_core_dir(path)
                self._populate_cores()
            elif kind == "rom" and path is not None:
                self.close(restore_pause=False)
                self.on_load_rom(path)
            elif kind == "core" and path is not None:
                self.close(restore_pause=False)
                self.on_load_core(path)
            return

        if self.mode == "root":
            if self.selected_idx == 0:
                self.mode = "core"
                self.selected_idx = 0
            else:
                self._open_drawer("roms")
        elif self.mode == "core":
            if self.selected_idx == 0:
                self._open_drawer("cores")
            else:
                self.close(restore_pause=False)
                self.on_reset()

    def _back_action(self) -> None:
        if self.drawer_kind is not None and self._anim_target > 0.5:
            self._close_drawer()
            return
        if self.mode != "root":
            self.mode = "root"
            self.selected_idx = 0
            return
        self.close(restore_pause=True)

    def handle_button_event(self, button: int, pressed: bool, *, blocked: bool = False) -> bool:
        if button == sdl2.SDL_CONTROLLER_BUTTON_GUIDE:
            if pressed and not blocked:
                if self.active:
                    self.close(restore_pause=True)
                else:
                    self.open()
            return True

        if not self.active:
            return False

        if button == sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP:
            if pressed:
                self._dpad_dir = -1
                self._step_stick_nav()
            elif self._dpad_dir == -1:
                self._dpad_dir = 0
        elif button == sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN:
            if pressed:
                self._dpad_dir = 1
                self._step_stick_nav()
            elif self._dpad_dir == 1:
                self._dpad_dir = 0
        elif pressed:
            if button == sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER:
                self._page_nav(-1)
            elif button == sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER:
                self._page_nav(1)
            elif button == sdl2.SDL_CONTROLLER_BUTTON_A:
                self._activate_current()
            elif button in (sdl2.SDL_CONTROLLER_BUTTON_B, sdl2.SDL_CONTROLLER_BUTTON_BACK):
                self._back_action()
        return True

    def handle_axis_event(self, axis: int, val: int) -> bool:
        if not self.active:
            return False
        if axis in (sdl2.SDL_CONTROLLER_AXIS_LEFTY, sdl2.SDL_CONTROLLER_AXIS_RIGHTY):
            self.ly = max(-32767, min(32767, int(val)))
            self._step_stick_nav()
        return True

    def render(self, *, accent_rgba: tuple[float, float, float, float] = (0.35, 0.85, 1.0, 1.0)) -> None:
        if not self.active:
            return

        io = imgui.get_io()
        dt = max(1.0 / 240.0, min(0.05, float(getattr(io, "delta_time", 1.0 / 60.0) or (1.0 / 60.0))))
        step = dt / 0.16
        if self._anim_t < self._anim_target:
            self._anim_t = min(self._anim_target, self._anim_t + step)
        elif self._anim_t > self._anim_target:
            self._anim_t = max(self._anim_target, self._anim_t - step)
            if self._anim_t <= 0.0:
                self.drawer_kind = None

        self._step_stick_nav()

        t = max(0.0, min(1.0, self._anim_t))
        ease = 1.0 - (1.0 - t) ** 3

        disp_w = max(1.0, float(io.display_size.x))
        disp_h = max(1.0, float(io.display_size.y))
        cx = disp_w * 0.5
        cy = disp_h * 0.5

        top_lbl, bot_lbl = ("Load Core", "Reset Core") if self.mode == "core" else ("Core", "ROMs")
        max_w = max(imgui.calc_text_size(top_lbl).x, imgui.calc_text_size(bot_lbl).x, 86.0)
        inner_r = 28.0
        band_w = max(84.0, max_w * 0.5 + 48.0)
        outer_r = inner_r + band_w

        if self.drawer_kind == "roms" and ease > 0.001:
            cy = max(outer_r + 24.0, disp_h * 0.34)
        elif self.drawer_kind == "cores" and ease > 0.001:
            cy = min(disp_h - outer_r - 36.0, disp_h * 0.66)

        style = imgui.get_style()
        pop_v = style.color_(imgui.Col_.popup_bg)
        win_v = style.color_(imgui.Col_.window_bg)
        brd_v = style.color_(imgui.Col_.border)
        txt_v = style.color_(imgui.Col_.text)
        dis_v = style.color_(imgui.Col_.text_disabled)

        dl = imgui.get_foreground_draw_list()
        bg_col = imgui.get_color_u32((pop_v.x, pop_v.y, pop_v.z, max(0.90, pop_v.w)))
        opaque_bg = imgui.get_color_u32((pop_v.x, pop_v.y, pop_v.z, 1.0))
        hub_col = imgui.get_color_u32((win_v.x, win_v.y, win_v.z, 1.0))
        ring_col = imgui.get_color_u32((brd_v.x, brd_v.y, brd_v.z, max(0.85, brd_v.w)))
        div_col = imgui.get_color_u32((brd_v.x, brd_v.y, brd_v.z, 0.60))
        hi_col = imgui.get_color_u32((accent_rgba[0], accent_rgba[1], accent_rgba[2], 0.34))
        acc_u32 = imgui.get_color_u32(accent_rgba)
        txt_u32 = imgui.get_color_u32((txt_v.x, txt_v.y, txt_v.z, 1.0))
        sub_u32 = imgui.get_color_u32((dis_v.x, dis_v.y, dis_v.z, 0.92))

        drawer_active = bool(self.drawer_kind is not None and ease > 0.001)

        dl.add_circle_filled(imgui.ImVec2(cx, cy), outer_r, bg_col, 64)
        dl.add_circle(imgui.ImVec2(cx, cy), outer_r, ring_col, 64, 2.0)

        if not drawer_active:
            s_deg = 180.0 if self.selected_idx == 0 else 0.0
            pts = [imgui.ImVec2(cx, cy)]
            for i in range(33):
                ang = math.radians(s_deg + (180.0 * i / 32.0))
                pts.append(imgui.ImVec2(cx + math.cos(ang) * outer_r, cy + math.sin(ang) * outer_r))
            dl.add_convex_poly_filled(pts, hi_col)

        dl.add_line(imgui.ImVec2(cx - outer_r, cy), imgui.ImVec2(cx - inner_r, cy), div_col, 1.5)
        dl.add_line(imgui.ImVec2(cx + inner_r, cy), imgui.ImVec2(cx + outer_r, cy), div_col, 1.5)

        dl.add_circle_filled(imgui.ImVec2(cx, cy), inner_r, hub_col, 36)
        dl.add_circle(imgui.ImVec2(cx, cy), inner_r, ring_col, 36, 1.5)
        dl.add_circle_filled(imgui.ImVec2(cx, cy), 4.5, acc_u32)

        lbl_r = inner_r + band_w * 0.50
        for idx, (deg, text) in enumerate(((-90.0, top_lbl), (90.0, bot_lbl))):
            if drawer_active and ((self.drawer_kind == "cores" and idx == 0) or (self.drawer_kind == "roms" and idx == 1)):
                continue
            rad = math.radians(deg)
            lx = cx + math.cos(rad) * lbl_r
            ly = cy + math.sin(rad) * lbl_r
            sz = imgui.calc_text_size(text)
            col = acc_u32 if (not drawer_active and self.selected_idx == idx) else txt_u32
            dl.add_text(imgui.ImVec2(lx - sz.x * 0.5, ly - sz.y * 0.5), col, text)

        if drawer_active:
            is_down = self.drawer_kind == "roms"
            line_h = imgui.get_text_line_height_with_spacing() + 3.0
            header_h = line_h + 6.0
            half_w = outer_r
            dx0 = cx - half_w
            dx1 = cx + half_w

            desired_rows = max(6, min(11, len(self.drawer_entries)))
            target_ext = desired_rows * line_h
            cur_ext = target_ext * ease

            if is_down:
                y_end = min(disp_h - 36.0, cy + outer_r + cur_ext)
                funnel_pts = [
                    imgui.ImVec2(dx0, cy),
                    imgui.ImVec2(dx0, y_end),
                    imgui.ImVec2(dx1, y_end),
                    imgui.ImVec2(dx1, cy),
                ]
                outline_pts = [
                    imgui.ImVec2(dx0, cy),
                    imgui.ImVec2(dx0, y_end),
                    imgui.ImVec2(dx1, y_end),
                    imgui.ImVec2(dx1, cy),
                ]
                dl.push_clip_rect(imgui.ImVec2(dx0 - 2.0, cy), imgui.ImVec2(dx1 + 2.0, y_end + 2.0), True)
                dl.add_convex_poly_filled(funnel_pts, bg_col)

                m_pts = [imgui.ImVec2(cx, cy)]
                for mi in range(33):
                    mang = math.radians(180.0 + (180.0 * mi / 32.0))
                    m_pts.append(imgui.ImVec2(cx + math.cos(mang) * outer_r, cy + math.sin(mang) * outer_r))
                dl.add_convex_poly_filled(m_pts, opaque_bg)
                dl.add_circle_filled(imgui.ImVec2(cx, cy), inner_r, hub_col, 36)
                dl.add_circle(imgui.ImVec2(cx, cy), inner_r, ring_col, 36, 1.5)
                dl.add_circle_filled(imgui.ImVec2(cx, cy), 4.5, acc_u32)

                hub_arc = [
                    imgui.ImVec2(
                        cx + math.cos(math.radians(0.0 + (180.0 * i / 24.0))) * inner_r,
                        cy + math.sin(math.radians(0.0 + (180.0 * i / 24.0))) * inner_r,
                    )
                    for i in range(25)
                ]
                dl.add_polyline(outline_pts + hub_arc + [imgui.ImVec2(dx0, cy)], acc_u32, 1.8, 0)

                list_top = cy + inner_r + 8.0
                hdr_txt = f"ROMs: {Path(self.get_rom_dir()).name or '/'}"
                dl.add_text(imgui.ImVec2(dx0 + 12.0, list_top), acc_u32, hdr_txt)
                dl.add_line(
                    imgui.ImVec2(dx0 + 10.0, list_top + header_h - 3.0),
                    imgui.ImVec2(dx1 - 10.0, list_top + header_h - 3.0),
                    div_col,
                    1.0,
                )
                rows_y0 = list_top + header_h + 2.0
            else:
                y_top = max(14.0, cy - outer_r - cur_ext)
                dl.push_clip_rect(imgui.ImVec2(dx0 - 2.0, y_top - 2.0), imgui.ImVec2(dx1 + 2.0, cy), True)
                dl.add_rect_filled(imgui.ImVec2(dx0, y_top), imgui.ImVec2(dx1, cy), bg_col, 0.0)
                dl.add_circle_filled(imgui.ImVec2(cx, cy), inner_r, hub_col, 36)
                dl.add_circle(imgui.ImVec2(cx, cy), inner_r, ring_col, 36, 1.5)
                dl.add_circle_filled(imgui.ImVec2(cx, cy), 4.5, acc_u32)

                outline_pts = [
                    imgui.ImVec2(dx0, cy),
                    imgui.ImVec2(dx0, y_top),
                    imgui.ImVec2(dx1, y_top),
                    imgui.ImVec2(dx1, cy),
                ]
                hub_arc = [
                    imgui.ImVec2(
                        cx + math.cos(math.radians(360.0 - (180.0 * i / 24.0))) * inner_r,
                        cy + math.sin(math.radians(360.0 - (180.0 * i / 24.0))) * inner_r,
                    )
                    for i in range(25)
                ]
                dl.add_polyline(outline_pts + hub_arc + [imgui.ImVec2(dx0, cy)], acc_u32, 1.8, 0)

                list_top = y_top + 6.0
                hdr_txt = f"Cores: {Path(self.get_core_dir()).name or '/'}"
                dl.add_text(imgui.ImVec2(dx0 + 12.0, list_top), acc_u32, hdr_txt)
                dl.add_line(
                    imgui.ImVec2(dx0 + 10.0, list_top + header_h - 3.0),
                    imgui.ImVec2(dx1 - 10.0, list_top + header_h - 3.0),
                    div_col,
                    1.0,
                )
                rows_y0 = list_top + header_h + 2.0

            rows_bot_limit = (y_end - 8.0) if is_down else (cy - inner_r - 8.0)
            max_vis = max(1, int((rows_bot_limit - rows_y0) // line_h))
            self._page_size = max_vis

            if not self.drawer_entries:
                dl.add_text(imgui.ImVec2(dx0 + 14.0, rows_y0 + 2.0), sub_u32, "(Empty)")
            else:
                total_e = len(self.drawer_entries)
                half_v = max_vis // 2
                start_i = max(0, min(total_e - max_vis, self.drawer_idx - half_v))
                end_i = min(total_e, start_i + max_vis)
                for rk, ei in enumerate(range(start_i, end_i)):
                    _, _, raw_lbl = self.drawer_entries[ei]
                    ry0 = rows_y0 + rk * line_h
                    ry1 = ry0 + line_h - 2.0
                    is_cur = ei == self.drawer_idx
                    if is_cur:
                        dl.add_rect_filled(imgui.ImVec2(dx0 + 8.0, ry0), imgui.ImVec2(dx1 - 8.0, ry1), hi_col, 4.0)
                    max_tx = (dx1 - dx0) - 26.0
                    full_w = imgui.calc_text_size(raw_lbl).x
                    if is_cur and full_w > max_tx:
                        now_m = time.monotonic()
                        if self._marquee_idx != ei:
                            self._marquee_idx = ei
                            self._marquee_ts = now_m
                        elapsed = max(0.0, now_m - self._marquee_ts - 0.65)
                        loop_txt = raw_lbl + "   |   "
                        loop_w = imgui.calc_text_size(loop_txt).x
                        scroll_x = (elapsed * 48.0) % max(1.0, loop_w)
                        dl.push_clip_rect(imgui.ImVec2(dx0 + 12.0, ry0), imgui.ImVec2(dx1 - 10.0, ry1), True)
                        dl.add_text(imgui.ImVec2(dx0 + 14.0 - scroll_x, ry0 + 2.0), acc_u32, loop_txt + raw_lbl)
                        dl.pop_clip_rect()
                    else:
                        lbl = raw_lbl
                        while len(lbl) > 4 and imgui.calc_text_size(lbl).x > max_tx:
                            lbl = lbl[:-4] + "..."
                        dl.add_text(imgui.ImVec2(dx0 + 14.0, ry0 + 2.0), acc_u32 if is_cur else txt_u32, lbl)

            dl.pop_clip_rect()

        if drawer_active:
            hint = "Up/Down: Scroll | L1/R1: Page | Cross/A: Select | Circle/B: Back"
            hint_y = (y_end + 8.0) if self.drawer_kind == "roms" else (cy + outer_r + 8.0)
        elif self.mode == "core":
            hint = "Cross/A: Select | Circle/B: Back"
            hint_y = cy + outer_r + 8.0
        else:
            hint = "Up/Down: Choose | Cross/A: Open | PS/Guide: Close"
            hint_y = cy + outer_r + 8.0
        hsz = imgui.calc_text_size(hint)
        hx = cx - hsz.x * 0.5
        dl.add_rect_filled(
            imgui.ImVec2(hx - 10.0, hint_y - 3.0),
            imgui.ImVec2(hx + hsz.x + 10.0, hint_y + hsz.y + 3.0),
            imgui.get_color_u32((0.0, 0.0, 0.0, 0.84)),
            6.0,
        )
        dl.add_rect(
            imgui.ImVec2(hx - 10.0, hint_y - 3.0),
            imgui.ImVec2(hx + hsz.x + 10.0, hint_y + hsz.y + 3.0),
            ring_col,
            6.0,
            1.0,
            0,
        )
        dl.add_text(imgui.ImVec2(hx, hint_y), txt_u32, hint)
