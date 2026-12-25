# SPDX-License-Identifier: MIT
from __future__ import annotations
from vyperdrive.paths import config_dir as _vd_cfg_dir, data_dir as _vd_data_dir

import json
import math
import time
from pathlib import Path
from typing import Callable

import sdl2
from imgui_bundle import imgui

SNES_EXTS = {".sfc", ".smc", ".swc", ".fig", ".bs", ".st"}
SNES_CORE_KEYS = ("snes9x", "bsnes", "mesen", "snes", "ares")

TRIGGER_OPEN_THRESH = 14000
TRIGGER_CLOSE_THRESH = 7000
STICK_DEADZONE = 9500
TAP_MAX_SEC = 0.22


class GhostWheelOverlay:
    """Radial L2 + Right-Stick quick menu for Ghost Replay on SNES cores (Libretro & VyperNative)."""

    def __init__(
        self,
        *,
        on_record_start: Callable[[], None],
        on_record_stop: Callable[[], None],
        on_play: Callable[[], None],
        on_stop: Callable[[], None],
        on_load_file: Callable[[Path], None] | None = None,
    ) -> None:
        self.on_record_start = on_record_start
        self.on_record_stop = on_record_stop
        self.on_play = on_play
        self.on_stop = on_stop
        self.on_load_file = on_load_file

        self.active: bool = False
        self.pinned: bool = False
        self.l2_held: bool = False
        self._l2_press_ts: float = 0.0
        self._interacted_while_held: bool = False
        self.moving: bool = False
        self.rx: int = 0
        self.ry: int = 0
        self.selected_idx: int | None = None  # 0=Top, 1=Right, 2=Bottom, 3=Left

        self.drawer_open: bool = False
        self.drawer_files: list[Path] = []
        self.drawer_idx: int = 0
        self.ghost_dir: Path | None = None
        self.rom_stem: str = ""
        self.loaded_name: str = ""
        self._stick_nav_dir: int = 0
        self._stick_next_ts: float = 0.0
        self._marquee_idx: int = -1
        self._marquee_ts: float = 0.0
        self._drawer_anim_t: float = 0.0
        self._drawer_anim_target: float = 0.0
        self._cfg_path: Path = _vd_cfg_dir() / "ghost_wheel.json"
        self.pos_norm: list[float] | None = self._load_pos()

    def _load_pos(self) -> list[float] | None:
        try:
            if self._cfg_path.is_file():
                data = json.loads(self._cfg_path.read_text(encoding="utf-8"))
                pos = data.get("pos_norm")
                if isinstance(pos, list) and len(pos) == 2:
                    return [float(pos[0]), float(pos[1])]
        except Exception:
            pass
        return None

    def _save_pos(self) -> None:
        if self.pos_norm is None:
            return
        try:
            self._cfg_path.parent.mkdir(parents=True, exist_ok=True)
            self._cfg_path.write_text(
                json.dumps({"pos_norm": [round(self.pos_norm[0], 4), round(self.pos_norm[1], 4)]}, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    @staticmethod
    def is_supported_context(core, current_rom: Path | None, core_path: Path | str | None = None) -> bool:
        if core is None or not getattr(core, "game_loaded", False):
            return False
        ident = f"{getattr(core, 'core_name', '') or ''} {core_path or ''}".lower()
        if any(k in ident for k in SNES_CORE_KEYS):
            return True
        if current_rom is not None:
            ext = current_rom.suffix.lower()
            if ext in SNES_EXTS:
                return True
            if any(k in ident for k in ("mesen", "ares")) and ext in {".zip", ".7z"}:
                vexts = {str(e).lower().lstrip(".") for e in (getattr(core, "valid_extensions", None) or ())}
                return bool(vexts & {"sfc", "smc", "swc", "fig"})
        return False

    def reset(self) -> None:
        if self.moving:
            self._save_pos()
        self.active = False
        self.pinned = False
        self.l2_held = False
        self._l2_press_ts = 0.0
        self._interacted_while_held = False
        self.moving = False
        self.drawer_open = False
        self._drawer_anim_t = 0.0
        self._drawer_anim_target = 0.0
        self._stick_nav_dir = 0
        self.rx = 0
        self.ry = 0
        self.selected_idx = None

    def _open_drawer(self) -> None:
        files: list[Path] = []
        if self.ghost_dir is not None and Path(self.ghost_dir).is_dir():
            all_files = sorted(Path(self.ghost_dir).glob("*.ghost"), key=lambda f: f.name.lower())
            stem = self.rom_stem.strip()
            if stem:
                files = [
                    f for f in all_files
                    if f.stem == stem or f.stem.startswith(f"{stem}_")
                ]
            else:
                files = all_files
        self.drawer_files = files
        if files:
            sel = len(files) - 1
            if self.loaded_name:
                for i, f in enumerate(files):
                    if f.name == self.loaded_name:
                        sel = i
                        break
            self.drawer_idx = sel
        else:
            self.drawer_idx = 0
        self.drawer_open = True
        self._drawer_anim_target = 1.0
        self.pinned = True
        self._stick_nav_dir = 0
        self._marquee_idx = self.drawer_idx
        self._marquee_ts = time.monotonic()

    def _step_drawer_nav(self) -> None:
        if not self.drawer_open or not self.drawer_files:
            self._stick_nav_dir = 0
            return
        nav_dir = -1 if self.ry <= -STICK_DEADZONE else (1 if self.ry >= STICK_DEADZONE else 0)
        if nav_dir == 0:
            self._stick_nav_dir = 0
            return
        now = time.monotonic()
        if nav_dir != self._stick_nav_dir:
            self._stick_nav_dir = nav_dir
            self.drawer_idx = (self.drawer_idx + nav_dir) % len(self.drawer_files)
            self._stick_next_ts = now + 0.30
        elif now >= self._stick_next_ts:
            self.drawer_idx = (self.drawer_idx + nav_dir) % len(self.drawer_files)
            self._stick_next_ts = now + 0.11

    def _update_selection(self) -> None:
        mag = math.hypot(self.rx, self.ry)
        if mag < STICK_DEADZONE:
            self.selected_idx = None
            return
        # atan2(ry, rx): 0=Right, 90=Down, 180=Left, 270=Up -> shift +45 deg for 4 quadrants
        deg = (math.degrees(math.atan2(self.ry, self.rx)) + 360.0) % 360.0
        sector = int(((deg + 45.0) % 360.0) // 90.0)
        # Map: 0->Right(1), 1->Bottom(2), 2->Left(3), 3->Top(0)
        self.selected_idx = (sector + 1) % 4

    def _execute_slice(self, idx: int, is_recording: bool, is_playing: bool) -> None:
        if idx == 0:  # Top: Record / Stop Recording
            if is_recording:
                self.on_record_stop()
            else:
                self.on_record_start()
        elif idx == 1:  # Right: Play / Stop Ghost
            if is_playing:
                self.on_stop()
            else:
                self.on_play()
        elif idx == 2:  # Bottom: Stop All (Rec & Ghost)
            if is_recording:
                self.on_record_stop()
            if is_playing:
                self.on_stop()
        elif idx == 3:  # Left: Expand Pick Ghost Drawer
            self._open_drawer()

    def handle_axis_event(
        self,
        axis: int,
        val: int,
        *,
        core,
        current_rom: Path | None,
        core_path: Path | str | None = None,
        blocked: bool,
        is_recording: bool,
        is_playing: bool,
    ) -> bool:
        """Processes SDL controller axis events. Returns True if consumed by the wheel."""
        if blocked or not self.is_supported_context(core, current_rom, core_path=core_path):
            if self.active:
                self.reset()
            return False

        if axis == sdl2.SDL_CONTROLLER_AXIS_TRIGGERLEFT:
            trig = max(0, min(32767, int(val)))
            if not self.l2_held and trig >= TRIGGER_OPEN_THRESH:
                self.l2_held = True
                self._l2_press_ts = time.monotonic()
                self._interacted_while_held = False
                if not self.active:
                    self.active = True
                    self.pinned = False
                    self._update_selection()
                return True
            if self.l2_held:
                if trig <= TRIGGER_CLOSE_THRESH:
                    held_dur = time.monotonic() - self._l2_press_ts
                    self.l2_held = False
                    was_pinned = self.pinned
                    interacted = self._interacted_while_held
                    self._interacted_while_held = False
                    if self.drawer_open and self._drawer_anim_target > 0.5:
                        self._drawer_anim_target = 0.0
                        self._stick_nav_dir = 0
                        self._update_selection()
                    elif was_pinned:
                        self.reset()
                    elif not interacted and held_dur < TAP_MAX_SEC:
                        self.pinned = True
                    else:
                        chosen = self.selected_idx
                        if chosen == 3:
                            self._open_drawer()
                        else:
                            self.reset()
                            if chosen is not None:
                                self._execute_slice(chosen, is_recording, is_playing)
                return True
            return self.active

        if self.active and axis == sdl2.SDL_CONTROLLER_AXIS_TRIGGERRIGHT:
            trig_r = max(0, min(32767, int(val)))
            if not self.moving and trig_r >= TRIGGER_OPEN_THRESH:
                self.moving = True
                self.drawer_open = False
                self._drawer_anim_t = 0.0
                self._drawer_anim_target = 0.0
                self._stick_nav_dir = 0
                if self.l2_held:
                    self._interacted_while_held = True
                self.selected_idx = None
            elif self.moving and trig_r <= TRIGGER_CLOSE_THRESH:
                self.moving = False
                self._save_pos()
                self._update_selection()
            return True

        if self.active and axis in (
            sdl2.SDL_CONTROLLER_AXIS_RIGHTX,
            sdl2.SDL_CONTROLLER_AXIS_RIGHTY,
        ):
            clamped = max(-32767, min(32767, int(val)))
            if axis == sdl2.SDL_CONTROLLER_AXIS_RIGHTX:
                self.rx = clamped
            else:
                self.ry = clamped
            if self.moving:
                pass
            elif self.drawer_open:
                self._step_drawer_nav()
            else:
                self._update_selection()
                if self.l2_held and self.selected_idx is not None:
                    self._interacted_while_held = True
            return True

        return False

    def handle_button_event(
        self,
        button: int,
        pressed: bool,
        *,
        core,
        current_rom: Path | None,
        core_path: Path | str | None = None,
        blocked: bool = False,
        is_recording: bool = False,
        is_playing: bool = False,
    ) -> bool:
        """Consumes R3 click while the wheel is active to trigger the highlighted slice without closing."""
        if blocked or not self.active or not self.is_supported_context(core, current_rom, core_path=core_path):
            return False
        if button == sdl2.SDL_CONTROLLER_BUTTON_RIGHTSTICK:
            if pressed and not self.moving:
                if self.drawer_open and self._drawer_anim_target > 0.5:
                    if self.drawer_files and 0 <= self.drawer_idx < len(self.drawer_files):
                        chosen_file = self.drawer_files[self.drawer_idx]
                        self.loaded_name = chosen_file.name
                        if callable(self.on_load_file):
                            self.on_load_file(chosen_file)
                    self._drawer_anim_target = 0.0
                    self._stick_nav_dir = 0
                    self._update_selection()
                elif self.selected_idx is not None:
                    if self.l2_held:
                        self._interacted_while_held = True
                    self._execute_slice(self.selected_idx, is_recording, is_playing)
            return True
        return False

    def render(
        self,
        *,
        is_recording: bool,
        is_playing: bool,
        accent_rgba: tuple[float, float, float, float] = (0.35, 0.85, 1.0, 1.0),
        menu_bar_open: bool = False,
    ) -> None:
        if not self.active:
            return

        if self.drawer_open:
            _anim_dt = max(1.0 / 240.0, min(0.05, float(getattr(imgui.get_io(), "delta_time", 1.0 / 60.0) or (1.0 / 60.0))))
            _anim_step = _anim_dt / 0.16
            if self._drawer_anim_t < self._drawer_anim_target:
                self._drawer_anim_t = min(self._drawer_anim_target, self._drawer_anim_t + _anim_step)
            elif self._drawer_anim_t > self._drawer_anim_target:
                self._drawer_anim_t = max(self._drawer_anim_target, self._drawer_anim_t - _anim_step)
                if self._drawer_anim_t <= 0.0:
                    self.drawer_open = False
            if self.drawer_open and self._drawer_anim_target > 0.5:
                self._step_drawer_nav()

        labels = [
            (-90.0, "Stop Rec" if is_recording else "Record"),
            (0.0, "Stop Ghost" if is_playing else "Play Ghost"),
            (90.0, "Stop All"),
            (180.0, "Pick Ghost"),
        ]
        max_lbl_w = max((imgui.calc_text_size(lbl).x for _, lbl in labels), default=80.0)
        inner_r = 28.0
        # Ensure ring band is wide enough for the longest label + padding on both sides
        band_w = max(86.0, max_lbl_w + 26.0)
        outer_r = inner_r + band_w

        io = imgui.get_io()
        disp_w = max(1.0, float(io.display_size.x))
        disp_h = max(1.0, float(io.display_size.y))
        margin = 18.0
        top_pad = (imgui.get_frame_height() + 14.0) if menu_bar_open else margin
        bot_pad = margin + 18.0

        min_cx = outer_r + margin
        max_cx = max(min_cx, disp_w - outer_r - margin)
        min_cy = outer_r + top_pad
        max_cy = max(min_cy, disp_h - outer_r - bot_pad)

        if self.pos_norm is None:
            cx, cy = max_cx, min_cy
        else:
            cx = max(min_cx, min(max_cx, self.pos_norm[0] * disp_w))
            cy = max(min_cy, min(max_cy, self.pos_norm[1] * disp_h))

        if self.moving:
            mag = math.hypot(self.rx, self.ry)
            if mag >= STICK_DEADZONE:
                dt = max(1.0 / 240.0, min(0.05, float(getattr(io, "delta_time", 1.0 / 60.0) or (1.0 / 60.0))))
                speed = 540.0
                cx = max(min_cx, min(max_cx, cx + (self.rx / 32767.0) * speed * dt))
                cy = max(min_cy, min(max_cy, cy + (self.ry / 32767.0) * speed * dt))
            self.pos_norm = [cx / disp_w, cy / disp_h]

        _t = max(0.0, min(1.0, self._drawer_anim_t))
        _ease = 1.0 - (1.0 - _t) ** 3

        if self.drawer_open and _ease > 0.001:
            _sample_names = [f.stem for f in self.drawer_files] or ["(No saved ghosts)"]
            _max_item_w = max((imgui.calc_text_size(n).x for n in _sample_names), default=160.0)
            _list_w = max(210.0, min(360.0, _max_item_w + 38.0))
            _needed_cx = 8.0 + _list_w * _ease + outer_r
            if cx < _needed_cx:
                cx = min(max_cx, _needed_cx)

        style = imgui.get_style()
        pop_v = style.color_(imgui.Col_.popup_bg)
        win_v = style.color_(imgui.Col_.window_bg)
        brd_v = style.color_(imgui.Col_.border)
        txt_v = style.color_(imgui.Col_.text)
        dis_v = style.color_(imgui.Col_.text_disabled)

        dl = imgui.get_foreground_draw_list()
        bg_col = imgui.get_color_u32((pop_v.x, pop_v.y, pop_v.z, max(0.88, pop_v.w)))
        hub_col = imgui.get_color_u32((win_v.x, win_v.y, win_v.z, 0.96))
        ring_col = imgui.get_color_u32((brd_v.x, brd_v.y, brd_v.z, max(0.85, brd_v.w)))
        div_col = imgui.get_color_u32((brd_v.x, brd_v.y, brd_v.z, 0.55))
        hi_col = imgui.get_color_u32((accent_rgba[0], accent_rgba[1], accent_rgba[2], 0.34))
        acc_u32 = imgui.get_color_u32(accent_rgba)
        txt_u32 = imgui.get_color_u32((txt_v.x, txt_v.y, txt_v.z, 1.0))
        sub_u32 = imgui.get_color_u32((dis_v.x, dis_v.y, dis_v.z, 0.92))

        # Outer circle (open on the 135..225 deg left side when drawer is expanded)
        dl.add_circle_filled(imgui.ImVec2(cx, cy), outer_r, bg_col, 64)
        if self.drawer_open:
            rim_pts = [
                imgui.ImVec2(
                    cx + math.cos(math.radians(-135.0 + (270.0 * i / 48))) * outer_r,
                    cy + math.sin(math.radians(-135.0 + (270.0 * i / 48))) * outer_r,
                )
                for i in range(49)
            ]
            dl.add_polyline(rim_pts, ring_col, 2.0, 0)
        else:
            dl.add_circle(imgui.ImVec2(cx, cy), outer_r, ring_col, 64, 2.0)

        # Highlight active wedge (0=Top [-135..-45], 1=Right [-45..45], 2=Bottom [45..135], 3=Left [135..225])
        if self.selected_idx is not None and not self.drawer_open:
            start_deg = -135.0 + self.selected_idx * 90.0
            segs = 20
            pts = [imgui.ImVec2(cx, cy)]
            for i in range(segs + 1):
                ang = math.radians(start_deg + (90.0 * i / segs))
                pts.append(imgui.ImVec2(cx + math.cos(ang) * outer_r, cy + math.sin(ang) * outer_r))
            dl.add_convex_poly_filled(pts, hi_col)

        # Diagonal sector dividers
        for deg in (45.0, 135.0, 225.0, 315.0):
            rad = math.radians(deg)
            dl.add_line(
                imgui.ImVec2(cx + math.cos(rad) * inner_r, cy + math.sin(rad) * inner_r),
                imgui.ImVec2(cx + math.cos(rad) * outer_r, cy + math.sin(rad) * outer_r),
                div_col,
                1.5,
            )

        # Center hub + live right-stick cursor dot
        dl.add_circle_filled(imgui.ImVec2(cx, cy), inner_r, hub_col, 36)
        dl.add_circle(imgui.ImVec2(cx, cy), inner_r, ring_col, 36, 1.5)
        nx = max(-1.0, min(1.0, self.rx / 32767.0))
        ny = max(-1.0, min(1.0, self.ry / 32767.0))
        dot_x = cx + nx * (inner_r - 6.0)
        dot_y = cy + ny * (inner_r - 6.0)
        dl.add_circle_filled(imgui.ImVec2(dot_x, dot_y), 5.0, acc_u32)

        # Slice labels centered cleanly inside each wedge band
        label_r = inner_r + band_w * 0.50
        for idx, (ang_deg, text) in enumerate(labels):
            if self.drawer_open and idx == 3:
                continue
            rad = math.radians(ang_deg)
            lx = cx + math.cos(rad) * label_r
            ly = cy + math.sin(rad) * label_r
            sz = imgui.calc_text_size(text)
            col = acc_u32 if self.selected_idx == idx else txt_u32
            dl.add_text(imgui.ImVec2(lx - sz.x * 0.5, ly - sz.y * 0.5), col, text)

        if self.drawer_open and _ease > 0.001:
            line_h = imgui.get_text_line_height_with_spacing() + 3.0
            header_h = line_h + 6.0
            wedge_half_h = outer_r * math.sin(math.radians(45.0))
            dy0 = cy - wedge_half_h
            dy1 = cy + wedge_half_h
            drawer_h = dy1 - dy0
            max_vis = max(3, int((drawer_h - header_h - 10.0) // line_h))

            sample_names = [f.stem for f in self.drawer_files] or ["(No saved ghosts)"]
            max_item_w = max((imgui.calc_text_size(n).x for n in sample_names), default=160.0)
            list_w = max(210.0, min(360.0, max_item_w + 38.0))

            min_drawer_x0 = 8.0
            full_dx0 = max(min_drawer_x0, cx - outer_r - list_w)
            hub_top_x = cx + math.cos(math.radians(225.0)) * inner_r
            hub_top_y = cy + math.sin(math.radians(225.0)) * inner_r
            hub_bot_x = cx + math.cos(math.radians(135.0)) * inner_r
            hub_bot_y = cy + math.sin(math.radians(135.0)) * inner_r
            rim_top_x = cx + math.cos(math.radians(225.0)) * outer_r
            rim_bot_x = cx + math.cos(math.radians(135.0)) * outer_r

            # Slide rigid drawer smoothly out from behind the wheel (no vertical bar sticking past 45-deg diagonals)
            slide_shift = (1.0 - _ease) * (rim_top_x - full_dx0)
            dx0 = full_dx0 + slide_shift
            text_x0 = dx0
            text_x1 = cx - inner_r - 12.0

            dl.push_clip_rect(imgui.ImVec2(dx0 - 2.0, dy0 - 2.0), imgui.ImVec2(cx + 2.0, dy1 + 2.0), True)

            if dx0 < rim_top_x:
                dl.add_rect_filled(imgui.ImVec2(dx0, dy0), imgui.ImVec2(rim_top_x, dy1), bg_col, 0.0)
            funnel_pts = [
                imgui.ImVec2(rim_top_x, dy0),
                imgui.ImVec2(hub_top_x, hub_top_y),
                imgui.ImVec2(hub_bot_x, hub_bot_y),
                imgui.ImVec2(rim_bot_x, dy1),
            ]
            dl.add_convex_poly_filled(funnel_pts, bg_col)

            # Re-draw opaque center hub & stick dot first so the accent border wraps cleanly around the hub arc
            dl.add_circle_filled(imgui.ImVec2(cx, cy), inner_r, imgui.get_color_u32((win_v.x, win_v.y, win_v.z, 1.0)), 36)
            dl.add_circle(imgui.ImVec2(cx, cy), inner_r, ring_col, 36, 1.5)
            dl.add_circle_filled(imgui.ImVec2(dot_x, dot_y), 5.0, acc_u32)

            # Trace complete closed outer accent border including the left arc of the center hub (135..225 deg)
            outline_pts = [
                imgui.ImVec2(rim_top_x, dy0),
                imgui.ImVec2(dx0, dy0),
                imgui.ImVec2(dx0, dy1),
                imgui.ImVec2(rim_bot_x, dy1),
            ]
            for i in range(17):
                ang = math.radians(135.0 + (90.0 * i / 16.0))
                outline_pts.append(imgui.ImVec2(cx + math.cos(ang) * inner_r, cy + math.sin(ang) * inner_r))
            outline_pts.append(imgui.ImVec2(rim_top_x, dy0))
            dl.add_polyline(outline_pts, acc_u32, 1.8, 0)

            def _drawer_right_x_at_y(y_val: float) -> float:
                dy_abs = abs(y_val - cy)
                if dy_abs <= hub_bot_y - cy:
                    return cx - math.sqrt(max(0.0, inner_r * inner_r - dy_abs * dy_abs))
                return cx - dy_abs

            hdr_y = dy0 + header_h - 1.0
            hdr_right_x = _drawer_right_x_at_y(hdr_y) - 6.0
            hdr_txt = f"Saved Ghosts ({len(self.drawer_files)})"
            dl.add_text(imgui.ImVec2(text_x0 + 10.0, dy0 + 6.0), acc_u32, hdr_txt)
            dl.add_line(
                imgui.ImVec2(text_x0 + 8.0, hdr_y),
                imgui.ImVec2(hdr_right_x, hdr_y),
                div_col,
                1.0,
            )

            if not self.drawer_files:
                dl.add_text(imgui.ImVec2(text_x0 + 10.0, dy0 + header_h + 6.0), sub_u32, "(No .ghost files)")
            else:
                total_f = len(self.drawer_files)
                half = max_vis // 2
                start_i = max(0, min(total_f - max_vis, self.drawer_idx - half))
                end_i = min(total_f, start_i + max_vis)
                for row_k, fi in enumerate(range(start_i, end_i)):
                    gf = self.drawer_files[fi]
                    ry0 = dy0 + header_h + 4.0 + row_k * line_h
                    ry1 = ry0 + line_h - 2.0
                    # Clamp right edge to the tightest point along the diagonal border / hub arc
                    row_x1 = min(_drawer_right_x_at_y(ry0), _drawer_right_x_at_y(ry1)) - 5.0
                    is_cur = (fi == self.drawer_idx)
                    is_loaded = (gf.name == self.loaded_name)
                    if is_cur:
                        dl.add_rect_filled(imgui.ImVec2(text_x0 + 6.0, ry0), imgui.ImVec2(row_x1, ry1), hi_col, 4.0)
                    raw_lbl = f"{gf.stem} *" if is_loaded else gf.stem
                    max_tx = (row_x1 - text_x0) - 14.0
                    full_w = imgui.calc_text_size(raw_lbl).x
                    if is_cur and full_w > max_tx:
                        now_m = time.monotonic()
                        if self._marquee_idx != fi:
                            self._marquee_idx = fi
                            self._marquee_ts = now_m
                        elapsed = max(0.0, now_m - self._marquee_ts - 0.65)
                        sep = "   |   "
                        loop_txt = raw_lbl + sep
                        loop_w = imgui.calc_text_size(loop_txt).x
                        scroll_x = (elapsed * 48.0) % max(1.0, loop_w)
                        clip_min = imgui.ImVec2(text_x0 + 10.0, ry0)
                        clip_max = imgui.ImVec2(row_x1 - 4.0, ry1)
                        dl.push_clip_rect(clip_min, clip_max, True)
                        base_x = text_x0 + 12.0 - scroll_x
                        dl.add_text(imgui.ImVec2(base_x, ry0 + 2.0), acc_u32, loop_txt + raw_lbl)
                        dl.pop_clip_rect()
                    else:
                        lbl = raw_lbl
                        while len(lbl) > 4 and imgui.calc_text_size(lbl).x > max_tx:
                            lbl = lbl[:-4] + "..."
                        dl.add_text(imgui.ImVec2(text_x0 + 12.0, ry0 + 2.0), acc_u32 if is_cur else txt_u32, lbl)

            dl.pop_clip_rect()

            # Mask any sliding drawer pixels that extend above/below the 45-degree diagonal funnel walls
            opaque_wheel_bg = imgui.get_color_u32((pop_v.x, pop_v.y, pop_v.z, 1.0))
            for mask_start in (-135.0, 45.0):
                m_pts = [imgui.ImVec2(cx, cy)]
                for mi in range(17):
                    mang = math.radians(mask_start + (90.0 * mi / 16.0))
                    m_pts.append(imgui.ImVec2(cx + math.cos(mang) * outer_r, cy + math.sin(mang) * outer_r))
                dl.add_convex_poly_filled(m_pts, opaque_wheel_bg)
            # Re-draw diagonal dividers, outer rim, center hub, and Record/Stop All labels crisply on top
            for deg in (45.0, 135.0, 225.0, 315.0):
                rad = math.radians(deg)
                dl.add_line(
                    imgui.ImVec2(cx + math.cos(rad) * inner_r, cy + math.sin(rad) * inner_r),
                    imgui.ImVec2(cx + math.cos(rad) * outer_r, cy + math.sin(rad) * outer_r),
                    div_col,
                    1.5,
                )
            rim_pts = [
                imgui.ImVec2(
                    cx + math.cos(math.radians(-135.0 + (270.0 * i / 48))) * outer_r,
                    cy + math.sin(math.radians(-135.0 + (270.0 * i / 48))) * outer_r,
                )
                for i in range(49)
            ]
            dl.add_polyline(rim_pts, ring_col, 2.0, 0)
            dl.add_circle_filled(imgui.ImVec2(cx, cy), inner_r, imgui.get_color_u32((win_v.x, win_v.y, win_v.z, 1.0)), 36)
            dl.add_circle(imgui.ImVec2(cx, cy), inner_r, ring_col, 36, 1.5)
            dl.add_circle_filled(imgui.ImVec2(dot_x, dot_y), 5.0, acc_u32)
            # Re-draw closed cyan accent border on top of the masked funnel edges
            dl.add_polyline(outline_pts, acc_u32, 1.8, 0)
            for idx, (ang_deg, text) in enumerate(labels):
                if idx in (0, 2):
                    rad = math.radians(ang_deg)
                    lx = cx + math.cos(rad) * label_r
                    ly = cy + math.sin(rad) * label_r
                    sz = imgui.calc_text_size(text)
                    col = acc_u32 if self.selected_idx == idx else txt_u32
                    dl.add_text(imgui.ImVec2(lx - sz.x * 0.5, ly - sz.y * 0.5), col, text)

        if self.moving:
            dl.add_circle(imgui.ImVec2(cx, cy), outer_r + 2.0, acc_u32, 64, 2.5)
        if self.moving:
            hint = "Move: R-Stick (Rel. R2)"
        elif self.drawer_open:
            hint = "R-Stick: Scroll | R3: Load | L2: Back"
        elif self.pinned:
            hint = "R3: Select | Tap L2: Close | R2: Move"
        else:
            hint = "Release L2 | R2: Move"
        hsz = imgui.calc_text_size(hint)
        hx = cx - hsz.x * 0.5
        hy = cy + outer_r + 6.0
        dl.add_rect_filled(
            imgui.ImVec2(hx - 10.0, hy - 3.0),
            imgui.ImVec2(hx + hsz.x + 10.0, hy + hsz.y + 3.0),
            imgui.get_color_u32((0.0, 0.0, 0.0, 0.84)),
            6.0,
        )
        dl.add_rect(
            imgui.ImVec2(hx - 10.0, hy - 3.0),
            imgui.ImVec2(hx + hsz.x + 10.0, hy + hsz.y + 3.0),
            ring_col,
            6.0,
            1.0,
            0,
        )
        dl.add_text(imgui.ImVec2(hx, hy), acc_u32 if self.moving else txt_u32, hint)
