# SPDX-License-Identifier: MIT
from __future__ import annotations

import math
from pathlib import Path
from typing import Callable

import sdl2
from imgui_bundle import imgui

SNES_EXTS = {".sfc", ".smc", ".swc", ".fig", ".bs", ".st"}
SNES_CORE_KEYS = ("snes9x", "bsnes", "mesen-s", "mesen_s", "snes")

TRIGGER_OPEN_THRESH = 14000
TRIGGER_CLOSE_THRESH = 7000
STICK_DEADZONE = 9500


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
        self.rx: int = 0
        self.ry: int = 0
        self.selected_idx: int | None = None  # 0=Top, 1=Right, 2=Bottom, 3=Left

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
        self.active = False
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
            if not self.active and trig >= TRIGGER_OPEN_THRESH:
                self.active = True
                self._update_selection()
                return True
            if self.active:
                if trig <= TRIGGER_CLOSE_THRESH:
                    chosen = self.selected_idx
                    self.reset()
                    if chosen is not None:
                        self._execute_slice(chosen, is_recording, is_playing)
                return True
            return False

        if self.active and axis in (
            sdl2.SDL_CONTROLLER_AXIS_RIGHTX,
            sdl2.SDL_CONTROLLER_AXIS_RIGHTY,
        ):
            clamped = max(-32767, min(32767, int(val)))
            if axis == sdl2.SDL_CONTROLLER_AXIS_RIGHTX:
                self.rx = clamped
            else:
                self.ry = clamped
            self._update_selection()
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
        margin = 18.0
        top_pad = (imgui.get_frame_height() + 14.0) if menu_bar_open else margin
        cx = float(io.display_size.x) - outer_r - margin
        cy = top_pad + outer_r

        dl = imgui.get_foreground_draw_list()
        bg_col = imgui.get_color_u32((0.08, 0.10, 0.14, 0.88))
        ring_col = imgui.get_color_u32((0.45, 0.55, 0.68, 0.85))
        div_col = imgui.get_color_u32((0.35, 0.42, 0.52, 0.55))
        hi_col = imgui.get_color_u32((accent_rgba[0], accent_rgba[1], accent_rgba[2], 0.34))
        acc_u32 = imgui.get_color_u32(accent_rgba)
        txt_u32 = imgui.get_color_u32((0.95, 0.97, 1.0, 1.0))
        sub_u32 = imgui.get_color_u32((0.70, 0.76, 0.84, 0.90))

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
        dl.add_circle_filled(imgui.ImVec2(cx, cy), inner_r, imgui.get_color_u32((0.06, 0.08, 0.11, 0.95)), 36)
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

        hint = "Release L2"
        hsz = imgui.calc_text_size(hint)
        dl.add_text(imgui.ImVec2(cx - hsz.x * 0.5, cy + outer_r + 6.0), sub_u32, hint)
