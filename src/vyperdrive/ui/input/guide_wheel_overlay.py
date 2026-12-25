# SPDX-License-Identifier: MIT
from __future__ import annotations
from vyperdrive.paths import config_dir as _vd_cfg_dir, data_dir as _vd_data_dir

import math
import time
from pathlib import Path
from typing import Callable

import sdl2
from imgui_bundle import imgui

STICK_DEADZONE = 11000
MAX_CORNER_ROUNDING = 10
DEFAULT_THEMES: tuple[str, ...] = ("Vyper Cyber","Sega Genesis","SNES Classic","Dracula","Nord","Catppuccin Mocha","Gruvbox Dark","Tokyo Night","PlayStation XMB","Green CRT","Amber CRT","Red CRT","ImGui Dark (Default)")


def _rot_yx(x: float, y: float, z: float, yaw: float, pitch: float) -> tuple[float, float, float]:
    """Rotate 3D unit point by yaw (around Y) then pitch (around X)."""
    cy, sy = math.cos(yaw), math.sin(yaw)
    x1 = x * cy + z * sy
    z1 = -x * sy + z * cy
    cp, sp = math.cos(pitch), math.sin(pitch)
    y2 = y * cp - z1 * sp
    z2 = y * sp + z1 * cp
    return x1, y2, z2


def _dot3(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _front_lat_range(a_coeff: float, b_coeff: float) -> tuple[float, float] | None:
    """Return [a0, a1] subset of [-pi/2, pi/2] where a_coeff*cos(a) + b_coeff*sin(a) >= 0."""
    half_pi = 0.5 * math.pi
    if abs(b_coeff) < 1e-9:
        return (-half_pi, half_pi) if a_coeff > 1e-9 else None
    a_cross = math.atan(-a_coeff / b_coeff)
    if b_coeff > 0.0:
        return (a_cross, half_pi)
    return (-half_pi, a_cross)


def _clean_poly_cw(pts: list[imgui.ImVec2], min_dist: float = 0.25) -> list[imgui.ImVec2]:
    """Remove near-duplicate consecutive vertices and ensure CW winding in screen coords (+Y down)."""
    cleaned: list[imgui.ImVec2] = []
    for pt in pts:
        if not cleaned or math.hypot(pt.x - cleaned[-1].x, pt.y - cleaned[-1].y) >= min_dist:
            cleaned.append(pt)
    while len(cleaned) >= 2 and math.hypot(cleaned[0].x - cleaned[-1].x, cleaned[0].y - cleaned[-1].y) < min_dist:
        cleaned.pop()
    if len(cleaned) < 3:
        return []
    area2 = 0.0
    n = len(cleaned)
    for i in range(n):
        a = cleaned[i]
        b = cleaned[(i + 1) % n]
        area2 += a.x * b.y - b.x * a.y
    return cleaned if area2 >= 0.0 else list(reversed(cleaned))


class GuideWheelOverlay:
    """PS / Guide button interactive 3D sphere quick menu for Core actions and ROM browser drawer."""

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
        on_save_state: Callable[[int], None] | None = None,
        on_load_state: Callable[[int], bool] | None = None,
        get_state_slot: Callable[[], int] | None = None,
        set_state_slot: Callable[[int], None] | None = None,
        get_themes: Callable[[], list[str]] | None = None,
        get_theme: Callable[[], str] | None = None,
        on_set_theme: Callable[[str], None] | None = None,
        get_corner_rounding: Callable[[], float | int] | None = None,
        set_corner_rounding: Callable[[int], None] | None = None,
        get_widget_borders: Callable[[], bool] | None = None,
        set_widget_borders: Callable[[bool], None] | None = None,
        get_doom_fire: Callable[[], bool] | None = None,
        set_doom_fire: Callable[[bool], None] | None = None,
        get_button_sheets: Callable[[], list[str]] | None = None,
        get_button_sheet: Callable[[], str | None] | None = None,
        set_button_sheet: Callable[[str | None], None] | None = None,
        get_themes_dir: Callable[[], Path] | None = None,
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
        self.on_save_state = on_save_state
        self.on_load_state = on_load_state
        self.get_state_slot = get_state_slot
        self.set_state_slot = set_state_slot
        self.get_themes,self.get_theme,self.on_set_theme = get_themes,get_theme,on_set_theme
        self.get_corner_rounding,self.set_corner_rounding = get_corner_rounding,set_corner_rounding
        self.get_widget_borders,self.set_widget_borders = get_widget_borders,set_widget_borders
        self.get_doom_fire,self.set_doom_fire = get_doom_fire,set_doom_fire
        self.get_button_sheets,self.get_button_sheet,self.set_button_sheet,self.get_themes_dir = get_button_sheets,get_button_sheet,set_button_sheet,get_themes_dir
        self._fb_theme,self._fb_rounding,self._fb_borders,self._fb_doom_fire,self._fb_button_sheet = "Amber CRT",6,True,False,None

        self.active: bool = False
        self._was_paused: bool = False
        self.mode: str = "root"  # "root" (Core/ROMs), "core" (Load Core/Reset Core)
        self.selected_idx: int = 0

        # 3D sphere orientation (yaw, pitch in radians) & right-stick angular velocity
        self.yaw: float = 0.0
        self.pitch: float = 0.42  # Tilted slightly so Top ("Core") faces front initially
        self.rx: int = 0
        self.ry: int = 0
        self._vel_yaw: float = 0.0
        self._vel_pitch: float = 0.0
        self._snapping: bool = False

        self.drawer_kind: str | None = None
        self.drawer_entries: list[tuple[str, Path | str | None, str]] = []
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

    def _cur_slot(self) -> int:
        if callable(self.get_state_slot):
            return int(self.get_state_slot()) % 10
        return 0

    def _cycle_slot(self, delta: int) -> None:
        nxt = (self._cur_slot() + delta) % 10
        if callable(self.set_state_slot):
            self.set_state_slot(nxt)

    def _themes_list(self) -> list[str]:
        return list(self.get_themes()) if callable(self.get_themes) and self.get_themes() else list(DEFAULT_THEMES)
    def _cur_theme(self) -> str:
        v=self.get_theme() if callable(self.get_theme) else None
        return str(v) if v else self._fb_theme
    def _set_theme(self, name: str) -> None:
        self._fb_theme=name
        if callable(self.on_set_theme): self.on_set_theme(name)
    def _cycle_theme(self, delta: int) -> None:
        ts=self._themes_list(); c=self._cur_theme(); i=ts.index(c) if c in ts else 0
        self._set_theme(ts[(i+delta)%len(ts)])
    def _cur_rounding(self) -> int:
        return max(0,min(MAX_CORNER_ROUNDING,int(round(float(self.get_corner_rounding()))))) if callable(self.get_corner_rounding) else self._fb_rounding
    def _adjust_rounding(self, delta: int, *, wrap: bool = False) -> None:
        c=self._cur_rounding(); n=(c+delta)%(MAX_CORNER_ROUNDING+1) if wrap else max(0,min(MAX_CORNER_ROUNDING,c+delta)); self._fb_rounding=n
        if callable(self.set_corner_rounding): self.set_corner_rounding(n)
    def _cur_borders(self) -> bool:
        return bool(self.get_widget_borders()) if callable(self.get_widget_borders) else self._fb_borders
    def _toggle_borders(self) -> None:
        n=not self._cur_borders(); self._fb_borders=n
        if callable(self.set_widget_borders): self.set_widget_borders(n)
    def _cur_doom_fire(self) -> bool:
        return bool(self.get_doom_fire()) if callable(self.get_doom_fire) else self._fb_doom_fire
    def _toggle_doom_fire(self) -> None:
        n=not self._cur_doom_fire(); self._fb_doom_fire=n
        if callable(self.set_doom_fire): self.set_doom_fire(n)
    def _themes_dir(self) -> Path:
        return Path(self.get_themes_dir()) if callable(self.get_themes_dir) else (_vd_data_dir() / "themes")
    def _button_sheets_list(self) -> list[str | None]:
        out: list[str | None]=[None]
        if callable(self.get_button_sheets):
            out+=[str(x) for x in self.get_button_sheets() if x and str(x) not in out]
        elif self._themes_dir().is_dir():
            out+=[f.name for f in sorted(self._themes_dir().iterdir(),key=lambda x:x.name.lower()) if f.is_file() and f.suffix.lower()==".png"]
        return out
    def _cur_button_sheet(self) -> str | None:
        v=self.get_button_sheet() if callable(self.get_button_sheet) else self._fb_button_sheet
        return str(v) if v else None
    def _set_button_sheet(self, sheet: str | None) -> None:
        self._fb_button_sheet=sheet
        if callable(self.set_button_sheet): self.set_button_sheet(sheet)
    def _cycle_button_sheet(self, delta: int) -> None:
        ss=self._button_sheets_list(); c=self._cur_button_sheet(); i=ss.index(c) if c in ss else 0
        self._set_button_sheet(ss[(i+delta)%len(ss)])
    def _adjust_theme_node(self, delta: int, *, wrap_rounding: bool = False) -> None:
        [lambda:self._cycle_theme(delta),lambda:self._adjust_rounding(delta,wrap=wrap_rounding),self._toggle_borders,self._toggle_doom_fire,lambda:self._cycle_button_sheet(delta)][self.selected_idx]() if 0<=self.selected_idx<5 else None
    def _nodes_for_mode(self) -> list[tuple[str, float, float, float]]:
        """Returns (label, x, y, z) unit sphere coordinates for active menu nodes."""
        if self.mode == "core":
            return [
                ("Load Core", 0.0, -0.42, 0.907),
                ("Reset Core", 0.0, 0.42, 0.907),
            ]
        if self.mode == "states":
            s = self._cur_slot()
            return [
                (f"Save State ({s})", 0.0, -0.52, 0.854),
                (f"Slot: {s} (.ss{s})", 0.0, 0.0, 1.0),
                (f"Load State ({s})", 0.0, 0.52, 0.854),
            ]
        # Root sphere: Core & ROMs on front meridian (lon=0), Save States on next meridian gore (lon=+45 deg)
        if self.mode == "theme":
            sh=self._cur_button_sheet()
            return [(f"Theme: {self._cur_theme()}",0.0,-0.62,0.785),(f"Rounding: {self._cur_rounding()} px",0.0,-0.31,0.951),(f"Widget Borders: {chr(79)+chr(78) if self._cur_borders() else chr(79)+chr(70)+chr(70)}",0.0,0.0,1.0),(f"PSX Doom Fire: {chr(79)+chr(78) if self._cur_doom_fire() else chr(79)+chr(70)+chr(70)}",0.0,0.31,0.951),(f"Buttons: {Path(sh).stem if sh else chr(83)+chr(116)+chr(121)+chr(108)+chr(101)+chr(100)}",0.0,0.62,0.785)]
        lon = math.radians(45.0)
        return [("Core",0.0,-0.42,0.907),("ROMs",0.0,0.42,0.907),("Save States",math.sin(lon),0.0,math.cos(lon)),("Theme",-math.sin(lon),0.0,math.cos(lon))]

    def _snap_angles_for_node(self, idx: int) -> tuple[float, float]:
        nodes = self._nodes_for_mode()
        if not nodes:
            return 0.0, 0.0
        _, nx, ny, nz = nodes[idx % len(nodes)]
        # Rotate point (nx, ny, nz) to front pole (0, 0, 1)
        tyaw = -math.atan2(nx, nz)
        z_after_yaw = math.hypot(nx, nz)
        tpitch = math.atan2(ny, z_after_yaw)
        return tyaw, tpitch

    def open(self) -> None:
        if self.active:
            return
        self._was_paused = bool(self.get_paused())
        self.set_paused(True)
        self.active = True
        self.mode = "root"
        self.selected_idx = 0
        self.yaw, self.pitch = self._snap_angles_for_node(0)
        self.rx = 0
        self.ry = 0
        self._vel_yaw = 0.0
        self._vel_pitch = 0.0
        self._snapping = False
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
        self.rx = 0
        self.ry = 0
        self.ly = 0
        self._nav_dir = 0
        if restore_pause:
            self.set_paused(self._was_paused)
        else:
            self.set_paused(False)

    def _populate_roms(self) -> None:
        rdir = Path(self.get_rom_dir())
        entries: list[tuple[str, Path | str | None, str]] = []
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
        entries: list[tuple[str, Path | str | None, str]] = []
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

    def _populate_themes(self) -> None:
        ts=self._themes_list(); self.drawer_entries=[("theme",n,n) for n in ts]; c=self._cur_theme()
        self.drawer_idx=ts.index(c) if c in ts else 0; self._marquee_idx=self.drawer_idx; self._marquee_ts=time.monotonic()
    def _populate_buttons(self) -> None:
        ss=self._button_sheets_list(); self.drawer_entries=[("button_sheet",x,"None (Styled ImGui)" if x is None else x) for x in ss]; c=self._cur_button_sheet()
        self.drawer_idx=ss.index(c) if c in ss else 0; self._marquee_idx=self.drawer_idx; self._marquee_ts=time.monotonic()
    def _open_drawer(self, kind: str) -> None:
        self.drawer_kind = kind
        {"roms":self._populate_roms,"cores":self._populate_cores,"themes":self._populate_themes,"buttons":self._populate_buttons}[kind]()
        self._anim_target = 1.0; self._nav_dir = 0

    def _close_drawer(self) -> None:
        if self.drawer_kind is not None:
            self._anim_target = 0.0
            self._nav_dir = 0

    def _move_nav(self, step: int) -> None:
        if self.drawer_kind is not None and self._anim_target > 0.5:
            if self.drawer_entries:
                self.drawer_idx = (self.drawer_idx + step) % len(self.drawer_entries)
        else:
            nodes = self._nodes_for_mode()
            self.selected_idx = (self.selected_idx + step) % max(1, len(nodes))
            self.rx = 0
            self.ry = 0
            self._vel_yaw = 0.0
            self._vel_pitch = 0.0
            self._snapping = True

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
            if kind in ("up", "dir") and isinstance(path, Path):
                self.set_rom_dir(path); self._populate_roms()
            elif kind in ("core_up", "core_dir") and isinstance(path, Path):
                if callable(self.set_core_dir): self.set_core_dir(path)
                self._populate_cores()
            elif kind == "rom" and isinstance(path, Path):
                self.close(restore_pause=False); self.on_load_rom(path)
            elif kind == "core" and isinstance(path, Path):
                self.close(restore_pause=False); self.on_load_core(path)
            elif kind == "theme" and isinstance(path, str):
                self._set_theme(path); self._close_drawer()
            elif kind == "button_sheet":
                self._set_button_sheet(str(path) if path else None); self._close_drawer()
            return

        if self.mode == "root":
            if self.selected_idx == 1: self._open_drawer("roms")
            else: self.mode={0:"core",2:"states",3:"theme"}[self.selected_idx]; self.selected_idx=0; self.rx=0; self.ry=0; self._snapping=True
        elif self.mode == "core":
            if self.selected_idx == 0:
                self._open_drawer("cores")
            else:
                self.close(restore_pause=False)
                self.on_reset()
        elif self.mode == "states":
            s = self._cur_slot()
            if self.selected_idx == 0:
                self.close(restore_pause=False)
                if callable(self.on_save_state):
                    self.on_save_state(s)
            elif self.selected_idx == 1:
                self._cycle_slot(1)
            else:
                self.close(restore_pause=False)
                if callable(self.on_load_state):
                    self.on_load_state(s)
        elif self.mode == "theme":
            if self.selected_idx == 0: self._open_drawer("themes")
            elif self.selected_idx == 4: self._open_drawer("buttons")
            else: self._adjust_theme_node(1, wrap_rounding=True)

    def _back_action(self) -> None:
        if self.drawer_kind is not None and self._anim_target > 0.5:
            self._close_drawer()
            return
        if self.mode != "root":
            pm=self.mode; self.mode="root"; self.selected_idx=2 if pm=="states" else (3 if pm=="theme" else 0); self.rx=0; self.ry=0; self._snapping=True; return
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
            if button == sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT:
                if self.drawer_kind is not None and self._anim_target > 0.5: pass
                elif self.mode == "states": self._cycle_slot(-1)
                elif self.mode == "theme": self._adjust_theme_node(-1)
                elif self.mode == "root": self.selected_idx=0 if self.selected_idx==2 else (2 if self.selected_idx==3 else 3); self.rx=0; self.ry=0; self._snapping=True
            elif button == sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT:
                if self.drawer_kind is not None and self._anim_target > 0.5: pass
                elif self.mode == "states": self._cycle_slot(1)
                elif self.mode == "theme": self._adjust_theme_node(1)
                elif self.mode == "root": self.selected_idx=0 if self.selected_idx==3 else (3 if self.selected_idx==2 else 2); self.rx=0; self.ry=0; self._snapping=True
            elif button == sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER:
                if self.drawer_kind is not None and self._anim_target > 0.5: self._page_nav(-1)
                elif self.mode == "states": self._cycle_slot(-1)
                elif self.mode == "theme": self._adjust_theme_node(-1)
                else: self._page_nav(-1)
            elif button == sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER:
                if self.drawer_kind is not None and self._anim_target > 0.5: self._page_nav(1)
                elif self.mode == "states": self._cycle_slot(1)
                elif self.mode == "theme": self._adjust_theme_node(1)
                else: self._page_nav(1)
            elif button == sdl2.SDL_CONTROLLER_BUTTON_RIGHTSTICK:
                self._snapping = True
            elif button == sdl2.SDL_CONTROLLER_BUTTON_A:
                self._activate_current()
            elif button in (sdl2.SDL_CONTROLLER_BUTTON_B, sdl2.SDL_CONTROLLER_BUTTON_BACK):
                self._back_action()
        return True

    def handle_axis_event(self, axis: int, val: int) -> bool:
        if not self.active:
            return False
        clamped = max(-32767, min(32767, int(val)))
        if axis == sdl2.SDL_CONTROLLER_AXIS_LEFTY:
            self.ly = clamped
            self._step_stick_nav()
        elif axis == sdl2.SDL_CONTROLLER_AXIS_RIGHTX:
            self.rx = clamped
        elif axis == sdl2.SDL_CONTROLLER_AXIS_RIGHTY:
            self.ry = clamped
            if self.drawer_kind is not None and self._anim_target > 0.5:
                self.ly = clamped
                self._step_stick_nav()
        return True

    def _draw_3d_sphere(
        self,
        dl,
        cx: float,
        cy: float,
        radius: float,
        *,
        bg_col: int,
        ring_col: int,
        acc_rgba: tuple[float, float, float, float],
        brd_rgba: tuple[float, float, float, float],
        nodes: list[tuple[str, float, float, float]] | None = None,
        selected_idx: int = 0,
        drawer_active: bool = False,
    ) -> None:
        self._carved_labels: list[tuple[float,float,float,float,float,float,float,str,bool]] = []
        self._pop_band = None
        carved = self.mode in ("states", "core", "theme")
        sphere_fill = imgui.get_color_u32((brd_rgba[0] * 0.06, brd_rgba[1] * 0.05, brd_rgba[2] * 0.04, 1.0))
        dl.add_circle_filled(imgui.ImVec2(cx, cy), radius, sphere_fill, 72)
        for step_i in range(5, 0, -1):
            frac = step_i / 5.0
            sh_r = radius * (0.28 + 0.68 * frac)
            off_x = -radius * 0.22 * (1.0 - frac)
            off_y = -radius * 0.22 * (1.0 - frac)
            alpha = 0.045 * (1.0 - frac * 0.75)
            glow_col = imgui.get_color_u32((acc_rgba[0], acc_rgba[1], acc_rgba[2], alpha))
            dl.add_circle_filled(imgui.ImVec2(cx + off_x, cy + off_y), sh_r, glow_col, 56)

        back_col = imgui.get_color_u32((brd_rgba[0], brd_rgba[1], brd_rgba[2], 0.16))
        front_col = imgui.get_color_u32((brd_rgba[0], brd_rgba[1], brd_rgba[2], 0.44))
        eq_col = imgui.get_color_u32((acc_rgba[0], acc_rgba[1], acc_rgba[2], 0.48))

        gore_center_deg = 45.0 if (self.mode == "root" and self.selected_idx == 2) else (-45.0 if (self.mode == "root" and self.selected_idx == 3) else 0.0)
        half_deg = 24.0 if carved else 18.0
        g_left = math.radians(gore_center_deg - half_deg)
        g_right = math.radians(gore_center_deg + half_deg)

        def _in_carved_opening(ux: float, uy: float, uz: float) -> bool:
            if not carved or uz <= 0.0:
                return False
            lon = math.atan2(ux, uz)
            return g_left < lon < g_right

        segs = 64
        for lat_deg in (-60.0, -30.0, 0.0, 30.0, 60.0):
            lat = math.radians(lat_deg)
            y0 = math.sin(lat)
            r_ring = math.cos(lat)
            is_eq = abs(lat_deg) < 1e-3
            for i in range(segs):
                a0 = 2.0 * math.pi * i / segs
                a1 = 2.0 * math.pi * (i + 1) / segs
                ux0, uz0 = r_ring * math.cos(a0), r_ring * math.sin(a0)
                ux1, uz1 = r_ring * math.cos(a1), r_ring * math.sin(a1)
                mx, mz = 0.5 * (ux0 + ux1), 0.5 * (uz0 + uz1)
                if _in_carved_opening(mx, y0, mz):
                    continue
                x0, y0a, z0 = _rot_yx(ux0, y0, uz0, self.yaw, self.pitch)
                x1, y1a, z1 = _rot_yx(ux1, y0, uz1, self.yaw, self.pitch)
                z_mid = 0.5 * (z0 + z1)
                if z_mid < 0.0:
                    continue
                col = (eq_col if is_eq else front_col) if z_mid >= 0.0 else back_col
                thick = (1.6 if is_eq else 1.1) if z_mid >= 0.0 else 0.8
                dl.add_line(
                    imgui.ImVec2(cx + x0 * radius, cy + y0a * radius),
                    imgui.ImVec2(cx + x1 * radius, cy + y1a * radius),
                    col,
                    thick,
                )

        for lon_deg in range(0, 180, 30):
            lon = math.radians(lon_deg)
            cl, sl = math.cos(lon), math.sin(lon)
            for i in range(segs):
                a0 = 2.0 * math.pi * i / segs
                a1 = 2.0 * math.pi * (i + 1) / segs
                ux0, uy0, uz0 = math.cos(a0) * cl, math.sin(a0), math.cos(a0) * sl
                ux1, uy1, uz1 = math.cos(a1) * cl, math.sin(a1), math.cos(a1) * sl
                if _in_carved_opening(0.5 * (ux0 + ux1), 0.5 * (uy0 + uy1), 0.5 * (uz0 + uz1)):
                    continue
                x0, y0a, z0 = _rot_yx(ux0, uy0, uz0, self.yaw, self.pitch)
                x1, y1a, z1 = _rot_yx(ux1, uy1, uz1, self.yaw, self.pitch)
                z_mid = 0.5 * (z0 + z1)
                if z_mid < 0.0:
                    continue
                col = front_col if z_mid >= 0.0 else back_col
                dl.add_line(
                    imgui.ImVec2(cx + x0 * radius, cy + y0a * radius),
                    imgui.ImVec2(cx + x1 * radius, cy + y1a * radius),
                    col,
                    1.0 if z_mid >= 0.0 else 0.75,
                )

        gore_edge = imgui.get_color_u32((acc_rgba[0], acc_rgba[1], acc_rgba[2], 0.92 if carved else 0.55))
        if not carved:
            gore_fill = imgui.get_color_u32((acc_rgba[0], acc_rgba[1], acc_rgba[2], 0.14))
            for gi in range(24):
                lat0 = -0.5 * math.pi + math.pi * gi / 24.0
                lat1 = -0.5 * math.pi + math.pi * (gi + 1) / 24.0
                c0, s0 = math.cos(lat0), math.sin(lat0)
                c1, s1 = math.cos(lat1), math.sin(lat1)
                p00 = _rot_yx(c0 * math.sin(g_left), s0, c0 * math.cos(g_left), self.yaw, self.pitch)
                p01 = _rot_yx(c0 * math.sin(g_right), s0, c0 * math.cos(g_right), self.yaw, self.pitch)
                p11 = _rot_yx(c1 * math.sin(g_right), s1, c1 * math.cos(g_right), self.yaw, self.pitch)
                p10 = _rot_yx(c1 * math.sin(g_left), s1, c1 * math.cos(g_left), self.yaw, self.pitch)
                if (p00[2] + p01[2] + p11[2] + p10[2]) > 0.0:
                    dl.add_convex_poly_filled(
                        [
                            imgui.ImVec2(cx + p00[0] * radius, cy + p00[1] * radius),
                            imgui.ImVec2(cx + p01[0] * radius, cy + p01[1] * radius),
                            imgui.ImVec2(cx + p11[0] * radius, cy + p11[1] * radius),
                            imgui.ImVec2(cx + p10[0] * radius, cy + p10[1] * radius),
                        ],
                        gore_fill,
                    )
            for g_lon in (g_left, g_right):
                sl_g, cl_g = math.sin(g_lon), math.cos(g_lon)
                edge_pts: list[imgui.ImVec2] = []
                for gi in range(41):
                    a = -0.5 * math.pi + math.pi * gi / 40.0
                    x0, y0a, z0 = _rot_yx(math.cos(a) * sl_g, math.sin(a), math.cos(a) * cl_g, self.yaw, self.pitch)
                    if z0 > 0.02:
                        edge_pts.append(imgui.ImVec2(cx + x0 * radius, cy + y0a * radius))
                if len(edge_pts) >= 4:
                    dl.add_polyline(edge_pts, gore_edge, 1.6, 0)
        else:
            sl_l, cl_l = math.sin(g_left), math.cos(g_left)
            sl_r, cl_r = math.sin(g_right), math.cos(g_right)

            # Rotated basis vectors for meridians (M_L, M_R), pole (P), and inward wall normals (n_L, n_R)
            e_l = _rot_yx(sl_l, 0.0, cl_l, self.yaw, self.pitch)
            e_r = _rot_yx(sl_r, 0.0, cl_r, self.yaw, self.pitch)
            pole = _rot_yx(0.0, 1.0, 0.0, self.yaw, self.pitch)
            n_l = _rot_yx(cl_l, 0.0, -sl_l, self.yaw, self.pitch)
            n_r = _rot_yx(-cl_r, 0.0, sl_r, self.yaw, self.pitch)

            wall_l_solid = imgui.get_color_u32(
                (0.08 + acc_rgba[0] * 0.20, 0.08 + acc_rgba[1] * 0.20, 0.08 + acc_rgba[2] * 0.20, 1.0)
            )
            wall_r_solid = imgui.get_color_u32(
                (0.13 + acc_rgba[0] * 0.30, 0.13 + acc_rgba[1] * 0.30, 0.13 + acc_rgba[2] * 0.30, 1.0)
            )
            gore_edge_back = imgui.get_color_u32((acc_rgba[0], acc_rgba[1], acc_rgba[2], 0.48))
            axis_edge = imgui.get_color_u32((acc_rgba[0], acc_rgba[1], acc_rgba[2], 0.65))
            arc_steps = 40

            def _sample_meridian(
                e_vec: tuple[float, float, float],
                a0: float,
                a1: float,
                steps: int = arc_steps,
            ) -> list[tuple[imgui.ImVec2, float]]:
                out: list[tuple[imgui.ImVec2, float]] = []
                for gi in range(steps + 1):
                    a = a0 + (a1 - a0) * gi / steps
                    ca, sa = math.cos(a), math.sin(a)
                    px = ca * e_vec[0] + sa * pole[0]
                    py = ca * e_vec[1] + sa * pole[1]
                    pz = ca * e_vec[2] + sa * pole[2]
                    out.append((imgui.ImVec2(cx + px * radius, cy + py * radius), pz))
                return out

            def _draw_depth_edge(samples: list[tuple[imgui.ImVec2, float]]) -> None:
                front_run: list[imgui.ImVec2] = []
                back_run: list[imgui.ImVec2] = []
                for pt, pz in samples:
                    if pz >= 0.0:
                        if len(back_run) >= 2:
                            dl.add_polyline(back_run, gore_edge_back, 1.4, 0)
                        back_run = [pt]
                        front_run.append(pt)
                    else:
                        if len(front_run) >= 2:
                            dl.add_polyline(front_run, gore_edge, 2.2, 0)
                        front_run = [pt]
                        back_run.append(pt)
                if len(back_run) >= 2:
                    dl.add_polyline(back_run, gore_edge_back, 1.4, 0)
                if len(front_run) >= 2:
                    dl.add_polyline(front_run, gore_edge, 2.2, 0)

            def _draw_occluded_single_wall(
                e_self: tuple[float, float, float],
                e_occ: tuple[float, float, float],
                n_self: tuple[float, float, float],
                n_occ: tuple[float, float, float],
                fill_col: int,
            ) -> None:
                # Mirror-plane test clips the visible wall (M_self) against the occluding front crust (M_occ)
                n_occ_m = (n_occ[0], n_occ[1], -n_occ[2])
                n_self_m = (-n_self[0], -n_self[1], n_self[2])
                self_range = _front_lat_range(_dot3(n_occ_m, e_self), _dot3(n_occ_m, pole))
                occ_range = _front_lat_range(_dot3(n_self_m, e_occ), _dot3(n_self_m, pole))
                if self_range is None or occ_range is None:
                    return
                if (self_range[1] - self_range[0]) < 1e-4 or (occ_range[1] - occ_range[0]) < 1e-4:
                    return
                self_samples = _sample_meridian(e_self, self_range[0], self_range[1])
                occ_samples = _sample_meridian(e_occ, occ_range[0], occ_range[1])
                poly = _clean_poly_cw(
                    [pt for pt, _ in self_samples] + [pt for pt, _ in reversed(occ_samples)]
                )
                if poly:
                    dl.add_concave_poly_filled(poly, fill_col)
                if nodes:
                    self._draw_carved_bands(dl,cx,cy,radius,e_l,e_r,pole,n_l,n_r,l_facing,r_facing,acc_rgba,nodes,selected_idx,drawer_active)
                _draw_depth_edge(self_samples)
                dl.add_polyline([pt for pt, _ in occ_samples], gore_edge, 2.2, 0)

            l_facing = n_l[2] > 1e-4
            r_facing = n_r[2] > 1e-4

            if l_facing and r_facing:
                # Both inner walls face the camera: neither wall nor the central axis is occluded by the shell
                half_pi = 0.5 * math.pi
                left_samples = _sample_meridian(e_l, -half_pi, half_pi)
                right_samples = _sample_meridian(e_r, -half_pi, half_pi)
                axis_pts = [
                    imgui.ImVec2(cx + pole[0] * math.sin(a) * radius, cy + pole[1] * math.sin(a) * radius)
                    for a in (-half_pi + math.pi * gi / arc_steps for gi in range(arc_steps + 1))
                ]
                poly_l = _clean_poly_cw([pt for pt, _ in left_samples] + list(reversed(axis_pts)))
                poly_r = _clean_poly_cw(axis_pts + [pt for pt, _ in reversed(right_samples)])
                if poly_l:
                    dl.add_convex_poly_filled(poly_l, wall_l_solid)
                if poly_r:
                    dl.add_convex_poly_filled(poly_r, wall_r_solid)
                if nodes:
                    self._draw_carved_bands(dl,cx,cy,radius,e_l,e_r,pole,n_l,n_r,l_facing,r_facing,acc_rgba,nodes,selected_idx,drawer_active)
                _draw_depth_edge(left_samples)
                _draw_depth_edge(right_samples)
                dl.add_polyline(axis_pts, axis_edge, 1.3, 0)
            elif l_facing:
                _draw_occluded_single_wall(e_l, e_r, n_l, n_r, wall_l_solid)
            elif r_facing:
                _draw_occluded_single_wall(e_r, e_l, n_r, n_l, wall_r_solid)

        dl.add_circle(imgui.ImVec2(cx, cy), radius, ring_col, 72, 2.0)

    def _draw_carved_bands(self,dl,cx,cy,radius,e_l,e_r,pole,n_l,n_r,l_facing,r_facing,acc_rgba,nodes,selected_idx,drawer_active) -> None:
        dlat = 0.16 if self.mode == "core" else (0.14 if self.mode == "states" else 0.12)
        dim_l = imgui.get_color_u32((0.0,0.0,0.0,0.34))
        dim_r = imgui.get_color_u32((0.0,0.0,0.0,0.18))
        e_dim = imgui.get_color_u32((acc_rgba[0],acc_rgba[1],acc_rgba[2],0.32))
        self._carved_ctx = (cx,cy,radius,e_l,e_r,pole,n_l,n_r,l_facing,r_facing,dlat,24.0)
        self._pop_band = None
        def _wp(ev,t,lat):
            ca,sa=math.cos(lat),math.sin(lat)
            return (t*ca*ev[0]+sa*pole[0],t*ca*ev[1]+sa*pole[1],t*ca*ev[2]+sa*pole[2])
        def _iv(pt):
            return imgui.ImVec2(cx+pt[0]*radius,cy+pt[1]*radius)
        def _mint(es,no,lat):
            def _v(t):
                px,py,_=_wp(es,t,lat)
                fz=math.sqrt(max(0.0,1.0-px*px-py*py))
                return (no[0]*px+no[1]*py+no[2]*fz)>=-1e-6
            if not _v(1.0): return None
            if _v(0.0): return 0.0
            lo,hi=0.0,1.0
            for _ in range(10):
                mm=0.5*(lo+hi)
                if _v(mm): hi=mm
                else: lo=mm
            return hi
        n_front=_rot_yx(0.0,0.0,1.0,self.yaw,self.pitch)
        for idx,(label,_ux,uy,uz) in enumerate(nodes):
            if drawer_active and ((self.drawer_kind=="cores" and idx==0) or (self.drawer_kind=="themes" and idx==0) or (self.drawer_kind=="buttons" and idx==4)):
                continue
            lc=math.asin(max(-0.95,min(0.95,uy)))
            l0,l1=lc-dlat,lc+dlat
            is_sel=(not drawer_active) and (idx==selected_idx)
            rz_c=_rot_yx(0.0,uy,uz,self.yaw,self.pitch)[2]
            if is_sel:
                if n_front[2]>0.02:
                    self._pop_band=(lc,l0,l1,rz_c,label,n_front[2])
                continue
            if l_facing and r_facing:
                rl0,rl1=_iv(_wp(e_l,1.0,l0)),_iv(_wp(e_l,1.0,l1))
                rr0,rr1=_iv(_wp(e_r,1.0,l0)),_iv(_wp(e_r,1.0,l1))
                ax0,ax1=_iv(_wp(e_l,0.0,l0)),_iv(_wp(e_l,0.0,l1))
                dl.add_convex_poly_filled([rl0,ax0,ax1,rl1],dim_l)
                dl.add_convex_poly_filled([ax0,rr0,rr1,ax1],dim_r)
                dl.add_polyline([rl0,ax0,rr0],e_dim,1.0,0)
                dl.add_polyline([rl1,ax1,rr1],e_dim,1.0,0)
                self._carved_labels.append((lc,l0,l1,rz_c,label,False,0.0))
            else:
                es,no,fl=(e_l,n_r,dim_l) if l_facing else (e_r,n_l,dim_r)
                rows=[]
                for si in range(5):
                    la=l0+(l1-l0)*si/4.0
                    tm=_mint(es,no,la)
                    if tm is not None:
                        rows.append((_iv(_wp(es,1.0,la)),_iv(_wp(es,tm,la))))
                if len(rows)>=2:
                    poly=_clean_poly_cw([o for o,_ in rows]+[i for _,i in reversed(rows)])
                    if poly:
                        dl.add_concave_poly_filled(poly,fl)
                    dl.add_line(rows[0][0],rows[0][1],e_dim,1.0)
                    dl.add_line(rows[-1][0],rows[-1][1],e_dim,1.0)
                tmc=_mint(es,no,lc)
                if tmc is not None and len(rows)>=2:
                    self._carved_labels.append((lc,l0,l1,rz_c,label,False,tmc))

    def _draw_popped_band(self,dl,acc_rgba) -> None:
        pb=getattr(self,"_pop_band",None)
        ctx=getattr(self,"_carved_ctx",None)
        if not pb or not ctx:
            return
        cx,cy,radius,e_l,e_r,pole,n_l,n_r,l_facing,r_facing,dlat,half_deg=ctx
        lc,l0,l1,rz_c,label,nfz=pb
        def _wp3(ev,t,lat):
            ca,sa=math.cos(lat),math.sin(lat)
            return (t*ca*ev[0]+sa*pole[0],t*ca*ev[1]+sa*pole[1],t*ca*ev[2]+sa*pole[2])
        def _pt(ev,t,lat):
            px,py,_=_wp3(ev,t,lat)
            return imgui.ImVec2(cx+px*radius,cy+py*radius)
        def _mint(es,no,lat):
            def _v(t):
                px,py,_=_wp3(es,t,lat)
                fz=math.sqrt(max(0.0,1.0-px*px-py*py))
                return (no[0]*px+no[1]*py+no[2]*fz)>=-1e-6
            if not _v(1.0): return None
            if _v(0.0): return 0.0
            lo,hi=0.0,1.0
            for _ in range(12):
                mm=0.5*(lo+hi)
                if _v(mm): hi=mm
                else: lo=mm
            return hi
        def _occ_arc(e_occ,p_in,cap_lat,n_seg=12):
            fz=math.sqrt(max(0.0,1.0-p_in[0]*p_in[0]-p_in[1]*p_in[1]))
            dot_p=max(-1.0,min(1.0,p_in[0]*pole[0]+p_in[1]*pole[1]+fz*pole[2]))
            la_in=math.asin(dot_p)
            return [_pt(e_occ,1.0,la_in+(cap_lat-la_in)*i/n_seg) for i in range(n_seg+1)]
        front_col=imgui.get_color_u32((0.08+acc_rgba[0]*0.30,0.08+acc_rgba[1]*0.30,0.08+acc_rgba[2]*0.30,1.0))
        cap_col=imgui.get_color_u32((0.06+acc_rgba[0]*0.22,0.06+acc_rgba[1]*0.22,0.06+acc_rgba[2]*0.22,1.0))
        e_sel=imgui.get_color_u32((acc_rgba[0],acc_rgba[1],acc_rgba[2],1.0))
        e_cap=imgui.get_color_u32((acc_rgba[0],acc_rgba[1],acc_rgba[2],0.68))
        e_lip=imgui.get_color_u32((acc_rgba[0],acc_rgba[1],acc_rgba[2],0.92))
        if abs(pole[2])>1e-4:
            cap_lat=l0 if pole[2]<0.0 else l1
            pl,pr=_pt(e_l,1.0,cap_lat),_pt(e_r,1.0,cap_lat)
            if l_facing and r_facing:
                pin=_pt(e_l,0.0,cap_lat)
                cp=_clean_poly_cw([pl,pr,pin])
                if cp: dl.add_convex_poly_filled(cp,cap_col)
                dl.add_line(pl,pin,e_cap,1.2)
                dl.add_line(pin,pr,e_cap,1.2)
            elif l_facing:
                tm=_mint(e_l,n_r,cap_lat)
                if tm is not None:
                    p3=_wp3(e_l,tm,cap_lat)
                    pin=_pt(e_l,tm,cap_lat)
                    arc=_occ_arc(e_r,p3,cap_lat)
                    cp=_clean_poly_cw([pl]+list(reversed(arc)))
                    if cp: dl.add_concave_poly_filled(cp,cap_col)
                    dl.add_line(pl,pin,e_cap,1.2)
                    for i in range(len(arc)-1):
                        dl.add_line(arc[i],arc[i+1],e_lip,2.2)
            elif r_facing:
                tm=_mint(e_r,n_l,cap_lat)
                if tm is not None:
                    p3=_wp3(e_r,tm,cap_lat)
                    pin=_pt(e_r,tm,cap_lat)
                    arc=_occ_arc(e_l,p3,cap_lat)
                    cp=_clean_poly_cw(arc+[pr])
                    if cp: dl.add_concave_poly_filled(cp,cap_col)
                    dl.add_line(pin,pr,e_cap,1.2)
                    for i in range(len(arc)-1):
                        dl.add_line(arc[i],arc[i+1],e_lip,2.2)
        steps=6
        l_edge=[_pt(e_l,1.0,l0+(l1-l0)*i/steps) for i in range(steps+1)]
        r_edge=[_pt(e_r,1.0,l0+(l1-l0)*i/steps) for i in range(steps+1)]
        fq=_clean_poly_cw(l_edge+list(reversed(r_edge)))
        if fq:
            dl.add_convex_poly_filled(fq,front_col)
        dl.add_line(l_edge[0],r_edge[0],e_sel,2.0)
        dl.add_line(l_edge[-1],r_edge[-1],e_sel,2.0)
        for i in range(steps):
            dl.add_line(l_edge[i],l_edge[i+1],e_sel,2.0)
            dl.add_line(r_edge[i],r_edge[i+1],e_sel,2.0)

    def _draw_carved_text(self,dl,acc_rgba,txt_v,*,selected_only:bool=False) -> None:
        ctx=getattr(self,"_carved_ctx",None)
        if not ctx:
            return
        cx,cy,radius,e_l,e_r,pole,n_l,n_r,l_facing,r_facing,dlat,half_deg=ctx
        font=imgui.get_font()
        base_fs=max(1.0,float(imgui.get_font_size()))
        baked=font.get_font_baked(base_fs) if hasattr(font,"get_font_baked") else None
        g_src=float(getattr(baked,"size",None) or getattr(font,"font_size",base_fs) or base_fs)
        find_g=baked.find_glyph if (baked is not None and hasattr(baked,"find_glyph")) else (font.find_glyph if hasattr(font,"find_glyph") else None)
        use_quad=bool(find_g and hasattr(dl,"prim_reserve") and hasattr(dl,"prim_quad_uv"))
        sin_h=math.sin(math.radians(half_deg))
        def _pt(ev,t,lat):
            ca,sa=math.cos(lat),math.sin(lat)
            return imgui.ImVec2(cx+(t*ca*ev[0]+sa*pole[0])*radius,cy+(t*ca*ev[1]+sa*pole[1])*radius)
        if selected_only:
            pb=getattr(self,"_pop_band",None)
            if not pb: return
            lc,l0,l1,rz_c,label,nfz=pb
            pl0,pl1=_pt(e_l,1.0,l0),_pt(e_l,1.0,l1)
            pr0,pr1=_pt(e_r,1.0,l0),_pt(e_r,1.0,l1)
            proj_h=min(math.hypot(pl1.x-pl0.x,pl1.y-pl0.y),math.hypot(pr1.x-pr0.x,pr1.y-pr0.y))
            hfade=max(0.0,min(1.0,(proj_h-6.0)/10.0))
            fade=max(0.0,min(1.0,(nfz-0.02)/0.22))*hfade
            if fade<=0.02: return
            cr,cg,cb=min(1.0,acc_rgba[0]*0.25+txt_v.x*0.82),min(1.0,acc_rgba[1]*0.25+txt_v.y*0.82),min(1.0,acc_rgba[2]*0.25+txt_v.z*0.82)
            col=imgui.get_color_u32((cr,cg,cb,fade))
            full_w=max(1.0,2.0*sin_h*math.cos(lc)*radius)
            band_h=max(1.0,(l1-l0)*radius)
            def _fpt(u,v):
                lat=l0+(l1-l0)*v
                pl=_pt(e_l,1.0,lat); pr=_pt(e_r,1.0,lat)
                return imgui.ImVec2(pl.x+(pr.x-pl.x)*u,pl.y+(pr.y-pl.y)*u)
            if not use_quad:
                cp=_fpt(0.5,0.5); bsz=imgui.calc_text_size(label)
                dl.add_text(imgui.ImVec2(cp.x-bsz.x*0.5,cp.y-bsz.y*0.5),col,label)
                return
            glyphs=[]; total_adv=0.0
            for ch in label:
                g=find_g(ord(ch))
                if g is None: continue
                glyphs.append(g); total_adv+=float(g.advance_x)
            if not glyphs or total_adv<=0.0: return
            g_sc=min((base_fs*1.12)/max(1.0,g_src),(full_w*0.90)/total_adv,(band_h*0.76)/max(1.0,g_src))
            if g_sc*g_src<6.0: return
            pen=-0.5*total_adv*g_sc
            for g in glyphs:
                adv=float(g.advance_x)*g_sc
                vis=bool(getattr(g,"visible",True))
                gx0,gx1,gy0,gy1=float(g.x0),float(g.x1),float(g.y0),float(g.y1)
                if vis and gx1>gx0+0.01 and gy1>gy0+0.01:
                    u0=0.5+(pen+gx0*g_sc)/full_w; u1=0.5+(pen+gx1*g_sc)/full_w
                    if u1>0.02 and u0<0.98:
                        gu0,gu1,gv0,gv1=float(g.u0),float(g.u1),float(g.v0),float(g.v1)
                        if u0<0.02:
                            fr=(0.02-u0)/max(1e-6,u1-u0); gu0=gu0+(gu1-gu0)*fr; u0=0.02
                        if u1>0.98:
                            fr=(0.98-u0)/max(1e-6,u1-u0); gu1=gu0+(gu1-gu0)*fr; u1=0.98
                        v0=max(0.05,min(0.95,0.5+((gy0-0.5*g_src)*g_sc)/band_h))
                        v1=max(0.05,min(0.95,0.5+((gy1-0.5*g_src)*g_sc)/band_h))
                        dl.prim_reserve(6,4)
                        dl.prim_quad_uv(_fpt(u0,v0),_fpt(u1,v0),_fpt(u1,v1),_fpt(u0,v1),imgui.ImVec2(gu0,gv0),imgui.ImVec2(gu1,gv0),imgui.ImVec2(gu1,gv1),imgui.ImVec2(gu0,gv1),col)
                pen+=adv
            return
        if not self._carved_labels:
            return
        for lc,l0,l1,rz_c,label,_is_sel,tmc in self._carved_labels:
            if rz_c<-0.05: continue
            wall_w=max(1.0,sin_h*math.cos(lc)*radius)
            band_h=max(1.0,(l1-l0)*radius)
            depth_t=(rz_c+1.0)*0.5
            alpha=(0.38+0.54*(depth_t**1.2))*0.86
            col_l=imgui.get_color_u32((txt_v.x*0.84,txt_v.y*0.84,txt_v.z*0.84,alpha))
            col_r=imgui.get_color_u32((txt_v.x,txt_v.y,txt_v.z,alpha))
            if not use_quad:
                ap=_pt(e_l,0.0,lc); bsz=imgui.calc_text_size(label)
                dl.add_text(imgui.ImVec2(ap.x-bsz.x*0.5,ap.y-bsz.y*0.5),col_r,label)
                continue
            glyphs=[]; total_adv=0.0
            for ch in label:
                g=find_g(ord(ch))
                if g is None: continue
                glyphs.append(g); total_adv+=float(g.advance_x)
            if not glyphs or total_adv<=0.0: continue
            g_sc=min(base_fs/max(1.0,g_src),(2.0*wall_w*0.88)/total_adv,(band_h*0.68)/max(1.0,g_src))
            if g_sc*g_src<6.5: continue
            pen=-0.5*total_adv*g_sc
            def _emit(ev,s0,s1,v0,v1,u0,u1,gv0,gv1,col,is_left):
                if s1<=s0: return
                if is_left:
                    t0,t1=-s1/wall_w,-s0/wall_w
                    if t1<=tmc or t0>=1.0: return
                    if t0<tmc:
                        fr=(tmc-t0)/max(1e-6,t1-t0); u1=u1+(u0-u1)*fr; t0=tmc
                    if t1>1.0:
                        fr=(1.0-t0)/max(1e-6,t1-t0); u0=u1+(u0-u1)*fr; t1=1.0
                    la0,la1=l0+(l1-l0)*v0,l0+(l1-l0)*v1
                    p0,p1,p2,p3=_pt(ev,t1,la0),_pt(ev,t0,la0),_pt(ev,t0,la1),_pt(ev,t1,la1)
                else:
                    t0,t1=s0/wall_w,s1/wall_w
                    if t1<=tmc or t0>=1.0: return
                    if t0<tmc:
                        fr=(tmc-t0)/max(1e-6,t1-t0); u0=u0+(u1-u0)*fr; t0=tmc
                    if t1>1.0:
                        fr=(1.0-t0)/max(1e-6,t1-t0); u1=u0+(u1-u0)*fr; t1=1.0
                    la0,la1=l0+(l1-l0)*v0,l0+(l1-l0)*v1
                    p0,p1,p2,p3=_pt(ev,t0,la0),_pt(ev,t1,la0),_pt(ev,t1,la1),_pt(ev,t0,la1)
                dl.prim_reserve(6,4)
                dl.prim_quad_uv(p0,p1,p2,p3,imgui.ImVec2(u0,gv0),imgui.ImVec2(u1,gv0),imgui.ImVec2(u1,gv1),imgui.ImVec2(u0,gv1),col)
            for g in glyphs:
                adv=float(g.advance_x)*g_sc
                vis=bool(getattr(g,"visible",True))
                gx0,gx1,gy0,gy1=float(g.x0),float(g.x1),float(g.y0),float(g.y1)
                if vis and gx1>gx0+0.01 and gy1>gy0+0.01:
                    s0,s1=pen+gx0*g_sc,pen+gx1*g_sc
                    v0=max(0.04,min(0.96,0.5+((gy0-0.5*g_src)*g_sc)/band_h))
                    v1=max(0.04,min(0.96,0.5+((gy1-0.5*g_src)*g_sc)/band_h))
                    u0,u1,gv0,gv1=float(g.u0),float(g.u1),float(g.v0),float(g.v1)
                    if s0<0.0 and s1>0.0:
                        fm=(-s0)/max(1e-6,s1-s0); um=u0+(u1-u0)*fm
                        if l_facing: _emit(e_l,s0,0.0,v0,v1,u0,um,gv0,gv1,col_l,True)
                        if r_facing: _emit(e_r,0.0,s1,v0,v1,um,u1,gv0,gv1,col_r,False)
                    elif s1<=0.0:
                        if l_facing: _emit(e_l,s0,s1,v0,v1,u0,u1,gv0,gv1,col_l,True)
                    else:
                        if r_facing: _emit(e_r,s0,s1,v0,v1,u0,u1,gv0,gv1,col_r,False)
                pen+=adv

    def render(self, *, accent_rgba: tuple[float, float, float, float] = (0.35, 0.85, 1.0, 1.0), ui=None) -> None:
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
        drawer_active = bool(self.drawer_kind is not None and ease > 0.001)

        nodes = self._nodes_for_mode()
        stick_mag = math.hypot(self.rx, self.ry)
        if not drawer_active and stick_mag >= STICK_DEADZONE:
            self._snapping = False
            nx = self.rx / 32767.0
            ny = self.ry / 32767.0
            self._vel_yaw = nx * 2.8
            self._vel_pitch = -ny * 2.4
            self.yaw += self._vel_yaw * dt
            self.pitch = max(-1.25, min(1.25, self.pitch + self._vel_pitch * dt))
            if self.mode == "root":
                best_i = self.selected_idx
                best_z = -2.0
                for idx, (_, ux, uy, uz) in enumerate(nodes):
                    _, _, rz = _rot_yx(ux, uy, uz, self.yaw, self.pitch)
                    if rz > best_z:
                        best_z = rz
                        best_i = idx
                self.selected_idx = best_i
        elif self._snapping:
            tyaw, tpitch = self._snap_angles_for_node(self.selected_idx)
            dyaw = (tyaw - self.yaw + math.pi) % (2.0 * math.pi) - math.pi
            dpitch = tpitch - self.pitch
            blend = min(1.0, dt * 11.0)
            self.yaw += dyaw * blend
            self.pitch += dpitch * blend
            if abs(dyaw) < 0.005 and abs(dpitch) < 0.005:
                self.yaw = tyaw
                self.pitch = tpitch
                self._snapping = False

        disp_w = max(1.0, float(io.display_size.x))
        disp_h = max(1.0, float(io.display_size.y))
        cx = disp_w * 0.5
        cy = disp_h * 0.5

        outer_r = min(245.0, min(disp_w * 0.36, (disp_h - 72.0) * 0.36))
        inner_r = 28.0
        is_down_drawer = self.drawer_kind in ("roms", "themes", "buttons")
        if is_down_drawer and ease > 0.001:
            outer_r = min(outer_r, disp_h * 0.25)
            cy = max(outer_r + 18.0, disp_h * 0.31)
        elif self.drawer_kind == "cores" and ease > 0.001:
            outer_r = min(outer_r, disp_h * 0.25)
            cy = min(disp_h - outer_r - 42.0, disp_h * 0.69)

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

        _gl_ok = False
        if self.mode in ("states", "core", "theme"):
            if getattr(self, "_sphere_gl", None) is None:
                from .sphere_gl import SphereGLRenderer
                self._sphere_gl = SphereGLRenderer()
            _tid, _dh = self._sphere_gl.render_carved(
                outer_r=outer_r, yaw=self.yaw, pitch=self.pitch, mode=self.mode,
                nodes=nodes, selected_idx=self.selected_idx,
                drawer_active=drawer_active, drawer_kind=self.drawer_kind,
                acc_rgba=accent_rgba,
                brd_rgba=(brd_v.x, brd_v.y, brd_v.z, brd_v.w),
                txt_rgba=(txt_v.x, txt_v.y, txt_v.z, 1.0),
                ui_obj=ui,
            )
            if _tid:
                dl.add_image(
                    imgui.ImTextureRef(int(_tid)),
                    imgui.ImVec2(cx - _dh, cy - _dh),
                    imgui.ImVec2(cx + _dh, cy + _dh),
                    imgui.ImVec2(0.0, 1.0),
                    imgui.ImVec2(1.0, 0.0),
                )
                _gl_ok = True
        if not _gl_ok:
            self._draw_3d_sphere(
                dl,
                cx,
                cy,
                outer_r,
                bg_col=bg_col,
                ring_col=ring_col,
                acc_rgba=accent_rgba,
                brd_rgba=(brd_v.x, brd_v.y, brd_v.z, brd_v.w),
                nodes=nodes,
                selected_idx=self.selected_idx,
                drawer_active=drawer_active,
            )

        projected: list[tuple[float, int, str, float, float]] = []
        for idx, (label, ux, uy, uz) in enumerate(nodes):
            rx3, ry3, rz3 = _rot_yx(ux, uy, uz, self.yaw, self.pitch)
            node_scale = 0.68 if self.mode == "theme" else (0.64 if self.mode in ("states", "core") else 0.78)
            projected.append((rz3, idx, label, cx + rx3 * outer_r * node_scale, cy + ry3 * outer_r * node_scale))
        projected.sort(key=lambda item: item[0])

        gore_c = math.radians(45.0 if (self.mode == "root" and self.selected_idx == 2) else (-45.0 if (self.mode == "root" and self.selected_idx == 3) else 0.0))
        wedge_open_z = _rot_yx(math.sin(gore_c), 0.0, math.cos(gore_c), self.yaw, self.pitch)[2]
        if not _gl_ok and self.mode in ("states", "core", "theme"):
            self._draw_carved_text(dl, accent_rgba, txt_v, selected_only=False)
            self._draw_popped_band(dl, accent_rgba)
            self._draw_carved_text(dl, accent_rgba, txt_v, selected_only=True)
            dl.add_circle(imgui.ImVec2(cx, cy), outer_r, ring_col, 72, 2.0)
        for rz3, idx, label, sx, sy in (() if self.mode in ("states", "core", "theme") else projected):
            if self.mode in ("states", "core", "theme") and wedge_open_z <= 0.18:
                continue
            if rz3 < -0.05:
                continue
            if drawer_active and ((self.drawer_kind == "cores" and idx == 0) or (self.drawer_kind == "roms" and idx == 1) or (self.drawer_kind == "themes" and idx == 0) or (self.drawer_kind == "buttons" and idx == 4)):
                continue
            depth_t = (rz3 + 1.0) * 0.5
            is_sel = (not drawer_active) and (idx == self.selected_idx)
            alpha = 0.30 + 0.70 * (depth_t ** 1.4)
            sz = imgui.calc_text_size(label)
            pad_x = 18.0 if is_sel else 13.0
            pad_y = 8.0 if is_sel else 6.0
            pill_bg = imgui.get_color_u32((win_v.x, win_v.y, win_v.z, 0.88 * alpha))
            pill_brd = (
                imgui.get_color_u32((accent_rgba[0], accent_rgba[1], accent_rgba[2], alpha))
                if is_sel
                else imgui.get_color_u32((brd_v.x, brd_v.y, brd_v.z, 0.65 * alpha))
            )
            lbl_col = (
                imgui.get_color_u32((accent_rgba[0], accent_rgba[1], accent_rgba[2], alpha))
                if is_sel
                else imgui.get_color_u32((txt_v.x, txt_v.y, txt_v.z, alpha))
            )
            p0 = imgui.ImVec2(sx - sz.x * 0.5 - pad_x, sy - sz.y * 0.5 - pad_y)
            p1 = imgui.ImVec2(sx + sz.x * 0.5 + pad_x, sy + sz.y * 0.5 + pad_y)
            dl.add_rect_filled(p0, p1, pill_bg, 8.0)
            if is_sel:
                dl.add_rect_filled(p0, p1, hi_col, 8.0)
            dl.add_rect(p0, p1, pill_brd, 8.0, 1.6 if is_sel else 1.0, 0)
            dl.add_text(imgui.ImVec2(sx - sz.x * 0.5, sy - sz.y * 0.5), lbl_col, label)

        if drawer_active:
            is_down = self.drawer_kind in ("roms", "themes", "buttons")
            has_checkmarks = self.drawer_kind in ("themes", "buttons")
            line_h = imgui.get_text_line_height_with_spacing() + 3.0
            header_h = line_h + 6.0
            footer_h = (line_h * 3.0 + 10.0) if self.drawer_kind == "buttons" else 0.0
            dx0 = cx - outer_r
            dx1 = cx + outer_r

            eq_b = outer_r * math.sin(self.pitch)
            eq_segs = 32
            eq_pts = [
                imgui.ImVec2(
                    cx - outer_r * math.cos(math.pi * i / eq_segs),
                    cy - eq_b * math.sin(math.pi * i / eq_segs),
                )
                for i in range(eq_segs + 1)
            ]
            eq_center_y = cy - eq_b

            desired_rows = max(6, min(13, len(self.drawer_entries)))
            cur_ext = (desired_rows * line_h + footer_h) * ease

            if is_down:
                y_end = min(disp_h - 36.0, cy + outer_r + cur_ext)
                clip_top = min(cy, eq_center_y)
                dl.push_clip_rect(imgui.ImVec2(dx0 - 2.0, clip_top - 2.0), imgui.ImVec2(dx1 + 2.0, y_end + 2.0), True)

                dl.add_rect_filled(imgui.ImVec2(dx0, cy), imgui.ImVec2(dx1, y_end), bg_col, 0.0)
                if eq_b > 0.5:
                    dl.add_convex_poly_filled(list(eq_pts), bg_col)

                outline_pts = list(eq_pts) + [
                    imgui.ImVec2(dx1, y_end),
                    imgui.ImVec2(dx0, y_end),
                    imgui.ImVec2(dx0, cy),
                ]
                dl.add_polyline(outline_pts, acc_u32, 1.8, 0)

                list_top = max(cy + 6.0, eq_center_y + 10.0)
                hdr_txt = f"Theme: {self._cur_theme()}" if self.drawer_kind == "themes" else (f"Button Sprite Sheet ({self._cur_button_sheet() or chr(83)+chr(116)+chr(121)+chr(108)+chr(101)+chr(100)+chr(32)+chr(73)+chr(109)+chr(71)+chr(117)+chr(105)})" if self.drawer_kind == "buttons" else f"ROMs: {Path(self.get_rom_dir()).name or chr(47)}")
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
                clip_bot = max(cy, eq_center_y)
                dl.push_clip_rect(imgui.ImVec2(dx0 - 2.0, y_top - 2.0), imgui.ImVec2(dx1 + 2.0, clip_bot + 2.0), True)

                dl.add_rect_filled(imgui.ImVec2(dx0, y_top), imgui.ImVec2(dx1, cy), bg_col, 0.0)
                if eq_b < -0.5:
                    dl.add_convex_poly_filled(list(reversed(eq_pts)), bg_col)

                outline_pts = [
                    imgui.ImVec2(dx0, cy),
                    imgui.ImVec2(dx0, y_top),
                    imgui.ImVec2(dx1, y_top),
                    imgui.ImVec2(dx1, cy),
                ] + list(reversed(eq_pts))
                dl.add_polyline(outline_pts, acc_u32, 1.8, 0)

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

            rows_bot_limit = (y_end - 8.0 - footer_h) if is_down else (min(cy - 6.0, eq_center_y - 10.0))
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
                    e_kind, e_val, raw_lbl = self.drawer_entries[ei]
                    is_checked = (e_kind == "theme" and e_val == self._cur_theme()) or (e_kind == "button_sheet" and e_val == self._cur_button_sheet())
                    ry0 = rows_y0 + rk * line_h
                    ry1 = ry0 + line_h - 2.0
                    is_cur = ei == self.drawer_idx
                    if is_cur:
                        dl.add_rect_filled(imgui.ImVec2(dx0 + 8.0, ry0), imgui.ImVec2(dx1 - 8.0, ry1), hi_col, 4.0)
                    check_pad = 24.0 if has_checkmarks else 0.0
                    max_tx = (dx1 - dx0) - 26.0 - check_pad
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
                        dl.push_clip_rect(imgui.ImVec2(dx0 + 12.0, ry0), imgui.ImVec2(dx1 - 10.0 - check_pad, ry1), True)
                        dl.add_text(imgui.ImVec2(dx0 + 14.0 - scroll_x, ry0 + 2.0), acc_u32, loop_txt + raw_lbl)
                        dl.pop_clip_rect()
                    else:
                        lbl = raw_lbl
                        while len(lbl) > 4 and imgui.calc_text_size(lbl).x > max_tx:
                            lbl = lbl[:-4] + "..."
                        dl.add_text(imgui.ImVec2(dx0 + 14.0, ry0 + 2.0), acc_u32 if is_cur else txt_u32, lbl)
                    if is_checked:
                        cm_x, cm_y = dx1 - 24.0, ry0 + line_h * 0.5 - 1.0
                        dl.add_polyline([imgui.ImVec2(cm_x,cm_y),imgui.ImVec2(cm_x+4.0,cm_y+4.0),imgui.ImVec2(cm_x+11.0,cm_y-4.0)], acc_u32, 2.0, 0)

            if self.drawer_kind == "buttons":
                fy0 = y_end - footer_h + 2.0
                dl.add_line(imgui.ImVec2(dx0+10.0,fy0), imgui.ImVec2(dx1-10.0,fy0), div_col, 1.0)
                cs = self._cur_button_sheet()
                for fi, ft in enumerate((f"Active: {cs or chr(78)+chr(111)+chr(110)+chr(101)+chr(32)+chr(40)+chr(83)+chr(116)+chr(121)+chr(108)+chr(101)+chr(100)+chr(32)+chr(73)+chr(109)+chr(71)+chr(117)+chr(105)+chr(41)}", "Drop 3-row button PNGs in:", str(self._themes_dir()))):
                    while len(ft) > 8 and imgui.calc_text_size(ft).x > (dx1 - dx0) - 24.0: ft = "..." + ft[4:]
                    dl.add_text(imgui.ImVec2(dx0+12.0, fy0+5.0+fi*line_h), sub_u32, ft)
            dl.pop_clip_rect()

        if drawer_active:
            hint = "Up/Down: Scroll | L1/R1: Page | Cross/A: Apply | Circle/B: Back" if self.drawer_kind in ("themes","buttons") else "Up/Down: Scroll | L1/R1: Page | Cross/A: Select | Circle/B: Back"
            hint_y = (y_end + 8.0) if is_down_drawer else (cy + outer_r + 8.0)
        elif self.mode == "states":
            hint = "L1/R1: Slot | R-Stick: Rotate | R3: Center | Cross/A: Select | Circle/B: Back"
            hint_y = cy + outer_r + 8.0
        elif self.mode == "theme":
            hint = "L/R or L1/R1: Adjust | R-Stick: Rotate | R3: Center | Cross/A: Select | Circle/B: Back"
            hint_y = cy + outer_r + 8.0
        elif self.mode == "core":
            hint = "R-Stick: Rotate | R3: Center | Cross/A: Select | Circle/B: Back"
            hint_y = cy + outer_r + 8.0
        else:
            hint = "R-Stick: Rotate | R3: Center | Cross/A: Open | PS/Guide: Close"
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
