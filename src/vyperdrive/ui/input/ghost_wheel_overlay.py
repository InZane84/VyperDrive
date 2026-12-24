# SPDX-License-Identifier: MIT
from __future__ import annotations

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
    ) -> None:
        self.on_record_start = on_record_start
        self.on_record_stop = on_record_stop
        self.on_play = on_play
        self.on_stop = on_stop

        self.active: bool = False
        self.pinned: bool = False
        self.l2_held: bool = False
        self._l2_press_ts: float = 0.0
        self._interacted_while_held: bool = False
        self.moving: bool = False
        self.rx: int = 0
        self.ry: int = 0
        self.selected_idx: int | None = None  # 0=Top, 1=Right, 2=Bottom, 3=Left
        self._cfg_path: Path = Path.home() / ".config" / "vyperdrive" / "ghost_wheel.json"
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
        self.rx = 0
        self.ry = 0
        self.selected_idx = None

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
        elif idx == 3:  # Left: Quick Restart Ghost (or Start Rec if none)
            if is_recording:
                self.on_record_stop()
            self.on_play()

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
                    if was_pinned:
                        # Tapping L2 while already pinned open dismisses the wheel
                        self.reset()
                    elif not interacted and held_dur < TAP_MAX_SEC:
                        # Quick tap from closed state -> pin wheel open
                        self.pinned = True
                    else:
                        # Held >= 0.22s or flicked stick while holding L2 -> execute on release & close
                        chosen = self.selected_idx
                        self.reset()
                        if chosen is not None:
                            self._execute_slice(chosen, is_recording, is_playing)
                return True
            return self.active

        if self.active and axis == sdl2.SDL_CONTROLLER_AXIS_TRIGGERRIGHT:
            trig_r = max(0, min(32767, int(val)))
            if not self.moving and trig_r >= TRIGGER_OPEN_THRESH:
                self.moving = True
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
            if not self.moving:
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
            if pressed and not self.moving and self.selected_idx is not None:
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

        labels = [
            (-90.0, "Stop Rec" if is_recording else "Record"),
            (0.0, "Stop Ghost" if is_playing else "Play Ghost"),
            (90.0, "Stop All"),
            (180.0, "Restart"),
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

        # Outer circle
        dl.add_circle_filled(imgui.ImVec2(cx, cy), outer_r, bg_col, 64)
        dl.add_circle(imgui.ImVec2(cx, cy), outer_r, ring_col, 64, 2.0)

        # Highlight active wedge (0=Top [-135..-45], 1=Right [-45..45], 2=Bottom [45..135], 3=Left [135..225])
        if self.selected_idx is not None:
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
        elif self.pinned:
            hint = "R3: Select | Tap L2: Close"
        else:
            hint = "Release L2 | R2: Move"
        hsz = imgui.calc_text_size(hint)
        dl.add_text(imgui.ImVec2(cx - hsz.x * 0.5, cy + outer_r + 6.0), acc_u32 if self.moving else sub_u32, hint)
