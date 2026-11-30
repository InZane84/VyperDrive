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



"""Lightweight Dear ImGui overlay rendered via native SDL2 SDL_RenderGeometry (no OpenGL)."""

from __future__ import annotations

import ctypes
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import sdl2
from imgui_bundle import imgui

# ImDrawVert memory layout (20 bytes): float x, float y, float u, float v, uint32 col
_IMGUI_VERT_DTYPE = np.dtype(
    [("x", "<f4"), ("y", "<f4"), ("u", "<f4"), ("v", "<f4"), ("col", "<u4")]
)
# SDL_Vertex memory layout (20 bytes): float x, float y, uint32 color, float u, float v
_SDL_VERT_DTYPE = np.dtype(
    [("x", "<f4"), ("y", "<f4"), ("col", "<u4"), ("u", "<f4"), ("v", "<f4")]
)

GENESIS_BUTTONS: list[tuple[str, int]] = [
    ("Up", 0x01),
    ("Down", 0x02),
    ("Left", 0x04),
    ("Right", 0x08),
    ("A", 0x40),
    ("B", 0x10),
    ("C", 0x20),
    ("Start", 0x80),
]

_PAD_BTN_NAMES: dict[int, str] = {
    sdl2.SDL_CONTROLLER_BUTTON_A: "Cross (X)",
    sdl2.SDL_CONTROLLER_BUTTON_B: "Circle (O)",
    sdl2.SDL_CONTROLLER_BUTTON_X: "Square",
    sdl2.SDL_CONTROLLER_BUTTON_Y: "Triangle",
    sdl2.SDL_CONTROLLER_BUTTON_BACK: "Share",
    sdl2.SDL_CONTROLLER_BUTTON_GUIDE: "PS Button",
    sdl2.SDL_CONTROLLER_BUTTON_START: "Options",
    sdl2.SDL_CONTROLLER_BUTTON_LEFTSTICK: "L3",
    sdl2.SDL_CONTROLLER_BUTTON_RIGHTSTICK: "R3",
    sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER: "L1",
    sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER: "R1",
    sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP: "D-Pad Up",
    sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN: "D-Pad Down",
    sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT: "D-Pad Left",
    sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT: "D-Pad Right",
}


def format_pad_btn(btn_id: int | None) -> str:
    if btn_id is None:
        return "Unbound"
    return _PAD_BTN_NAMES.get(btn_id, f"Btn {btn_id}")


def format_key_sym(sym: int | None) -> str:
    if sym is None:
        return "Unbound"
    raw = sdl2.SDL_GetKeyName(sym)
    return raw.decode("utf-8", errors="replace") if raw else f"Key {sym}"


@dataclass
class ControlBindings:
    """Stores active-low Genesis bitmask mappings for PS4 controller and keyboard."""

    # Genesis mask -> SDL GameController button ID
    pad_for_mask: dict[int, int] = field(
        default_factory=lambda: {
            0x01: sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP,
            0x02: sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN,
            0x04: sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT,
            0x08: sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT,
            0x40: sdl2.SDL_CONTROLLER_BUTTON_X,      # PS4 Square -> Genesis A
            0x10: sdl2.SDL_CONTROLLER_BUTTON_A,      # PS4 Cross  -> Genesis B
            0x20: sdl2.SDL_CONTROLLER_BUTTON_B,      # PS4 Circle -> Genesis C
            0x80: sdl2.SDL_CONTROLLER_BUTTON_START,  # PS4 Options -> Genesis Start
        }
    )
    # Genesis mask -> SDL Keycode
    key_for_mask: dict[int, int] = field(
        default_factory=lambda: {
            0x01: sdl2.SDLK_UP,
            0x02: sdl2.SDLK_DOWN,
            0x04: sdl2.SDLK_LEFT,
            0x08: sdl2.SDLK_RIGHT,
            0x40: sdl2.SDLK_z,
            0x10: sdl2.SDLK_x,
            0x20: sdl2.SDLK_c,
            0x80: sdl2.SDLK_RETURN,
        }
    )

    @property
    def pad_btn_map(self) -> dict[int, int]:
        return {btn: mask for mask, btn in self.pad_for_mask.items()}

    @property
    def key_map(self) -> dict[int, int]:
        return {sym: mask for mask, sym in self.key_for_mask.items()}

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "pad_for_mask": {str(k): v for k, v in self.pad_for_mask.items()},
            "key_for_mask": {str(k): v for k, v in self.key_for_mask.items()},
        }
        path.write_text(json.dumps(payload, indent=2))

    @classmethod
    def load(cls, path: Path) -> ControlBindings:
        bindings = cls()
        if not path.exists():
            return bindings
        try:
            data = json.loads(path.read_text())
            if "pad_for_mask" in data:
                bindings.pad_for_mask = {int(k): int(v) for k, v in data["pad_for_mask"].items()}
            if "key_for_mask" in data:
                bindings.key_for_mask = {int(k): int(v) for k, v in data["key_for_mask"].items()}
        except Exception:
            pass
        return bindings


class SDL2ImGuiRenderer:
    """Renders Dear ImGui draw lists directly onto an SDL_Renderer via SDL_RenderGeometry."""

    def __init__(self, window: ctypes.c_void_p, renderer: ctypes.c_void_p) -> None:
        self.window = window
        self.renderer = renderer
        self.ctx = imgui.create_context()
        imgui.set_current_context(self.ctx)
        io = imgui.get_io()
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.set_ini_filename("")
        imgui.style_colors_dark()
        self._textures: dict[int, ctypes.c_void_p] = {}

    def _to_window_coords(self, lx: float, ly: float) -> tuple[float, float]:
        lw, lh = ctypes.c_int(0), ctypes.c_int(0)
        ww, wh = ctypes.c_int(0), ctypes.c_int(0)
        sdl2.SDL_RenderGetLogicalSize(self.renderer, ctypes.byref(lw), ctypes.byref(lh))
        sdl2.SDL_GetWindowSize(self.window, ctypes.byref(ww), ctypes.byref(wh))
        if lw.value > 0 and lh.value > 0 and ww.value > 0 and wh.value > 0:
            return lx * (ww.value / lw.value), ly * (wh.value / lh.value)
        return lx, ly


    def process_event(self, event: sdl2.SDL_Event) -> bool:
        """Forwards SDL2 mouse/keyboard events to ImGui. Returns True if ImGui captured input."""
        imgui.set_current_context(self.ctx)
        io = imgui.get_io()
        etype = event.type
        
        if etype == sdl2.SDL_MOUSEMOTION:
            mx, my = self._to_window_coords(float(event.motion.x), float(event.motion.y))
            io.add_mouse_pos_event(mx, my)
            return io.want_capture_mouse
        if etype in (sdl2.SDL_MOUSEBUTTONDOWN, sdl2.SDL_MOUSEBUTTONUP):
            mx, my = self._to_window_coords(float(event.button.x), float(event.button.y))
            io.add_mouse_pos_event(mx, my)
            btn_map = {
                sdl2.SDL_BUTTON_LEFT: 0,
                sdl2.SDL_BUTTON_RIGHT: 1,
                sdl2.SDL_BUTTON_MIDDLE: 2,
            }
            btn = btn_map.get(event.button.button, -1)
            if btn >= 0:
                io.add_mouse_button_event(btn, etype == sdl2.SDL_MOUSEBUTTONDOWN)
            return io.want_capture_mouse
        
        if etype == sdl2.SDL_MOUSEWHEEL:
            io.add_mouse_wheel_event(float(event.wheel.x), float(event.wheel.y))
            return io.want_capture_mouse
        if etype == sdl2.SDL_TEXTINPUT:
            text = event.text.text.decode("utf-8", errors="ignore")
            if text:
                io.add_input_characters_utf8(text)
            return io.want_capture_keyboard
        if etype in (sdl2.SDL_KEYDOWN, sdl2.SDL_KEYUP):
            down = etype == sdl2.SDL_KEYDOWN
            sym = event.key.keysym.sym
            key_lookup = {
                sdl2.SDLK_BACKSPACE: imgui.Key.backspace,
                sdl2.SDLK_TAB: imgui.Key.tab,
                sdl2.SDLK_RETURN: imgui.Key.enter,
                sdl2.SDLK_ESCAPE: imgui.Key.escape,
                sdl2.SDLK_DELETE: imgui.Key.delete,
                sdl2.SDLK_LEFT: imgui.Key.left_arrow,
                sdl2.SDLK_RIGHT: imgui.Key.right_arrow,
                sdl2.SDLK_UP: imgui.Key.up_arrow,
                sdl2.SDLK_DOWN: imgui.Key.down_arrow,
            }
            if sym in key_lookup:
                io.add_key_event(key_lookup[sym], down)
            return io.want_capture_keyboard
        return False

    def new_frame(self) -> None:
        imgui.set_current_context(self.ctx)
        io = imgui.get_io()
        w = ctypes.c_int(0)
        h = ctypes.c_int(0)
        sdl2.SDL_GetWindowSize(self.window, ctypes.byref(w), ctypes.byref(h))
        io.display_size = imgui.ImVec2(float(max(1, w.value)), float(max(1, h.value)))
        io.delta_time = 1.0 / 60.0
        imgui.new_frame()

    def _sync_textures(self, draw_data: imgui.ImDrawData) -> None:
        for tex in draw_data.textures:
            if tex.status in (imgui.ImTextureStatus.want_create, imgui.ImTextureStatus.want_updates):
                arr = tex.get_pixels_array()
                sdl_tex = self._textures.get(tex.unique_id)
                if sdl_tex is None:
                    sdl_tex = sdl2.SDL_CreateTexture(
                        self.renderer,
                        sdl2.SDL_PIXELFORMAT_ABGR8888,
                        sdl2.SDL_TEXTUREACCESS_STATIC,
                        tex.width,
                        tex.height,
                    )
                    sdl2.SDL_SetTextureBlendMode(sdl_tex, sdl2.SDL_BLENDMODE_BLEND)
                    self._textures[tex.unique_id] = sdl_tex
                    tex.set_tex_id(tex.unique_id)
                sdl2.SDL_UpdateTexture(
                    sdl_tex, None, arr.ctypes.data_as(ctypes.c_void_p), tex.get_pitch()
                )
                tex.set_status(imgui.ImTextureStatus.ok)

    def render(self) -> None:
        imgui.set_current_context(self.ctx)
        imgui.render()
        draw_data = imgui.get_draw_data()
        if draw_data is None or draw_data.cmd_lists_count == 0:
            return

        self._sync_textures(draw_data)

        orig_w = ctypes.c_int(0)
        orig_h = ctypes.c_int(0)
        sdl2.SDL_RenderGetLogicalSize(self.renderer, ctypes.byref(orig_w), ctypes.byref(orig_h))
        sdl2.SDL_RenderSetLogicalSize(self.renderer, 0, 0)

        for cmd_list in draw_data.cmd_lists:
            v_count = cmd_list.vtx_buffer.size()
            i_count = cmd_list.idx_buffer.size()
            if v_count == 0 or i_count == 0:
                continue

            v_ptr = cmd_list.vtx_buffer.data_address()
            i_ptr = cmd_list.idx_buffer.data_address()

            raw_verts = np.ctypeslib.as_array(
                ctypes.cast(v_ptr, ctypes.POINTER(ctypes.c_uint8)), shape=(v_count * 20,)
            ).view(_IMGUI_VERT_DTYPE)

            sdl_verts = np.empty(v_count, dtype=_SDL_VERT_DTYPE)
            sdl_verts["x"] = raw_verts["x"]
            sdl_verts["y"] = raw_verts["y"]
            sdl_verts["col"] = raw_verts["col"]
            sdl_verts["u"] = raw_verts["u"]
            sdl_verts["v"] = raw_verts["v"]

            idx_arr = np.ctypeslib.as_array(
                ctypes.cast(i_ptr, ctypes.POINTER(ctypes.c_uint32)), shape=(i_count,)
            ).astype(np.int32)

            v_cptr = sdl_verts.ctypes.data_as(ctypes.POINTER(sdl2.SDL_Vertex))

            for cmd in cmd_list.cmd_buffer:
                if cmd.elem_count == 0:
                    continue
                clip = sdl2.SDL_Rect(
                    int(cmd.clip_rect.x),
                    int(cmd.clip_rect.y),
                    max(0, int(cmd.clip_rect.z - cmd.clip_rect.x)),
                    max(0, int(cmd.clip_rect.w - cmd.clip_rect.y)),
                )
                sdl2.SDL_RenderSetClipRect(self.renderer, clip)
                tex_id = cmd.get_tex_id()
                sdl_tex = self._textures.get(tex_id)
                sub_idx = idx_arr[cmd.idx_offset : cmd.idx_offset + cmd.elem_count]
                i_cptr = sub_idx.ctypes.data_as(ctypes.POINTER(ctypes.c_int))
                sdl2.SDL_RenderGeometry(
                    self.renderer,
                    sdl_tex,
                    v_cptr,
                    v_count,
                    i_cptr,
                    int(cmd.elem_count),
                )

        sdl2.SDL_RenderSetClipRect(self.renderer, None)
        if orig_w.value > 0 and orig_h.value > 0:
            sdl2.SDL_RenderSetLogicalSize(self.renderer, orig_w.value, orig_h.value)

    def shutdown(self) -> None:
        for tex in self._textures.values():
            sdl2.SDL_DestroyTexture(tex)
        self._textures.clear()
        imgui.destroy_context(self.ctx)


class VyperOverlay:
    """Esc-toggled in-game overlay for Pause/Reset, ROM loading, and Controller Remapping."""

    CONFIG_PATH = Path.home() / ".config" / "vyperdrive" / "controls.json"

    def __init__(
        self,
        window: ctypes.c_void_p,
        renderer: ctypes.c_void_p,
        rom_dir: Path,
        on_reset: Callable[[], None],
        on_load_rom: Callable[[Path], None],
        on_quit: Callable[[], None],
        on_save_state: Callable[[], None],
        on_load_state: Callable[[], None]
    ) -> None:
        self.ui = SDL2ImGuiRenderer(window, renderer)
        self.rom_dir = rom_dir
        self.on_reset = on_reset
        self.on_load_rom = on_load_rom
        self.on_quit = on_quit
        self.on_save_state = on_save_state
        self.on_load_state = on_load_state
        self.state_slot: int = 0
        self._state_status: str = ""

        self.visible = False
        self.paused = False
        self.bindings = ControlBindings.load(self.CONFIG_PATH)

        self.listening_for: tuple[str, int] | None = None
        self.sub_dirs: list[Path] = []
        self.rom_files: list[Path] = []
        self.refresh_rom_list()

    def refresh_rom_list(self) -> None:
        exts = {".md", ".bin", ".gen", ".smd", ".sms", ".sg"}
        self.sub_dirs: list[Path] = []
        self.rom_files = []
        if self.rom_dir.is_dir():
            for p in sorted(self.rom_dir.iterdir(), key=lambda x: x.name.lower()):
                if p.name.startswith("."):
                    continue
                if p.is_dir():
                    self.sub_dirs.append(p)
                elif p.suffix.lower() in exts:
                    self.rom_files.append(p)

    def toggle(self) -> None:
        self.visible = not self.visible
        self.listening_for = None
        if self.visible:
            self.refresh_rom_list()

    def handle_event(self, event: sdl2.SDL_Event) -> bool:
        """Intercepts Esc toggle and active button-remapping capture. Returns True if consumed."""
        if event.type == sdl2.SDL_KEYDOWN and event.key.keysym.sym == sdl2.SDLK_ESCAPE:
            if self.listening_for is not None:
                self.listening_for = None
            else:
                self.toggle()
            return True

        if self.listening_for is not None:
            mode, mask = self.listening_for
            if mode == "pad" and event.type == sdl2.SDL_CONTROLLERBUTTONDOWN:
                btn = int(event.cbutton.button)
                for m, b in list(self.bindings.pad_for_mask.items()):
                    if b == btn and m != mask:
                        del self.bindings.pad_for_mask[m]
                self.bindings.pad_for_mask[mask] = btn
                self.bindings.save(self.CONFIG_PATH)
                self.listening_for = None
                return True
            if mode == "key" and event.type == sdl2.SDL_KEYDOWN:
                sym = int(event.key.keysym.sym)
                for m, k in list(self.bindings.key_for_mask.items()):
                    if k == sym and m != mask:
                        del self.bindings.key_for_mask[m]
                self.bindings.key_for_mask[mask] = sym
                self.bindings.save(self.CONFIG_PATH)
                self.listening_for = None
                return True

        if self.visible:
            return self.ui.process_event(event)
        return False

    def render(self, current_rom_name: str, fps: float, rewinding:bool = False) -> None:
        if not self.visible and not rewinding:
            return

        self.ui.new_frame()

        if rewinding and not self.visible:
            io = imgui.get_io()
            imgui.set_next_window_pos(
                (12.0, io.display_size.y - 12.0),
                imgui.Cond_.always,
                pivot=(0.0, 1.0),
            )
            
            imgui.set_next_window_bg_alpha(0.75)
            flags = (
                imgui.WindowFlags_.no_decoration
                | imgui.WindowFlags_.always_auto_resize
                | imgui.WindowFlags_.no_saved_settings
                | imgui.WindowFlags_.no_focus_on_appearing
                | imgui.WindowFlags_.no_nav
                | imgui.WindowFlags_.no_inputs
            )
            if imgui.begin("##RewindBadge", None, flags):
                imgui.text_colored((1.0, 0.78, 0.2, 1.0), "<< REWIND")
            imgui.end()
            self.ui.render()
            return

        io = imgui.get_io()
        win_w = min(560.0, io.display_size.x - 32.0)
        win_h = min(400.0, io.display_size.y - 32.0)
        imgui.set_next_window_pos(
            ((io.display_size.x - win_w) * 0.5, (io.display_size.y - win_h) * 0.5),
            imgui.Cond_.always,
        )
        imgui.set_next_window_size((win_w, win_h), imgui.Cond_.always)

        flags = (
            imgui.WindowFlags_.no_resize
            | imgui.WindowFlags_.no_move
            | imgui.WindowFlags_.no_collapse
        )
        if imgui.begin(f"VyperDrive Menu  |  {current_rom_name} ({fps:.0f} FPS)", None, flags):
            if imgui.button("Resume (Esc)"):
                self.visible = False
                self.listening_for = None
            imgui.same_line()
            pause_label = "Unpause Emulation" if self.paused else "Pause Emulation"
            if imgui.button(pause_label):
                self.paused = not self.paused
            imgui.same_line()
            if imgui.button("Hard Reset"):
                self.on_reset()
                self.visible = False
            imgui.same_line()
            if imgui.button("Quit"):
                self.on_quit()

            imgui.separator()

            if imgui.begin_tab_bar("VyperTabs"):
                load_visible, _ = imgui.begin_tab_item("Load ROM")
                if load_visible:
                    if imgui.button("Up (..)"):
                        if self.rom_dir.parent != self.rom_dir:
                            self.rom_dir = self.rom_dir.parent
                            self.refresh_rom_list()
                    imgui.same_line()
                    if imgui.button("~/emu"):
                        emu_root = Path.home() / "emu"
                        if emu_root.is_dir():
                            self.rom_dir = emu_root
                            self.refresh_rom_list()
                    imgui.same_line()
                    if imgui.button("Home"):
                        self.rom_dir = Path.home()
                        self.refresh_rom_list()
                    imgui.same_line()
                    if imgui.button("Refresh"):
                        self.refresh_rom_list()

                    imgui.text_wrapped(f"Folder: {self.rom_dir}")
                    imgui.separator()

                    if not self.sub_dirs and not self.rom_files:
                        imgui.text("No folders or .md / .bin / .gen ROMs here.")
                    else:
                        if imgui.begin_child("RomScroll", imgui.ImVec2(0, 0), True):
                            for d in self.sub_dirs:
                                clicked, _ = imgui.selectable(f"[DIR] {d.name}/", False)
                                if clicked:
                                    self.rom_dir = d
                                    self.refresh_rom_list()
                                    break
                            for rom_path in self.rom_files:
                                is_current = rom_path.name == current_rom_name
                                clicked, _ = imgui.selectable(rom_path.name, is_current)
                                if clicked:
                                    self.on_load_rom(rom_path)
                                    self.visible = False
                            imgui.end_child()
                    imgui.end_tab_item()

                controls_visible, _ = imgui.begin_tab_item("Controls")
                if controls_visible:
                    if self.listening_for is not None:
                        mode, mask = self.listening_for
                        mode, mask = self.listening_for
                        btn_label = next(n for n, m in GENESIS_BUTTONS if m == mask)
                        dev_label = "PS4 Controller button" if mode == "pad" else "Keyboard key"
                        imgui.text_colored(
                            (1.0, 0.85, 0.2, 1.0),
                            f"Press any {dev_label} for Genesis [{btn_label}] (Esc to cancel)...",
                        )
                    else:
                        imgui.text("Click any binding button below to remap:")

                    imgui.separator()
                    if imgui.begin_table("BindTable", 3, imgui.TableFlags_.borders_inner_h):
                        imgui.table_setup_column("Genesis")
                        imgui.table_setup_column("PS4 Controller")
                        imgui.table_setup_column("Keyboard")
                        imgui.table_headers_row()

                        for name, mask in GENESIS_BUTTONS:
                            imgui.table_next_row()
                            imgui.table_next_column()
                            imgui.text(name)

                            imgui.table_next_column()
                            pad_txt = format_pad_btn(self.bindings.pad_for_mask.get(mask))
                            if imgui.button(f"{pad_txt}##pad_{mask}", (150, 0)):
                                self.listening_for = ("pad", mask)

                            imgui.table_next_column()
                            key_txt = format_key_sym(self.bindings.key_for_mask.get(mask))
                            if imgui.button(f"{key_txt}##key_{mask}", (130, 0)):
                                self.listening_for = ("key", mask)

                        imgui.end_table()

                    imgui.separator()
                    if imgui.button("Reset to Defaults"):
                        self.bindings = ControlBindings()
                        self.bindings.save(self.CONFIG_PATH)
                        self.listening_for = None
                    imgui.end_tab_item()

                if imgui.begin_tab_item("Save States")[0]:
                    imgui.spacing()
                    imgui.text("Active Save Slot:")
                    imgui.same_line()
                    imgui.set_next_item_width(140)
                    changed, new_slot = imgui.combo(
                        "##StateSlot",
                        self.state_slot,
                        [f"Slot {i} (.ss{i})" for i in range(10)],
                    )
                    if changed:
                        self.state_slot = new_slot
                        self._state_status = ""

                    imgui.spacing()

                    if imgui.button("Save State (F5)", (145, 30)):
                        if self.on_save_state is not None:
                            self.on_save_state(self.state_slot)
                            self._state_status = f"Saved to Slot {self.state_slot} (.ss{self.state_slot})"

                    imgui.same_line()

                    if imgui.button("Load State (F8)", (145, 30)):
                        if self.on_load_state is not None:
                            ok = self.on_load_state(self.state_slot)
                            self._state_status = (
                            f"Loaded Slot {self.state_slot} (.ss{self.state_slot})"
                            if ok
                            else f"Slot {self.state_slot} (.ss{self.state_slot}) is empty!"
                            )

                    if self._state_status:
                        imgui.spacing()
                        imgui.text_colored((0.4, 0.9, 0.5, 1.0), self._state_status)

                    imgui.end_tab_item()

                imgui.end_tab_bar()
            imgui.end()

        self.ui.render()

    def shutdown(self) -> None:
        self.ui.shutdown()