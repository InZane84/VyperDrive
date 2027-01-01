from vyperdrive.paths import config_dir as _vd_cfg_dir, data_dir as _vd_data_dir
# SPDX-License-Identifier: MIT

from importlib.metadata import PackageNotFoundError, version as _pkg_version
try:
    _APP_VERSION = _pkg_version("vyperdrive")
except PackageNotFoundError:
    from vyperdrive import __version__ as _APP_VERSION
import ctypes
import json
import os
import sys
import time
from collections import deque
from pathlib import Path

import cv2
import numpy as np
import sdl2

from .ghost import GhostPlayer, GhostRecorder, composite_ghost_frame
from .scout_engine import ScoutEngine
from .libretro_core import (
    RETRO_DEVICE_ID_ANALOG_X,
    RETRO_DEVICE_ID_ANALOG_Y,
    RETRO_DEVICE_ID_JOYPAD_A,
    RETRO_DEVICE_ID_JOYPAD_B,
    RETRO_DEVICE_ID_JOYPAD_DOWN,
    RETRO_DEVICE_ID_JOYPAD_L,
    RETRO_DEVICE_ID_JOYPAD_L2,
    RETRO_DEVICE_ID_JOYPAD_LEFT,
    RETRO_DEVICE_ID_JOYPAD_R,
    RETRO_DEVICE_ID_JOYPAD_R2,
    RETRO_DEVICE_ID_JOYPAD_RIGHT,
    RETRO_DEVICE_ID_JOYPAD_SELECT,
    RETRO_DEVICE_ID_JOYPAD_START,
    RETRO_DEVICE_ID_JOYPAD_UP,
    RETRO_DEVICE_ID_JOYPAD_X,
    RETRO_DEVICE_ID_JOYPAD_Y,
    RETRO_DEVICE_ID_MOUSE_LEFT,
    RETRO_DEVICE_ID_MOUSE_MIDDLE,
    RETRO_DEVICE_ID_MOUSE_RIGHT,
    RETRO_DEVICE_INDEX_ANALOG_BUTTON,
    RETRO_DEVICE_INDEX_ANALOG_LEFT,
    RETRO_DEVICE_INDEX_ANALOG_RIGHT,
    RETRO_HW_CONTEXT_OPENGL_CORE,
    RETRO_HW_CONTEXT_VULKAN,
    RETRO_MEMORY_RTC,
    RETRO_MEMORY_SAVE_RAM,
    RETRO_MEMORY_SYSTEM_RAM,
    RETRO_MEMORY_VIDEO_RAM,
    RETRO_PIXEL_FORMAT_0RGB1555,
    RETRO_PIXEL_FORMAT_XRGB8888,
    LibretroCore,
)
from .core_loader import load_emulation_core
from .overlay import THEME_PRESETS, NetworkSettings, VyperOverlay
from .vulkan_hw import VulkanHWContext

DEFAULT_WINDOW_WIDTH = 1500
DEFAULT_WINDOW_HEIGHT = 1170

# Keyboard -> Libretro Joypad mapping (configured for 6-Button Sega Genesis Pad)
KEY_TO_RETROPAD: dict[int, int] = {
    sdl2.SDLK_UP: RETRO_DEVICE_ID_JOYPAD_UP,
    sdl2.SDLK_DOWN: RETRO_DEVICE_ID_JOYPAD_DOWN,
    sdl2.SDLK_LEFT: RETRO_DEVICE_ID_JOYPAD_LEFT,
    sdl2.SDLK_RIGHT: RETRO_DEVICE_ID_JOYPAD_RIGHT,
    sdl2.SDLK_RETURN: RETRO_DEVICE_ID_JOYPAD_START,
    sdl2.SDLK_RSHIFT: RETRO_DEVICE_ID_JOYPAD_SELECT,
    # Bottom row: Genesis A, B, C / Neo Geo C, A, B
    sdl2.SDLK_z: RETRO_DEVICE_ID_JOYPAD_Y,
    sdl2.SDLK_x: RETRO_DEVICE_ID_JOYPAD_B,
    sdl2.SDLK_c: RETRO_DEVICE_ID_JOYPAD_A,
    # Top row: Genesis X, Y, Z / Neo Geo D
    sdl2.SDLK_a: RETRO_DEVICE_ID_JOYPAD_L,
    sdl2.SDLK_s: RETRO_DEVICE_ID_JOYPAD_X,
    sdl2.SDLK_d: RETRO_DEVICE_ID_JOYPAD_R,
}

BIT_TO_RETROPAD: tuple[tuple[int, int], ...] = (
    (0x01, RETRO_DEVICE_ID_JOYPAD_UP),
    (0x02, RETRO_DEVICE_ID_JOYPAD_DOWN),
    (0x04, RETRO_DEVICE_ID_JOYPAD_LEFT),
    (0x08, RETRO_DEVICE_ID_JOYPAD_RIGHT),
    (0x10, RETRO_DEVICE_ID_JOYPAD_B),
    (0x20, RETRO_DEVICE_ID_JOYPAD_A),
    (0x40, RETRO_DEVICE_ID_JOYPAD_Y),
    (0x80, RETRO_DEVICE_ID_JOYPAD_START),
)

# Extra RetroPad buttons beyond the 8-bit overlay mask (Select/Coin, X, L, R)
EXTRA_KEY_TO_RETROPAD: dict[int, int] = {
    sym: retro_id
    for sym, retro_id in KEY_TO_RETROPAD.items()
    if retro_id not in {r_id for _, r_id in BIT_TO_RETROPAD}
}

EXTRA_PAD_TO_RETROPAD: dict[int, int] = {
    sdl2.SDL_CONTROLLER_BUTTON_BACK: RETRO_DEVICE_ID_JOYPAD_SELECT,
    sdl2.SDL_CONTROLLER_BUTTON_Y: RETRO_DEVICE_ID_JOYPAD_X,
    sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER: RETRO_DEVICE_ID_JOYPAD_L,
    sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER: RETRO_DEVICE_ID_JOYPAD_R,
}


def pad_mask_to_retro_bits(active_low_mask: int) -> int:
    """Converts an 8-bit active-low pad mask into a 16-bit active-high RetroPad mask."""
    retro_bits = 0
    for bit, retro_id in BIT_TO_RETROPAD:
        if not (active_low_mask & bit):
            retro_bits |= 1 << retro_id
    return retro_bits


def apply_retro_bits(core: LibretroCore, retro_bits: int, port: int = 0) -> None:
    """Pushes a 16-bit active-high RetroPad bitmask to the core."""
    for button_id in range(16):
        core.set_button(port, button_id, pressed=bool(retro_bits & (1 << button_id)))


def scale_stylus_axis(raw_val: int, dz: int = 4500, exponent: float = 2.2) -> int:
    mag = abs(raw_val)
    if mag <= dz:
        return 0
    norm = min(1.0, (mag - dz) / (32767.0 - dz))
    curved = (norm**exponent) * 32767.0
    return int(curved if raw_val > 0 else -curved)


RETROPAD_NAMES: dict[int, str] = {
    0: "B",
    1: "Y",
    2: "Select",
    3: "Start",
    4: "Up",
    5: "Down",
    6: "Left",
    7: "Right",
    8: "A",
    9: "X",
    10: "L",
    11: "R",
    12: "L2",
    13: "R2",
    14: "L3",
    15: "R3",
}


def format_controller_mappings(overlay: VyperOverlay, core_label: str) -> list[str]:
    """Formats the active control bindings (Native SDL2 or Libretro RetroPad) for console logging."""
    core_obj = getattr(overlay, "core", None)
    if getattr(core_obj, "is_native_vyper", False):
        from .vyper_native_core import NATIVE_PAD_ACTIONS, _sdl_btn_name, _sdl_key_name
        prof = core_obj.get_native_profile(0)
        return [
            f"  {label:<18} | Native Bit {bit_idx:<2} | Key: {_sdl_key_name(prof.key_for_bit.get(bit_idx)):<12} | Pad: {_sdl_btn_name(prof.pad_btn_for_bit.get(bit_idx))}"
            for bit_idx, label, _grp in NATIVE_PAD_ACTIONS
        ]
    return [
        f"  {action:<12} | RetroPad {rp_name:<6} | Key: {key_txt:<12} | Pad: {pad_txt}"
        for _, action, rp_name, key_txt, pad_txt in overlay.get_control_mapping_rows()
    ]


def theme_splash_image(
    bg_fb: np.ndarray | None, preset_name: str | None = None
) -> np.ndarray | None:
    """Shifts saturated armor/venom tones in snakebit.png to match the active theme while preserving neutral metals/whites."""
    if bg_fb is None:
        return None
    pal = THEME_PRESETS.get(preset_name or "")
    if not pal or "accent" not in pal:
        return bg_fb

    rgb = bg_fb.astype(np.float32) / 255.0
    cmax = rgb.max(axis=2)
    cmin = rgb.min(axis=2)
    delta = cmax - cmin
    sat = np.where(cmax > 1e-4, delta / np.maximum(cmax, 1e-4), 0.0)

    # Preserve dark outlines and neutral silver/white fangs; tint saturated regions
    tint_mask = np.clip((sat - 0.16) / 0.34, 0.0, 1.0) * np.clip((cmax - 0.06) / 0.18, 0.0, 1.0)
    if not np.any(tint_mask > 0.01):
        return bg_fb

    luma = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
    acc = np.array(pal["accent"][:3], dtype=np.float32)
    hov = np.array(pal.get("btn_hover", pal["accent"])[:3], dtype=np.float32)

    # Map green-dominant venom pixels toward bright accent highlights, crimson armor toward rich theme tone
    is_green = (rgb[:, :, 1] > rgb[:, :, 0] * 1.12) & (rgb[:, :, 1] > rgb[:, :, 2] * 1.12)
    target_col = np.where(
        is_green[:, :, None],
        np.minimum(1.0, acc * 0.85 + 0.25),
        acc * 0.75 + hov * 0.35,
    )

    tinted = luma[:, :, None] * (target_col * 1.45)
    out = rgb * (1.0 - tint_mask[:, :, None]) + np.clip(tinted, 0.0, 1.0) * tint_mask[:, :, None]
    return np.ascontiguousarray((np.clip(out, 0.0, 1.0) * 255.0).astype(np.uint8))


def build_vyperdrive_boot_logo(
    width: int = 320,
    height: int = 224,
    bg_fb: np.ndarray | None = None,
    accent_rgb: tuple[int, int, int] = (255, 62, 66),
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Composites the procedural 16-bit VYPERDRIVE logo onto bg_fb (or a dark gradient)."""

    if bg_fb is not None:
        fb = bg_fb.copy()
        height, width, _ = fb.shape
    else:
        fb = np.zeros((height, width, 3), dtype=np.uint8)
        y_grad = np.linspace(0, 1, height, dtype=np.float32)[:, None]
        fb[:, :, 0] = (8 + 18 * (y_grad**1.8)).astype(np.uint8)
        fb[:, :, 1] = (6 + 4 * y_grad).astype(np.uint8)
        fb[:, :, 2] = (14 + 14 * (1.0 - y_grad)).astype(np.uint8)

    glyphs: dict[str, list[str]] = {
        "V": ["10001", "10001", "10001", "10001", "10001", "01010", "00100"],
        "Y": ["10001", "10001", "01010", "00100", "00100", "00100", "00100"],
        "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
        "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
        "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
        "D": ["11100", "10010", "10001", "10001", "10001", "10010", "11100"],
        "I": ["11111", "00100", "00100", "00100", "00100", "00100", "11111"],
    }

    text = "VYPERDRIVE"
    scale = max(2, width // 80)
    char_w, char_h = 5 * scale, 7 * scale
    spacing = max(2, scale)
    total_w = len(text) * char_w + (len(text) - 1) * spacing

    start_x = (width - total_w) // 2
    bottom_margin = max(150, height // 10)
    start_y = max(10, height - char_h - bottom_margin)

    mask = np.zeros((height, width), dtype=bool)
    for idx, ch in enumerate(text):
        rows = glyphs[ch]
        cx = start_x + idx * (char_w + spacing)
        for r_idx, row_str in enumerate(rows):
            for c_idx, bit in enumerate(row_str):
                if bit == "1":
                    y0 = start_y + r_idx * scale
                    x0 = cx + c_idx * scale
                    mask[y0 : y0 + scale, x0 : x0 + scale] = True

    ar, ag, ab = accent_rgb
    sh_off = max(2, scale // 2)
    shadow = np.zeros_like(mask)
    shadow[sh_off:, sh_off:] = mask[:-sh_off, :-sh_off]
    fb[shadow] = (max(4, ar // 18), max(4, ag // 18), max(4, ab // 18))

    for row in range(char_h):
        y = start_y + row
        t = row / max(1, char_h - 1)
        highlight = max(0.0, 1.0 - abs(t - 0.28) * 1.45)
        shade = 0.56 + 0.44 * highlight
        spec = 42.0 * (highlight**2.2)
        r = int(ar * shade + spec)
        g = int(ag * shade + spec)
        b = int(ab * shade + spec)
        fb[y, mask[y]] = (np.clip(r, 0, 255), np.clip(g, 0, 255), np.clip(b, 0, 255))

    if bg_fb is not None:
        fg_mask = bg_fb.max(axis=2) > 18
        sheen_mask = (fg_mask & ~shadow) | mask
        bg_fire_mask = ~(fg_mask | shadow | mask)
    else:
        sheen_mask = mask
        bg_fire_mask = ~mask

    return np.ascontiguousarray(fb), sheen_mask, bg_fire_mask


def build_vyper_fire_palette(preset_name: str | None = None) -> np.ndarray:
    """37-color PSX Doom fire LUT tuned to the active VyperDrive theme."""

    pal = THEME_PRESETS.get(preset_name or "")
    if pal and "accent" in pal:
        ar, ag, ab = (int(pal["accent"][i] * 255) for i in range(3))
        hr, hg, hb = (int(pal.get("btn_hover", pal["accent"])[i] * 255) for i in range(3))
        stops = [
            (0, (max(2, ar // 45), max(2, ag // 45), max(2, ab // 45))),
            (6, (max(4, hr // 6), max(4, hg // 6), max(4, hb // 6))),
            (13, (int(hr * 0.45), int(hg * 0.45), int(hb * 0.45))),
            (20, (int(ar * 0.72), int(ag * 0.72), int(ab * 0.72))),
            (27, (ar, ag, ab)),
            (32, (min(255, int(ar * 0.85 + 75)), min(255, int(ag * 0.85 + 75)), min(255, int(ab * 0.85 + 75)))),
            (35, (min(255, int(ar * 0.55 + 145)), min(255, int(ag * 0.55 + 145)), min(255, int(ab * 0.55 + 145)))),
            (36, (245, 252, 255)),
        ]
    else:
        stops = [
            (0, (6, 2, 4)),
            (6, (38, 4, 10)),
            (13, (115, 10, 22)),
            (20, (195, 22, 38)),
            (27, (245, 55, 52)),
            (32, (255, 130, 85)),
            (35, (180, 240, 140)),
            (36, (240, 255, 235)),
        ]
    lut = np.zeros((37, 3), dtype=np.uint8)
    for i in range(len(stops) - 1):
        idx0, c0 = stops[i]
        idx1, c1 = stops[i + 1]
        span = max(1, idx1 - idx0)
        for step in range(span + 1):
            t = step / span
            lut[idx0 + step] = (
                int(c0[0] + (c1[0] - c0[0]) * t),
                int(c0[1] + (c1[1] - c0[1]) * t),
                int(c0[2] + (c1[2] - c0[2]) * t),
            )
    return lut


class VyperDoomFire:
    """Vectorized PSX Doom cellular-automaton fire rendered at crisp 16-bit resolution."""

    def __init__(self, out_w: int, out_h: int, pixel_scale: int = 2, preset_name: str | None = None) -> None:
        self.out_w = out_w
        self.out_h = out_h
        self.scale = pixel_scale
        self.fw = max(16, out_w // pixel_scale)
        self.fh = max(16, out_h // pixel_scale)
        self.heat = np.zeros((self.fh, self.fw), dtype=np.int16)
        self.heat[-1, :] = 36
        self.palette = build_vyper_fire_palette(preset_name)
        self.rng = np.random.default_rng()

    def set_theme(self, preset_name: str | None) -> None:
        self.palette = build_vyper_fire_palette(preset_name)

    def step(self) -> np.ndarray:
        src = self.heat[1:, :]
        r = self.rng.random(src.shape)
        decay = (r < 0.30).astype(np.int16) + (r < 0.04).astype(np.int16)
        wind = self.rng.integers(-1, +3, size=src.shape, dtype=np.int16)

        cols = np.arange(self.fw, dtype=np.int16)[None, :]
        src_cols = np.clip(cols + wind, 0, self.fw - 1)
        rows = np.arange(src.shape[0], dtype=np.int16)[:, None]

        self.heat[:-1, :] = np.maximum(0, src[rows, src_cols] - decay)
        self.heat[-1, :] = 36

        return np.ascontiguousarray(self.palette[self.heat])


def render_boot_logo_frame(
    base_fb: np.ndarray, mask: np.ndarray, diag_grid: np.ndarray, frame: int
) -> np.ndarray:
    """Sweeps a bright diagonal metallic highlight across the masked VYPERDRIVE logo & artwork."""

    out = base_fb.copy()
    h, w, _ = out.shape
    span = float(w + h * 0.85)

    sweep_frames = 165
    pause_frames = 125
    cycle = frame % (sweep_frames + pause_frames)
    if cycle < sweep_frames:
        sweep_pos = -60.0 + (cycle / float(sweep_frames)) * (span + 120.0)
        dist = np.abs(diag_grid - sweep_pos)
        band_width = max(12.0, w * 0.028)
        sheen = np.exp(-0.5 * (dist / band_width) ** 2)
        active = mask & (sheen > 0.02)
        if np.any(active):
            base_px = out[active].astype(np.float32)
            luma = np.clip(base_px.max(axis=1, keepdims=True) / 200.0, 0.25, 1.0)
            boost = sheen[active, None] * luma * np.array([150.0, 195.0, 200.0], dtype=np.float32)
            out[active] = np.minimum(255.0, base_px + boost).astype(np.uint8)
    return np.ascontiguousarray(out)


def get_sdl_pixel_format(retro_fmt: int) -> int:

    if retro_fmt == RETRO_PIXEL_FORMAT_XRGB8888:
        return sdl2.SDL_PIXELFORMAT_ARGB8888

    elif retro_fmt == RETRO_PIXEL_FORMAT_0RGB1555:
        return sdl2.SDL_PIXELFORMAT_RGB555

    return sdl2.SDL_PIXELFORMAT_RGB565


def create_stream_texture(renderer, sdl_fmt: int, width: int, height: int, linear: bool = False):
    sdl2.SDL_SetHint(sdl2.SDL_HINT_RENDER_SCALE_QUALITY, b"linear" if linear else b"nearest")
    tex = sdl2.SDL_CreateTexture(renderer, sdl_fmt, sdl2.SDL_TEXTUREACCESS_STREAMING, width, height)
    if not tex:
        raise RuntimeError(f"Failed to create SDL texture: {sdl2.SDL_GetError().decode()}")
    return tex


def build_scanline_texture(renderer, height: int, opacity: int = 96):

    scan_h = height * 2
    pattern = np.zeros((scan_h, 1, 4), dtype=np.uint8)
    pattern[1::2, 0, 3] = np.clip(opacity, 0, 255)

    sdl2.SDL_SetHint(sdl2.SDL_HINT_RENDER_SCALE_QUALITY, b"nearest")
    surface = sdl2.SDL_CreateRGBSurfaceWithFormatFrom(
        pattern.ctypes.data_as(ctypes.c_void_p),
        1,
        scan_h,
        32,
        4,
        sdl2.SDL_PIXELFORMAT_ABGR8888,
    )

    tex = sdl2.SDL_CreateTextureFromSurface(renderer, surface)
    sdl2.SDL_FreeSurface(surface)
    sdl2.SDL_SetTextureBlendMode(tex, sdl2.SDL_BLENDMODE_BLEND)

    return tex


class SDLGLFramebuffer:
    """Zero-dependency OpenGL FBO manager built strictly on sdl2.SDL_GL_GetProcAddress + ctypes."""

    GL_FRAMEBUFFER = 0x8D40
    GL_READ_FRAMEBUFFER = 0x8CA8
    GL_DRAW_FRAMEBUFFER = 0x8CA9
    GL_RENDERBUFFER = 0x8D41
    GL_COLOR_ATTACHMENT0 = 0x8CE0
    GL_DEPTH_ATTACHMENT = 0x8D00
    GL_DEPTH_STENCIL_ATTACHMENT = 0x821A
    GL_FRAMEBUFFER_COMPLETE = 0x8CD5
    GL_TEXTURE_2D = 0x0DE1
    GL_TEXTURE0 = 0x84C0
    GL_TEXTURE_MIN_FILTER = 0x2801
    GL_TEXTURE_MAG_FILTER = 0x2800
    GL_TEXTURE_WRAP_S = 0x2802
    GL_TEXTURE_WRAP_T = 0x2803
    GL_CLAMP_TO_EDGE = 0x812F
    GL_NEAREST = 0x2600
    GL_LINEAR = 0x2601
    GL_RGB = 0x1907
    GL_RGBA = 0x1908
    GL_BGRA = 0x80E1
    GL_RGBA8 = 0x8058
    GL_UNSIGNED_BYTE = 0x1401
    GL_UNSIGNED_SHORT_5_6_5 = 0x8363
    GL_UNSIGNED_SHORT_1_5_5_5_REV = 0x8366
    GL_DEPTH_COMPONENT24 = 0x81A6
    GL_DEPTH24_STENCIL8 = 0x88F0
    GL_COLOR_BUFFER_BIT = 0x00004000
    GL_VERTEX_SHADER = 0x8B31
    GL_FRAGMENT_SHADER = 0x8B30
    GL_CREATE_PROGRAM = 0x8B82
    GL_TRIANGLE_STRIP = 0x0005

    GL_COMPILE_STATUS = 0x8B81
    GL_LINK_STATUS = 0x8B82
    GL_INFO_LOG_LENGTH = 0x8B84
    GL_FLOAT = 0x1406
    GL_ARRAY_BUFFER = 0x8892
    GL_STATIC_DRAW = 0x88E4

    _VERT_SRC = b"""#version 330 core
    out vec2 v_uv;
    uniform vec2 u_uv_scale;
    uniform bool u_bottom_left;
    void main() {
        vec2 pos = vec2((gl_VertexID & 1) * 2 - 1, (gl_VertexID >> 1) * 2 - 1);
        vec2 uv = pos * 0.5 + 0.5;
        if (!u_bottom_left) uv.y = 1.0 - uv.y;
        v_uv = uv * u_uv_scale;
        gl_Position = vec4(pos, 0.0, 1.0);
    }
    """

    _FRAG_SRC = b"""#version 330 core
    in vec2 v_uv;
    out vec4 FragColor;
    uniform sampler2D u_tex;
    uniform float u_gamma;
    uniform float u_brightness;
    void main() {
        vec4 color = texture(u_tex, v_uv);
        color.rgb = pow(max(color.rgb, vec3(0.0)), vec3(u_gamma)) + vec3(u_brightness);
        FragColor = vec4(clamp(color.rgb, 0.0, 1.0), 1.0);
    }
    """

    def __init__(self) -> None:
        self.fbo: int = 0
        self.color_tex: int = 0
        self.rbo: int = 0
        self.width: int = 0
        self.height: int = 0
        self._loaded = False
        self._prog: int = 0
        self._vao: int = 0

        self._lr_passes: list[dict] = []
        self._lr_vbo: int = 0
        self._lr_vbo_tl: int = 0
        self._lr_vbo_p0: int = 0
        self._lr_vao: int = 0
        self._lr_frame_count: int = 0

        self._sw_tex: int = 0
        self._sw_w: int = 0
        self._sw_h: int = 0

    def _proc(self, name: bytes, restype, *argtypes):
        addr = sdl2.SDL_GL_GetProcAddress(name)
        if not addr:
            raise RuntimeError(f"Missing OpenGL entry point: {name.decode()}")
        return ctypes.CFUNCTYPE(restype, *argtypes)(addr)

    def _ensure_procs(self) -> None:
        if self._loaded:
            return
        self.glGenFramebuffers = self._proc(
            b"glGenFramebuffers", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
        )
        self.glDeleteFramebuffers = self._proc(
            b"glDeleteFramebuffers", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
        )
        self.glBindFramebuffer = self._proc(
            b"glBindFramebuffer", None, ctypes.c_uint, ctypes.c_uint
        )
        self.glFramebufferTexture2D = self._proc(
            b"glFramebufferTexture2D",
            None,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_int,
        )
        self.glCheckFramebufferStatus = self._proc(
            b"glCheckFramebufferStatus", ctypes.c_uint, ctypes.c_uint
        )
        self.glGenTextures = self._proc(
            b"glGenTextures", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
        )
        self.glDeleteTextures = self._proc(
            b"glDeleteTextures", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
        )
        self.glBindTexture = self._proc(b"glBindTexture", None, ctypes.c_uint, ctypes.c_uint)
        self.glActiveTexture = self._proc(b"glActiveTexture", None, ctypes.c_uint)
        self.glTexImage2D = self._proc(
            b"glTexImage2D",
            None,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_void_p,
        )
        self.glTexParameteri = self._proc(
            b"glTexParameteri", None, ctypes.c_uint, ctypes.c_uint, ctypes.c_int
        )
        self.glGenRenderbuffers = self._proc(
            b"glGenRenderbuffers", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
        )
        self.glDeleteRenderbuffers = self._proc(
            b"glDeleteRenderbuffers", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
        )
        self.glBindRenderbuffer = self._proc(
            b"glBindRenderbuffer", None, ctypes.c_uint, ctypes.c_uint
        )
        self.glRenderbufferStorage = self._proc(
            b"glRenderbufferStorage", None, ctypes.c_uint, ctypes.c_uint, ctypes.c_int, ctypes.c_int
        )
        self.glFramebufferRenderbuffer = self._proc(
            b"glFramebufferRenderbuffer",
            None,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
        )
        self.glBlitFramebuffer = self._proc(
            b"glBlitFramebuffer",
            None,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_uint,
        )
        self.glViewport = self._proc(
            b"glViewport", None, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int
        )
        self.glClearColor = self._proc(
            b"glClearColor", None, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float
        )
        self.glClear = self._proc(b"glClear", None, ctypes.c_uint)
        self.glViewport = self._proc(
            b"glViewport", None, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int
        )
        self.glClearColor = self._proc(
            b"glClearColor", None, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float
        )
        self.glClear = self._proc(b"glClear", None, ctypes.c_uint)
        self.glDisable = self._proc(b"glDisable", None, ctypes.c_uint)

        self.glCreateShader = self._proc(b"glCreateShader", ctypes.c_uint, ctypes.c_uint)
        self.glShaderSource = self._proc(
            b"glShaderSource",
            None,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_char_p),
            ctypes.POINTER(ctypes.c_int),
        )
        self.glCompileShader = self._proc(b"glCompileShader", None, ctypes.c_uint)
        self.glDeleteShader = self._proc(b"glDeleteShader", None, ctypes.c_uint)
        self.glCreateProgram = self._proc(b"glCreateProgram", ctypes.c_uint)
        self.glAttachShader = self._proc(b"glAttachShader", None, ctypes.c_uint, ctypes.c_uint)
        self.glLinkProgram = self._proc(b"glLinkProgram", None, ctypes.c_uint)
        self.glUseProgram = self._proc(b"glUseProgram", None, ctypes.c_uint)
        self.glDeleteProgram = self._proc(b"glDeleteProgram", None, ctypes.c_uint)
        self.glGetUniformLocation = self._proc(
            b"glGetUniformLocation", ctypes.c_int, ctypes.c_uint, ctypes.c_char_p
        )
        self.glUniform1i = self._proc(b"glUniform1i", None, ctypes.c_int, ctypes.c_int)
        self.glUniform1f = self._proc(b"glUniform1f", None, ctypes.c_int, ctypes.c_float)
        self.glUniform2f = self._proc(
            b"glUniform2f", None, ctypes.c_int, ctypes.c_float, ctypes.c_float
        )
        self.glGenVertexArrays = self._proc(
            b"glGenVertexArrays", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
        )
        self.glBindVertexArray = self._proc(b"glBindVertexArray", None, ctypes.c_uint)
        self.glDeleteVertexArrays = self._proc(
            b"glDeleteVertexArrays", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
        )
        self.glDrawArrays = self._proc(
            b"glDrawArrays", None, ctypes.c_uint, ctypes.c_int, ctypes.c_int
        )

        self.glGetShaderiv = self._proc(
            b"glGetShaderiv", None, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_int)
        )
        self.glGetShaderInfoLog = self._proc(
            b"glGetShaderInfoLog",
            None,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_int),
            ctypes.c_char_p,
        )
        self.glGetProgramiv = self._proc(
            b"glGetProgramiv", None, ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_int)
        )
        self.glGetProgramInfoLog = self._proc(
            b"glGetProgramInfoLog",
            None,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_int),
            ctypes.c_char_p,
        )
        self.glUniform4f = self._proc(
            b"glUniform4f",
            None,
            ctypes.c_int,
            ctypes.c_float,
            ctypes.c_float,
            ctypes.c_float,
            ctypes.c_float,
        )
        self.glUniformMatrix4fv = self._proc(
            b"glUniformMatrix4fv",
            None,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_ubyte,
            ctypes.POINTER(ctypes.c_float),
        )
        self.glGetAttribLocation = self._proc(
            b"glGetAttribLocation", ctypes.c_int, ctypes.c_uint, ctypes.c_char_p
        )
        self.glEnableVertexAttribArray = self._proc(
            b"glEnableVertexAttribArray", None, ctypes.c_uint
        )
        self.glDisableVertexAttribArray = self._proc(
            b"glDisableVertexAttribArray", None, ctypes.c_uint
        )
        self.glVertexAttribPointer = self._proc(
            b"glVertexAttribPointer",
            None,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_ubyte,
            ctypes.c_int,
            ctypes.c_void_p,
        )
        self.glGenBuffers = self._proc(
            b"glGenBuffers", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
        )
        self.glBindBuffer = self._proc(b"glBindBuffer", None, ctypes.c_uint, ctypes.c_uint)
        self.glBufferData = self._proc(
            b"glBufferData", None, ctypes.c_uint, ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint
        )
        self.glDeleteBuffers = self._proc(
            b"glDeleteBuffers", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
        )

        self.glMatrixMode = self._proc(b"glMatrixMode", None, ctypes.c_uint)
        self.glLoadMatrixf = self._proc(b"glLoadMatrixf", None, ctypes.POINTER(ctypes.c_float))

        self.glEnableClientState = self._proc(b"glEnableClientState", None, ctypes.c_uint)
        self.glDisableClientState = self._proc(b"glDisableClientState", None, ctypes.c_uint)
        self.glVertexPointer = self._proc(
            b"glVertexPointer", None, ctypes.c_int, ctypes.c_uint, ctypes.c_int, ctypes.c_void_p
        )
        self.glTexCoordPointer = self._proc(
            b"glTexCoordPointer", None, ctypes.c_int, ctypes.c_uint, ctypes.c_int, ctypes.c_void_p
        )
        self.glTexSubImage2D = self._proc(
            b"glTexSubImage2D",
            None,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_void_p,
        )
        self.glPixelStorei = self._proc(b"glPixelStorei", None, ctypes.c_uint, ctypes.c_int)

        self.glColorMask = self._proc(
            b"glColorMask", None, ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_ubyte
        )
        self.glBindSampler = self._proc(b"glBindSampler", None, ctypes.c_uint, ctypes.c_uint)

        self._loaded = True

    def _destroy_libretro_passes(self) -> None:
        for p in self._lr_passes:
            if p.get("prog"):
                self.glDeleteProgram(p["prog"])
            if p.get("fbo"):
                fid = ctypes.c_uint(p["fbo"])
                self.glDeleteFramebuffers(1, ctypes.byref(fid))
            if p.get("tex"):
                tid = ctypes.c_uint(p["tex"])
                self.glDeleteTextures(1, ctypes.byref(tid))
        self._lr_passes.clear()
        self._lr_frame_count = 0

    def _compile_gl_stage(self, stage: int, src_bytes: bytes, label: str) -> int:
        sh = self.glCreateShader(stage)
        c_src = ctypes.c_char_p(src_bytes)
        self.glShaderSource(sh, 1, ctypes.byref(c_src), None)
        self.glCompileShader(sh)
        ok = ctypes.c_int(0)
        self.glGetShaderiv(sh, self.GL_COMPILE_STATUS, ctypes.byref(ok))
        if not ok.value:
            log_len = ctypes.c_int(0)
            self.glGetShaderiv(sh, self.GL_INFO_LOG_LENGTH, ctypes.byref(log_len))
            buf = ctypes.create_string_buffer(max(1, log_len.value))
            self.glGetShaderInfoLog(sh, len(buf), None, buf)
            self.glDeleteShader(sh)
            raise RuntimeError(
                f"Shader compile error ({label}):\n{buf.value.decode('utf-8', errors='replace')}"
            )
        return sh

    def _parse_glslp(self, preset_path: Path) -> list[dict]:
        """Parses a .glslp preset file into a list of pass configs."""
        kv: dict[str, str] = {}
        for raw_line in preset_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.split("#", 1)[0].split("//", 1)[0].strip()
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip().strip('"').strip("'")

        num_passes = int(kv.get("shaders", "0"))
        if num_passes <= 0:
            raise ValueError(f"No shader passes found in {preset_path.name}")

        passes = []
        for i in range(num_passes):
            rel = kv.get(f"shader{i}", "")
            if not rel:
                raise ValueError(f"Missing shader{i} in {preset_path.name}")
            glsl_file = (preset_path.parent / rel).resolve()
            passes.append(
                {
                    "path": glsl_file,
                    "filter_linear": kv.get(f"filter_linear{i}", "").lower() == "true",
                    "scale_type": kv.get(
                        f"scale_type{i}", kv.get(f"scale_type_x{i}", "source")
                    ).lower(),
                    "scale": float(kv.get(f"scale{i}", kv.get(f"scale_x{i}", "1.0"))),
                }
            )
        return passes

    def _build_libretro_program(self, glsl_path: Path) -> tuple[int, dict[str, float], list[dict]]:
        """Wraps a Libretro single-file .glsl shader for OpenGL 3.3 Compatibility."""
        raw_src = glsl_path.read_text(encoding="utf-8", errors="replace")

        # Extract #pragma parameter metadata + defaults and strip #version / #pragma lines
        params: dict[str, float] = {}
        param_meta: list[dict] = []
        cleaned_lines: list[str] = []
        for line in raw_src.splitlines():
            stripped = line.strip()
            if stripped.startswith("#pragma parameter"):
                parts = stripped.split()
                # Format: #pragma parameter NAME "Desc" default min max step
                if len(parts) >= 4:
                    name = parts[2]
                    desc = name
                    if '"' in stripped:
                        q_parts = stripped.split('"')
                        if len(q_parts) >= 3 and q_parts[1].strip():
                            desc = q_parts[1].strip()
                        num_tokens = q_parts[-1].split()
                    else:
                        num_tokens = parts[3:]
                    nums: list[float] = []
                    for tok in num_tokens:
                        try:
                            nums.append(float(tok))
                        except ValueError:
                            break
                    if nums:
                        default_v = nums[0]
                        min_v = nums[1] if len(nums) > 1 else (default_v - abs(default_v) * 2.0 - 1.0)
                        max_v = nums[2] if len(nums) > 2 else (default_v + abs(default_v) * 2.0 + 1.0)
                        step_v = nums[3] if len(nums) > 3 else max(0.001, (max_v - min_v) / 100.0)
                        if min_v > max_v:
                            min_v, max_v = max_v, min_v
                        params[name] = default_v
                        param_meta.append({
                            "name": name,
                            "desc": desc,
                            "default": default_v,
                            "val": default_v,
                            "min": min_v,
                            "max": max_v,
                            "step": step_v,
                        })
                continue
            if stripped.startswith("#version"):
                continue
            cleaned_lines.append(line)

        body = "\n".join(cleaned_lines)

        # Normalize legacy GLSL 1.20 built-ins to modern Libretro attributes/uniforms
        if "gl_Vertex" in body or "gl_ModelViewProjectionMatrix" in body:
            legacy_decls = ""
            if "VertexCoord" not in body:
                legacy_decls += "#ifdef VERTEX\nattribute vec4 VertexCoord;\n#endif\n"
            if "TexCoord" not in body and "gl_MultiTexCoord0" in body:
                legacy_decls += "#ifdef VERTEX\nattribute vec4 TexCoord;\n#endif\n"
            if "MVPMatrix" not in body and "gl_ModelViewProjectionMatrix" in body:
                legacy_decls += "#ifdef VERTEX\nuniform mat4 MVPMatrix;\n#endif\n"
            body = legacy_decls + body.replace("gl_Vertex", "VertexCoord").replace(
                "gl_MultiTexCoord0", "TexCoord"
            ).replace("gl_ModelViewProjectionMatrix", "MVPMatrix")

        # Compatibility shim so Libretro GLSL 1.20/1.30 shaders compile under GL 3.30
        compat_header = "#version 330 compatibility\n#define PARAMETER_UNIFORM\n"
        vs_src = (compat_header + "#define VERTEX\n" + body).encode("utf-8")
        fs_src = (compat_header + "#define FRAGMENT\n" + body).encode("utf-8")

        vs = self._compile_gl_stage(self.GL_VERTEX_SHADER, vs_src, f"{glsl_path.name}:VS")
        try:
            fs = self._compile_gl_stage(self.GL_FRAGMENT_SHADER, fs_src, f"{glsl_path.name}:FS")
        except Exception:
            self.glDeleteShader(vs)
            raise

        prog = self.glCreateProgram()
        self.glAttachShader(prog, vs)
        self.glAttachShader(prog, fs)
        self.glLinkProgram(prog)
        self.glDeleteShader(vs)
        self.glDeleteShader(fs)

        linked = ctypes.c_int(0)
        self.glGetProgramiv(prog, self.GL_LINK_STATUS, ctypes.byref(linked))
        if not linked.value:
            log_len = ctypes.c_int(0)
            self.glGetProgramiv(prog, self.GL_INFO_LOG_LENGTH, ctypes.byref(log_len))
            buf = ctypes.create_string_buffer(max(1, log_len.value))
            self.glGetProgramInfoLog(prog, len(buf), None, buf)
            self.glDeleteProgram(prog)
            raise RuntimeError(
                f"Shader link error ({glsl_path.name}):\n{buf.value.decode('utf-8', errors='replace')}"
            )

        return prog, params, param_meta

    def _ensure_lr_quad(self) -> None:
        if self._lr_vao:
            return
        verts_bl = (ctypes.c_float * 24)(
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
            1.0,
            1.0,
            0.0,
            0.0,
            1.0,
            0.0,
            1.0,
            0.0,
            1.0,
            1.0,
            1.0,
            0.0,
            1.0,
            1.0,
            1.0,
        )
        verts_tl = (ctypes.c_float * 24)(
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            1.0,
            1.0,
            0.0,
            0.0,
            1.0,
            1.0,
            1.0,
            0.0,
            1.0,
            0.0,
            1.0,
            0.0,
            0.0,
            1.0,
            1.0,
            0.0,
            1.0,
            1.0,
            0.0,
        )
        vao = ctypes.c_uint(0)
        self.glGenVertexArrays(1, ctypes.byref(vao))
        self._lr_vao = int(vao.value)
        self.glBindVertexArray(self._lr_vao)

        vbos = (ctypes.c_uint * 2)()
        self.glGenBuffers(2, vbos)
        self._lr_vbo = int(vbos[0])
        self._lr_vbo_tl = int(vbos[1])

        self.glBindBuffer(self.GL_ARRAY_BUFFER, self._lr_vbo)
        self.glBufferData(
            self.GL_ARRAY_BUFFER, ctypes.sizeof(verts_bl), verts_bl, self.GL_STATIC_DRAW
        )

        self.glBindBuffer(self.GL_ARRAY_BUFFER, self._lr_vbo_tl)
        self.glBufferData(
            self.GL_ARRAY_BUFFER, ctypes.sizeof(verts_tl), verts_tl, self.GL_STATIC_DRAW
        )
        self.glBindVertexArray(0)

    def load_libretro_shader(self, shader_path: Path | None) -> None:
        """Compiles and activates a Libretro .glsl or .glslp preset, or clears it when None."""
        self._ensure_procs()
        self._destroy_libretro_passes()
        if shader_path is None:
            return

        self._ensure_lr_quad()
        if shader_path.suffix.lower() == ".glslp":
            pass_specs = self._parse_glslp(shader_path)
        else:
            pass_specs = [
                {
                    "path": shader_path.resolve(),
                    "filter_linear": False,
                    "scale_type": "viewport",
                    "scale": 1.0,
                    "is_standalone": True,
                }
            ]

        try:
            for spec in pass_specs:
                prog, params, param_meta = self._build_libretro_program(spec["path"])
                self._lr_passes.append(
                    {
                        **spec,
                        "prog": prog,
                        "params": params,
                        "param_meta": param_meta,
                        "fbo": 0,
                        "tex": 0,
                        "w": 0,
                        "h": 0,
                    }
                )
        except Exception:
            self._destroy_libretro_passes()
            raise

    def get_shader_parameters(self) -> list[dict]:
        seen: dict[str, dict] = {}
        for p in self._lr_passes:
            for meta in p.get("param_meta", []):
                name = meta["name"]
                if name not in seen:
                    seen[name] = dict(meta)
        return list(seen.values())

    def set_shader_parameter(self, name: str, val: float) -> None:
        for p in self._lr_passes:
            if name in p["params"]:
                p["params"][name] = float(val)
            for meta in p.get("param_meta", []):
                if meta["name"] == name:
                    meta["val"] = float(val)

    def _run_libretro_passes(
        self,
        src_tex: int,
        src_w: int,
        src_h: int,
        tex_w: int,
        tex_h: int,
        win_w: int,
        win_h: int,
        bottom_left: bool,
        to_fbo: bool = False,
    ) -> int:
        """Executes loaded Libretro shader passes. Returns output texture ID when to_fbo=True, else -1."""
        if not self._lr_passes or not src_tex:
            return 0

        self.glColorMask(1, 1, 1, 1)
        self.glBindSampler(0, 0)
        self.glBindVertexArray(self._lr_vao)
        self._lr_frame_count = (self._lr_frame_count + 1) & 0x7FFFFFFF
        cur_tex = src_tex
        cur_w, cur_h = src_w, src_h
        cur_tex_w, cur_tex_h = tex_w, tex_h
        num = len(self._lr_passes)

        # Column-major orthographic matrix mapping [0, 1] -> [-1, 1]
        mvp = (ctypes.c_float * 16)(
            2.0,
            0.0,
            0.0,
            0.0,
            0.0,
            2.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            -1.0,
            -1.0,
            0.0,
            1.0,
        )

        # self.glBindVertexArray(self._lr_vao)
        # self.glBindBuffer(self.GL_ARRAY_BUFFER, self._lr_vbo)

        for idx, p in enumerate(self._lr_passes):
            is_last = idx == num - 1
            if is_last and not to_fbo:
                out_w, out_h = win_w, win_h
                self.glBindFramebuffer(self.GL_FRAMEBUFFER, 0)
            else:
                if is_last:
                    out_w, out_h = win_w, win_h
                elif p["scale_type"] == "viewport":
                    out_w = max(1, int(round(win_w * p["scale"])))
                    out_h = max(1, int(round(win_h * p["scale"])))
                elif p["scale_type"] == "absolute":
                    out_w = max(1, int(round(p["scale"])))
                    out_h = max(1, int(round(p["scale"])))
                else:  # "source"
                    out_w = max(1, int(round(cur_w * p["scale"])))
                    out_h = max(1, int(round(cur_h * p["scale"])))

                if p["fbo"] == 0 or p["w"] != out_w or p["h"] != out_h:
                    if p["fbo"]:
                        fid = ctypes.c_uint(p["fbo"])
                        self.glDeleteFramebuffers(1, ctypes.byref(fid))
                    if p["tex"]:
                        tid = ctypes.c_uint(p["tex"])
                        self.glDeleteTextures(1, ctypes.byref(tid))

                    fid = ctypes.c_uint(0)
                    self.glGenFramebuffers(1, ctypes.byref(fid))
                    p["fbo"] = int(fid.value)
                    self.glBindFramebuffer(self.GL_FRAMEBUFFER, p["fbo"])

                    tid = ctypes.c_uint(0)
                    self.glGenTextures(1, ctypes.byref(tid))
                    p["tex"] = int(tid.value)
                    self.glBindTexture(self.GL_TEXTURE_2D, p["tex"])
                    self.glTexImage2D(
                        self.GL_TEXTURE_2D,
                        0,
                        self.GL_RGBA8,
                        out_w,
                        out_h,
                        0,
                        self.GL_RGBA,
                        self.GL_UNSIGNED_BYTE,
                        None,
                    )
                    self.glFramebufferTexture2D(
                        self.GL_FRAMEBUFFER,
                        self.GL_COLOR_ATTACHMENT0,
                        self.GL_TEXTURE_2D,
                        p["tex"],
                        0,
                    )
                    p["w"], p["h"] = out_w, out_h
                else:
                    self.glBindFramebuffer(self.GL_FRAMEBUFFER, p["fbo"])

            self.glViewport(0, 0, out_w, out_h)
            self.glClearColor(0.0, 0.0, 0.0, 1.0)
            self.glClear(self.GL_COLOR_BUFFER_BIT)

            prog = p["prog"]
            self.glUseProgram(prog)

            # Apply live state-aware uniforms
            for su_name, su_val in getattr(self, "_state_uniforms", {}).items():
                loc = self.glGetUniformLocation(prog, su_name.encode("utf-8"))
                if loc >= 0:
                    self.glUniform1f(loc, float(su_val))

            # Always keep _lr_vao bound (VAO 0 is invalid in GL 3.3 Core contexts like Azahar)
            self.glBindVertexArray(self._lr_vao)

            if idx == 0:
                u_max = min(1.0, float(src_w) / max(1.0, float(tex_w)))
                v_max = min(1.0, float(src_h) / max(1.0, float(tex_h)))
                v0, v1 = (v_max, 0.0) if bottom_left else (0.0, v_max)

                p0_verts = (ctypes.c_float * 24)(
                    0.0,
                    0.0,
                    0.0,
                    1.0,
                    0.0,
                    v0,
                    1.0,
                    0.0,
                    0.0,
                    1.0,
                    u_max,
                    v0,
                    0.0,
                    1.0,
                    0.0,
                    1.0,
                    0.0,
                    v1,
                    1.0,
                    1.0,
                    0.0,
                    1.0,
                    u_max,
                    v1,
                )
                if not self._lr_vbo_p0:
                    vbo_id = ctypes.c_uint(0)
                    self.glGenBuffers(1, ctypes.byref(vbo_id))
                    self._lr_vbo_p0 = int(vbo_id.value)
                use_vbo = self._lr_vbo_p0
                self.glBindBuffer(self.GL_ARRAY_BUFFER, use_vbo)
                self.glBufferData(
                    self.GL_ARRAY_BUFFER, ctypes.sizeof(p0_verts), p0_verts, 0x88E0
                )  # GL_STREAM_DRAW
            else:
                use_vbo = self._lr_vbo
                self.glBindBuffer(self.GL_ARRAY_BUFFER, use_vbo)

            # Bind VertexCoord & TexCoord (or legacy gl_Vertex / gl_MultiTexCoord0)
            loc_v = self.glGetAttribLocation(prog, b"VertexCoord")
            if loc_v >= 0:
                self.glEnableVertexAttribArray(loc_v)
                self.glVertexAttribPointer(loc_v, 4, self.GL_FLOAT, 0, 24, ctypes.c_void_p(0))
            else:
                self.glEnableClientState(0x8074)  # GL_VERTEX_ARRAY
                self.glVertexPointer(4, self.GL_FLOAT, 24, ctypes.c_void_p(0))

            loc_t = self.glGetAttribLocation(prog, b"TexCoord")
            if loc_t >= 0:
                self.glEnableVertexAttribArray(loc_t)
                self.glVertexAttribPointer(loc_t, 2, self.GL_FLOAT, 0, 24, ctypes.c_void_p(16))
            else:
                self.glEnableClientState(0x8078)  # GL_TEXTURE_COORD_ARRAY
                self.glTexCoordPointer(2, self.GL_FLOAT, 24, ctypes.c_void_p(16))

            # Bind input texture
            self.glActiveTexture(self.GL_TEXTURE0)
            self.glBindTexture(self.GL_TEXTURE_2D, cur_tex)
            filt = self.GL_LINEAR if p["filter_linear"] else self.GL_NEAREST
            self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_MIN_FILTER, filt)
            self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_MAG_FILTER, filt)
            self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_WRAP_S, self.GL_CLAMP_TO_EDGE)
            self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_WRAP_T, self.GL_CLAMP_TO_EDGE)

            u_tex = self.glGetUniformLocation(prog, b"Texture")
            if u_tex >= 0:
                self.glUniform1i(u_tex, 0)

            # Always use identity MVPMatrix (UV orientation is handled by use_vbo)
            u_mvp = self.glGetUniformLocation(prog, b"MVPMatrix")
            if u_mvp >= 0:
                self.glUniformMatrix4fv(u_mvp, 1, 0, mvp)
            self.glMatrixMode(0x1701)  # GL_PROJECTION
            self.glLoadMatrixf(mvp)
            self.glMatrixMode(0x1700)  # GL_MODELVIEW
            self.glLoadMatrixf(mvp)

            if idx == 0:
                in_w, in_h = float(cur_w), float(cur_h)
                in_size = (in_w, in_h)
                tex_size = (float(cur_tex_w), float(cur_tex_h))
            elif p.get("is_standalone"):
                in_w, in_h = float(out_w), float(out_h)
                in_size = (in_w, in_h)
                tex_size = (in_w, in_h)
            else:
                in_w = min(float(cur_w), float(out_w)) if is_last else float(cur_w)
                in_h = min(float(cur_h), float(out_h)) if is_last else float(cur_h)
                in_size = (in_w, in_h)
                tex_size = (
                    (in_w, in_h)
                    if (is_last and (cur_w > out_w or cur_h > out_h))
                    else (float(cur_tex_w), float(cur_tex_h))
                )

            orig_in = (in_w if is_last else float(src_w), in_h if is_last else float(src_h))
            orig_tex = (float(tex_w), float(tex_h))

            # Standard Libretro resolution & frame uniforms
            for name, vals in (
                (b"InputSize", in_size),
                (b"TextureSize", tex_size),
                (b"OutputSize", (float(out_w), float(out_h))),
                (b"OrigInputSize", orig_in),
                (b"OrigTextureSize", orig_tex),
            ):
                loc = self.glGetUniformLocation(prog, name)
                if loc >= 0:
                    self.glUniform2f(loc, *vals)

            u_fc = self.glGetUniformLocation(prog, b"FrameCount")
            if u_fc >= 0:
                self.glUniform1i(u_fc, self._lr_frame_count)
            u_fd = self.glGetUniformLocation(prog, b"FrameDirection")
            if u_fd >= 0:
                self.glUniform1i(u_fd, 1)

            # Apply #pragma parameter defaults
            for param_name, param_val in p["params"].items():
                loc = self.glGetUniformLocation(prog, param_name.encode("utf-8"))
                if loc >= 0:
                    self.glUniform1f(loc, float(param_val))

            # Apply live state-aware uniforms
            _su_map = getattr(self, "_state_uniforms", {})
            if _su_map:
                _bound_su = []
                for su_name, su_val in _su_map.items():
                    loc = self.glGetUniformLocation(prog, su_name.encode("utf-8"))
                    if loc >= 0:
                        self.glUniform1f(loc, float(su_val))
                        _bound_su.append(su_name)
                if not getattr(self, "_vd_su_logged", False):
                    self._vd_su_logged = True
                    print(f"[SHADER-STATE] Bound shader uniforms: {_bound_su}", flush=True)

            self.glDrawArrays(self.GL_TRIANGLE_STRIP, 0, 4)

            if loc_v >= 0:
                self.glDisableVertexAttribArray(loc_v)
            else:
                self.glDisableClientState(0x8074)
            if loc_t >= 0:
                self.glDisableVertexAttribArray(loc_t)
            else:
                self.glDisableClientState(0x8078)
            if not is_last or to_fbo:
                cur_tex = p["tex"]
                cur_w, cur_h = out_w, out_h
                cur_tex_w, cur_tex_h = out_w, out_h

        self.glBindVertexArray(0)
        self.glUseProgram(0)
        return cur_tex if to_fbo else -1

    def _ensure_shader(self) -> None:
        if self._prog:
            return
        vs = self.glCreateShader(self.GL_VERTEX_SHADER)
        vs_src = ctypes.c_char_p(self._VERT_SRC)
        self.glShaderSource(vs, 1, ctypes.byref(vs_src), None)
        self.glCompileShader(vs)

        fs = self.glCreateShader(self.GL_FRAGMENT_SHADER)
        fs_src = ctypes.c_char_p(self._FRAG_SRC)
        self.glShaderSource(fs, 1, ctypes.byref(fs_src), None)
        self.glCompileShader(fs)

        self._prog = self.glCreateProgram()
        self.glAttachShader(self._prog, vs)
        self.glAttachShader(self._prog, fs)
        self.glLinkProgram(self._prog)
        self.glDeleteShader(vs)
        self.glDeleteShader(fs)

        self._u_tex = self.glGetUniformLocation(self._prog, b"u_tex")
        self._u_uv_scale = self.glGetUniformLocation(self._prog, b"u_uv_scale")
        self._u_bottom_left = self.glGetUniformLocation(self._prog, b"u_bottom_left")
        self._u_gamma = self.glGetUniformLocation(self._prog, b"u_gamma")
        self._u_brightness = self.glGetUniformLocation(self._prog, b"u_brightness")

        vao_id = ctypes.c_uint(0)
        self.glGenVertexArrays(1, ctypes.byref(vao_id))
        self._vao = int(vao_id.value)

    def allocate(self, width: int, height: int, depth: bool = True, stencil: bool = False) -> int:
        self._ensure_procs()
        if self.fbo and self.width == width and self.height == height:
            return self.fbo

        self.destroy()
        self.width = max(1, width)
        self.height = max(1, height)

        fbo_id = ctypes.c_uint(0)
        self.glGenFramebuffers(1, ctypes.byref(fbo_id))
        self.fbo = int(fbo_id.value)
        self.glBindFramebuffer(self.GL_FRAMEBUFFER, self.fbo)

        tex_id = ctypes.c_uint(0)
        self.glGenTextures(1, ctypes.byref(tex_id))
        self.color_tex = int(tex_id.value)
        self.glBindTexture(self.GL_TEXTURE_2D, self.color_tex)
        self.glTexImage2D(
            self.GL_TEXTURE_2D,
            0,
            self.GL_RGBA8,
            self.width,
            self.height,
            0,
            self.GL_RGBA,
            self.GL_UNSIGNED_BYTE,
            None,
        )
        self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_MIN_FILTER, self.GL_LINEAR)
        self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_MAG_FILTER, self.GL_LINEAR)
        self.glFramebufferTexture2D(
            self.GL_FRAMEBUFFER, self.GL_COLOR_ATTACHMENT0, self.GL_TEXTURE_2D, self.color_tex, 0
        )

        if depth or stencil:
            rbo_id = ctypes.c_uint(0)
            self.glGenRenderbuffers(1, ctypes.byref(rbo_id))
            self.rbo = int(rbo_id.value)
            self.glBindRenderbuffer(self.GL_RENDERBUFFER, self.rbo)
            internal_fmt = self.GL_DEPTH24_STENCIL8 if stencil else self.GL_DEPTH_COMPONENT24
            attach = self.GL_DEPTH_STENCIL_ATTACHMENT if stencil else self.GL_DEPTH_ATTACHMENT
            self.glRenderbufferStorage(self.GL_RENDERBUFFER, internal_fmt, self.width, self.height)
            self.glFramebufferRenderbuffer(
                self.GL_FRAMEBUFFER, attach, self.GL_RENDERBUFFER, self.rbo
            )

        status = self.glCheckFramebufferStatus(self.GL_FRAMEBUFFER)
        self.glBindFramebuffer(self.GL_FRAMEBUFFER, 0)
        if status != self.GL_FRAMEBUFFER_COMPLETE:
            raise RuntimeError(f"OpenGL FBO incomplete (status=0x{status:X})")
        return self.fbo

    def blit_to_window(
        self,
        win_w: int,
        win_h: int,
        src_w: int,
        src_h: int,
        bottom_left: bool = True,
        linear: bool = False,
        gamma: float = 1.0,
        brightness: float = 0.0,
        dst_rect: tuple[int, int, int, int] | None = None,
    ) -> None:
        if not self.fbo:
            return
        self.glDisable(
            0x0C11
        )  # GL_SCISSOR_TEST — prevent SDL2/ImGui clip rect from masking the blit!
        self.glDisable(0x0B71)  # GL_DEPTH_TEST
        self.glDisable(0x0B90)  # GL_STENCIL_TEST
        self.glDisable(0x0B44)  # GL_CULL_FACE
        self.glDisable(0x0BE2)  # GL_BLEND

        need_grade = abs(gamma - 1.0) >= 1e-3 or abs(brightness) >= 1e-3
        active_tex = self.color_tex
        uv_sx = min(1.0, src_w / max(1, self.width))
        uv_sy = min(1.0, src_h / max(1, self.height))
        use_bl = bottom_left

        vp_x, vp_y, vp_w, vp_h = dst_rect if dst_rect is not None else (0, 0, win_w, win_h)

        if self._lr_passes:
            lr_res = self._run_libretro_passes(
                self.color_tex,
                src_w,
                src_h,
                self.width,
                self.height,
                vp_w,
                vp_h,
                bottom_left,
                to_fbo=need_grade or (dst_rect is not None),
            )
            if lr_res == -1:
                return
            if lr_res > 0:
                active_tex = lr_res
                uv_sx, uv_sy = 1.0, 1.0
                use_bl = False

        self.glBindFramebuffer(self.GL_DRAW_FRAMEBUFFER, 0)
        self.glViewport(0, 0, win_w, win_h)
        self.glClearColor(0.0, 0.0, 0.0, 1.0)
        self.glClear(self.GL_COLOR_BUFFER_BIT)

        self._ensure_shader()
        self.glBindFramebuffer(self.GL_FRAMEBUFFER, 0)
        if dst_rect is not None:
            self.glViewport(vp_x, vp_y, vp_w, vp_h)
        self.glColorMask(1, 1, 1, 1)
        self.glBindSampler(0, 0)
        self.glUseProgram(self._prog)
        self.glActiveTexture(self.GL_TEXTURE0)
        self.glBindTexture(self.GL_TEXTURE_2D, active_tex)

        filt = self.GL_LINEAR if linear else self.GL_NEAREST
        self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_MIN_FILTER, filt)
        self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_MAG_FILTER, filt)
        self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_WRAP_S, self.GL_CLAMP_TO_EDGE)
        self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_WRAP_T, self.GL_CLAMP_TO_EDGE)

        self.glUniform1i(self._u_tex, 0)
        self.glUniform2f(self._u_uv_scale, uv_sx, uv_sy)
        self.glUniform1i(self._u_bottom_left, 1 if use_bl else 0)
        self.glUniform1f(self._u_gamma, float(gamma))
        self.glUniform1f(self._u_brightness, float(brightness))

        self.glBindVertexArray(self._vao)
        self.glDrawArrays(self.GL_TRIANGLE_STRIP, 0, 4)
        self.glBindVertexArray(0)
        self.glUseProgram(0)

    def blit_external_texture(
        self,
        ext_tex: int,
        tex_w: int,
        tex_h: int,
        win_w: int,
        win_h: int,
        bottom_left: bool = False,
        linear: bool = False,
        gamma: float = 1.0,
        brightness: float = 0.0,
        dst_rect: tuple[int, int, int, int] | None = None,
    ) -> None:
        if not ext_tex:
            return
        _v3d = getattr(self, "_voxel3d_renderer", None)
        if _v3d is not None and getattr(self, "_voxel3d_active", False):
            _v3d.render(
                ext_tex,
                tex_w,
                tex_h,
                win_w,
                win_h,
                bottom_left=bottom_left,
                dst_rect=dst_rect,
                state_uniforms=getattr(self, "_state_uniforms", None),
            )
            return
        self._ensure_procs()
        self._ensure_shader()
        self.glDisable(0x0C11)
        self.glDisable(0x0B71)
        self.glDisable(0x0B90)
        self.glDisable(0x0B44)
        self.glDisable(0x0BE2)

        need_grade = abs(gamma - 1.0) >= 1e-3 or abs(brightness) >= 1e-3
        active_tex = ext_tex
        use_bl = bottom_left

        vp_x, vp_y, vp_w, vp_h = dst_rect if dst_rect is not None else (0, 0, win_w, win_h)

        if self._lr_passes:
            if dst_rect is not None:
                self.glBindFramebuffer(self.GL_FRAMEBUFFER, 0)
                self.glViewport(0, 0, win_w, win_h)
                self.glClearColor(0.0, 0.0, 0.0, 1.0)
                self.glClear(self.GL_COLOR_BUFFER_BIT)
            lr_res = self._run_libretro_passes(
                ext_tex,
                tex_w,
                tex_h,
                tex_w,
                tex_h,
                vp_w,
                vp_h,
                bottom_left,
                to_fbo=need_grade or (dst_rect is not None),
            )
            if lr_res == -1:
                return
            if lr_res > 0:
                active_tex = lr_res
                use_bl = False

        self.glBindFramebuffer(self.GL_FRAMEBUFFER, 0)
        self.glViewport(0, 0, win_w, win_h)
        self.glClearColor(0.0, 0.0, 0.0, 1.0)
        self.glClear(self.GL_COLOR_BUFFER_BIT)
        if dst_rect is not None:
            self.glViewport(vp_x, vp_y, vp_w, vp_h)

        self.glColorMask(1, 1, 1, 1)
        self.glBindSampler(0, 0)
        self.glUseProgram(self._prog)
        self.glActiveTexture(self.GL_TEXTURE0)
        self.glBindTexture(self.GL_TEXTURE_2D, active_tex)

        filt = self.GL_LINEAR if linear else self.GL_NEAREST
        self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_MIN_FILTER, filt)
        self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_MAG_FILTER, filt)

        self.glUniform1i(self._u_tex, 0)
        self.glUniform2f(self._u_uv_scale, 1.0, 1.0)
        self.glUniform1i(self._u_bottom_left, 1 if use_bl else 0)
        self.glUniform1f(self._u_gamma, float(gamma))
        self.glUniform1f(self._u_brightness, float(brightness))

        self.glBindVertexArray(self._vao)
        self.glDrawArrays(self.GL_TRIANGLE_STRIP, 0, 4)
        self.glBindVertexArray(0)
        self.glUseProgram(0)

    def upload_sw_frame(
        self,
        buf_ptr: ctypes.c_void_p,
        width: int,
        height: int,
        pitch: int,
        retro_fmt: int,
    ) -> int:
        """Uploads a Libretro software framebuffer (XRGB8888, RGB565, or 0RGB1555) to OpenGL."""
        self._ensure_procs()
        if retro_fmt == RETRO_PIXEL_FORMAT_XRGB8888:
            gl_fmt, gl_type, bpp = self.GL_BGRA, self.GL_UNSIGNED_BYTE, 4
        elif retro_fmt == RETRO_PIXEL_FORMAT_0RGB1555:
            gl_fmt, gl_type, bpp = self.GL_BGRA, self.GL_UNSIGNED_SHORT_1_5_5_5_REV, 2
        else:
            gl_fmt, gl_type, bpp = self.GL_RGB, self.GL_UNSIGNED_SHORT_5_6_5, 2

        row_pixels = max(width, pitch // bpp)
        self.glPixelStorei(0x0CF5, 1)  # GL_UNPACK_ALIGNMENT = 1
        self.glPixelStorei(0x0CF2, row_pixels)  # GL_UNPACK_ROW_LENGTH

        key_fmt = (width, height, retro_fmt)
        if self._sw_tex == 0 or getattr(self, "_sw_key", None) != key_fmt:
            if self._sw_tex:
                tid = ctypes.c_uint(self._sw_tex)
                self.glDeleteTextures(1, ctypes.byref(tid))
            tid = ctypes.c_uint(0)
            self.glGenTextures(1, ctypes.byref(tid))
            self._sw_tex = int(tid.value)
            self._sw_w = width
            self._sw_h = height
            self._sw_key = key_fmt
            self.glBindTexture(self.GL_TEXTURE_2D, self._sw_tex)
            self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_MIN_FILTER, self.GL_NEAREST)
            self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_MAG_FILTER, self.GL_NEAREST)
            self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_WRAP_S, self.GL_CLAMP_TO_EDGE)
            self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_WRAP_T, self.GL_CLAMP_TO_EDGE)
            self.glTexImage2D(
                self.GL_TEXTURE_2D,
                0,
                self.GL_RGBA8,
                width,
                height,
                0,
                gl_fmt,
                gl_type,
                buf_ptr,
            )
        else:
            self.glBindTexture(self.GL_TEXTURE_2D, self._sw_tex)
            self.glTexSubImage2D(
                self.GL_TEXTURE_2D,
                0,
                0,
                0,
                width,
                height,
                gl_fmt,
                gl_type,
                buf_ptr,
            )
        self.glPixelStorei(0x0CF2, 0)
        self.glBindTexture(self.GL_TEXTURE_2D, 0)
        return self._sw_tex

    def upload_rgb24_frame(self, rgb_ptr: ctypes.c_void_p, width: int, height: int) -> int:
        """Uploads a tightly-packed RGB24 buffer into an OpenGL texture and returns its texture ID."""
        self._ensure_procs()
        self.glPixelStorei(0x0CF5, 1)  # GL_UNPACK_ALIGNMENT = 1
        if self._sw_tex == 0 or self._sw_w != width or self._sw_h != height:
            if self._sw_tex:
                tid = ctypes.c_uint(self._sw_tex)
                self.glDeleteTextures(1, ctypes.byref(tid))
            tid = ctypes.c_uint(0)
            self.glGenTextures(1, ctypes.byref(tid))
            self._sw_tex = int(tid.value)
            self._sw_w = width
            self._sw_h = height
            self._sw_key = None
            self.glBindTexture(self.GL_TEXTURE_2D, self._sw_tex)
            self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_MIN_FILTER, self.GL_NEAREST)
            self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_MAG_FILTER, self.GL_NEAREST)
            self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_WRAP_S, self.GL_CLAMP_TO_EDGE)
            self.glTexParameteri(self.GL_TEXTURE_2D, self.GL_TEXTURE_WRAP_T, self.GL_CLAMP_TO_EDGE)
            self.glTexImage2D(
                self.GL_TEXTURE_2D,
                0,
                self.GL_RGB,
                width,
                height,
                0,
                self.GL_RGB,
                self.GL_UNSIGNED_BYTE,
                rgb_ptr,
            )
        else:
            self.glBindTexture(self.GL_TEXTURE_2D, self._sw_tex)
            self.glTexSubImage2D(
                self.GL_TEXTURE_2D,
                0,
                0,
                0,
                width,
                height,
                self.GL_RGB,
                self.GL_UNSIGNED_BYTE,
                rgb_ptr,
            )
        self.glBindTexture(self.GL_TEXTURE_2D, 0)
        return self._sw_tex

    def destroy(self) -> None:

        if not self._loaded:
            return
        if self._vao:
            vao_id = ctypes.c_uint(self._vao)
            self.glDeleteVertexArrays(1, ctypes.byref(vao_id))
            self._vao = 0
        if self._prog:
            self.glDeleteProgram(self._prog)
            self._prog = 0
        if self.rbo:
            rbo_id = ctypes.c_uint(self.rbo)
            self.glDeleteRenderbuffers(1, ctypes.byref(rbo_id))
            self.rbo = 0
        if self.color_tex:
            tex_id = ctypes.c_uint(self.color_tex)
            self.glDeleteTextures(1, ctypes.byref(tex_id))
            self.color_tex = 0
        if self.fbo:
            fbo_id = ctypes.c_uint(self.fbo)
            self.glDeleteFramebuffers(1, ctypes.byref(fbo_id))
            self.fbo = 0
        self.width = 0
        self.height = 0

    def destroy_shaders(self) -> None:
        if not self._loaded:
            return
        self._destroy_libretro_passes()
        if self._lr_vbo:
            vbo_id = ctypes.c_uint(self._lr_vbo)
            self.glDeleteBuffers(1, ctypes.byref(vbo_id))
            self._lr_vbo = 0
        if self._lr_vbo_tl:
            vbo_id = ctypes.c_uint(self._lr_vbo_tl)
            self.glDeleteBuffers(1, ctypes.byref(vbo_id))
            self._lr_vbo_tl = 0
        if self._lr_vbo_p0:
            vbo_id = ctypes.c_uint(self._lr_vbo_p0)
            self.glDeleteBuffers(1, ctypes.byref(vbo_id))
            self._lr_vbo_p0 = 0
        if self._lr_vao:
            vao_id = ctypes.c_uint(self._lr_vao)
            self.glDeleteVertexArrays(1, ctypes.byref(vao_id))
            self._lr_vao = 0


def find_splash_image() -> Path | None:

    here = Path(__file__).resolve().parent
    candidates = [
        here / "images" / "snakebit.png",
        here.parent / "images" / "snakebit.png",
        here.parents[1] / "images" / "snakebit.png",
        Path.cwd() / "images" / "snakebit.png",
    ]

    for c in candidates:
        if c.exists():
            return c

    return None


def _resolve_host_port(addr: str) -> str:
    """Resolves hostname:port to ipv4:port (using system DNS or curl DoH over ALL_PROXY)."""
    import ipaddress
    import json
    import socket
    import subprocess

    s = addr.strip()
    if ":" not in s:
        return s
    host, port = s.rsplit(":", 1)
    if not host:
        return s
    try:
        ipaddress.ip_address(host)
        return s
    except ValueError:
        pass

    # 1. Try system DNS first
    try:
        ip = socket.gethostbyname(host)
        print(f"[NET] Resolved {host} -> {ip}")
        return f"{ip}:{port}"
    except Exception:
        pass

    # 2. Fallback: curl DoH (automatically honors ALL_PROXY=socks5h://...)
    import urllib.parse
    qs = urllib.parse.urlencode({"name": host, "type": "A"})
    for doh_host in ("1.1.1.1", "8.8.8.8"):
        doh_url = f"https://{doh_host}/dns-query?{qs}"
        try:
            out = subprocess.check_output(
                ["curl", "-fsSL", "--max-time", "4", "-H", "Accept: application/dns-json", doh_url],
                stderr=subprocess.DEVNULL,
            )
            payload = json.loads(out.decode("utf-8"))
            for ans in payload.get("Answer", []):
                if ans.get("type") == 1 and ans.get("data"):
                    ip = ans["data"].strip()
                    print(f"[NET] Resolved {host} -> {ip} (via DoH)")
                    return f"{ip}:{port}"
        except Exception:
            pass

    print(f"[NET] Warning: could not resolve {host}")
    return s


def write_xemu_net_cfg(sys_dir: Path, bind_addr: str, remote_addr: str) -> Path:
    """Writes <sys_dir>/xemu/net.cfg for xemu_libretro UDP Tunnel."""
    xemu_dir = sys_dir / "xemu"
    xemu_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = xemu_dir / "net.cfg"
    cfg_path.write_text(
        "# xemu libretro UDP Tunnel configuration\n"
        f"bind_addr={bind_addr}\n"
        f"remote_addr={remote_addr}\n"
    )
    print(f"[NET] Wrote {cfg_path} (bind={bind_addr}, remote={remote_addr})")
    return cfg_path


def _ghost_dir_for(core_obj) -> Path:
    sys_base = Path(os.environ["VYPERDRIVE_SYSTEM_DIR"]) if os.environ.get("VYPERDRIVE_SYSTEM_DIR") else (_vd_data_dir() / "system")
    raw_name = str(getattr(core_obj, "core_name", "") or "unknown")
    clean = raw_name.split("(")[0].strip()
    low = clean.lower()
    aliases = {
        "flycast": "dc",
        "swanstation": "swanstation",
        "duckstation": "swanstation",
        "melonds ds": "melonDS DS",
        "melonds": "melonds",
        "dolphin": "dolphin-emu",
        "mupen64plus-next": "Mupen64plus",
        "paralleln64": "ParallelN64",
    }
    folder = aliases.get(low)
    if folder is None and sys_base.exists():
        for d in sys_base.iterdir():
            if d.is_dir() and d.name.lower() == low:
                folder = d.name
                break
    if folder is None:
        folder = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in low).strip("_") or "default"
    return sys_base / folder / "ghost_recordings"

def _ghost_path_for(core_obj, rom_p: Path, *, unique: bool = False) -> Path:
    gdir = _ghost_dir_for(core_obj)
    base = gdir / f"{rom_p.stem}.ghost"
    if not unique or not base.exists():
        return base
    idx = 1
    while True:
        cand = gdir / f"{rom_p.stem}_{idx:02d}.ghost"
        if not cand.exists():
            return cand
        idx += 1

def _unused_old_ghost_path_for(core_obj, rom_p: Path) -> Path:
    sys_base = Path(os.environ["VYPERDRIVE_SYSTEM_DIR"]) if os.environ.get("VYPERDRIVE_SYSTEM_DIR") else (_vd_data_dir() / "system")
    raw_name = str(getattr(core_obj, "core_name", "") or "unknown")
    clean = raw_name.split("(")[0].strip()
    low = clean.lower()
    aliases = {
        "flycast": "dc",
        "swanstation": "swanstation",
        "duckstation": "swanstation",
        "melonds ds": "melonDS DS",
        "melonds": "melonds",
        "dolphin": "dolphin-emu",
        "mupen64plus-next": "Mupen64plus",
        "paralleln64": "ParallelN64",
    }
    folder = aliases.get(low)
    if folder is None and sys_base.exists():
        for d in sys_base.iterdir():
            if d.is_dir() and d.name.lower() == low:
                folder = d.name
                break
    if folder is None:
        folder = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in low).strip("_") or "default"
    return sys_base / folder / "ghost_recordings" / f"{rom_p.stem}.ghost"

def apply_network_env(net_cfg: NetworkSettings, force: bool = False) -> str:
    """Resolves UDP endpoints, sets VYPERDRIVE_SYSTEM_DIR, and writes system/xemu/net.cfg."""
    sys_override = net_cfg.system_dir_override.strip()
    if sys_override and (force or "VYPERDRIVE_SYSTEM_DIR" not in os.environ):
        os.environ["VYPERDRIVE_SYSTEM_DIR"] = sys_override

    env_local = os.environ.get("XEMU_NET_UDP_LOCAL", "").strip()
    env_remote = os.environ.get("XEMU_NET_UDP_REMOTE", "").strip()
    bind_addr = _resolve_host_port(env_local if (env_local and not force) else net_cfg.udp_local)
    remote_addr = _resolve_host_port(env_remote if (env_remote and not force) else net_cfg.udp_remote)

    eff_sys = Path(os.environ["VYPERDRIVE_SYSTEM_DIR"]) if os.environ.get("VYPERDRIVE_SYSTEM_DIR") else (
        _vd_data_dir() / "system"
    )
    if bind_addr and remote_addr:
        write_xemu_net_cfg(eff_sys, bind_addr, remote_addr)
    return remote_addr


def prepare_p2_system_dir() -> Path:
    """Clones system/xemu to system_p2/xemu using a fast QCOW2 overlay and unique MAC address."""
    import shutil
    import subprocess

    base_xemu = (_vd_data_dir() / "system" / "xemu").resolve()
    p2_sys = _vd_data_dir() / "system_p2"
    p2_xemu = p2_sys / "xemu"
    p2_xemu.mkdir(parents=True, exist_ok=True)
    if base_xemu.is_dir():
        for item in base_xemu.iterdir():
            dst = p2_xemu / item.name
            if item.name == "xbox_hdd.qcow2":
                if not dst.exists():
                    try:
                        subprocess.run(
                            ["cp", "--sparse=always", str(item), str(dst)],
                            check=True,
                        )
                    except Exception:
                        shutil.copy2(item, dst)
            elif item.name in ("mcpx_1.0.bin", "Complex_4627v1.03.bin", "Complex_4627.bin"):
                if not dst.exists():
                    dst.symlink_to(item)
            elif item.is_file() and not dst.exists():
                shutil.copy2(item, dst)
    eeprom = p2_xemu / "xbox_eeprom.bin"
    if eeprom.is_file() and eeprom.stat().st_size >= 0x46:
        data = bytearray(eeprom.read_bytes())
        rand_mac = os.urandom(3)
        data[0x40:0x46] = bytes([0x00, 0x50, 0xF2, rand_mac[0], rand_mac[1], rand_mac[2]])
        eeprom.write_bytes(data)
    return p2_sys


def run_core(
    rom_path: str | None = None,
    core_path: str | None = None,
) -> None:

    initial_resolved_remote = apply_network_env(NetworkSettings.load(), force=False)
    current_rom: Path | None = Path(rom_path).expanduser().resolve() if rom_path else None
    default_rom_dir = current_rom.parent if current_rom is not None else Path.cwd()

    resolved_core: Path | None = None
    if core_path:
        cand = Path(core_path).expanduser().resolve()
        if cand.exists():
            resolved_core = cand

    core = load_emulation_core(str(resolved_core)) if resolved_core else None
    core_path = str(resolved_core) if core is not None else None
    if core is not None:
        core.hw_proc_resolver = sdl2.SDL_GL_GetProcAddress

    # core = load_emulation_core(core_path)

    # TODO: The Neo-Geo's fps is different! Don't hard-code fps!!
    fps = 59.92274
    sample_rate = 44100

    try:
        _vcfg_path = _vd_cfg_dir() / "video.json"
        if _vcfg_path.exists() and json.loads(_vcfg_path.read_text()).get("radv_gpl", False):
            os.environ.setdefault("RADV_PERFTEST", "gpl")
    except Exception:
        pass

    if sdl2.SDL_Init(sdl2.SDL_INIT_VIDEO | sdl2.SDL_INIT_AUDIO | sdl2.SDL_INIT_GAMECONTROLLER) != 0:
        raise RuntimeError(f"SDL_Init failed: {sdl2.SDL_GetError().decode()}")

    sdl2.SDL_SetHint(sdl2.SDL_HINT_MOUSE_AUTO_CAPTURE, b"1")
    # Prevent SDL2 from distorting mouse event coordinates
    # when switching between 320x224 (MD) and 256x192 (SMS)
    sdl2.SDL_SetHint(b"SDL_MOUSE_RELATIVE_SCALING", b"0")

    sdl2.SDL_SetHint(sdl2.SDL_HINT_RENDER_DRIVER, b"opengl")
    sdl2.SDL_GL_SetAttribute(sdl2.SDL_GL_CONTEXT_MAJOR_VERSION, 3)
    sdl2.SDL_GL_SetAttribute(sdl2.SDL_GL_CONTEXT_MINOR_VERSION, 3)
    sdl2.SDL_GL_SetAttribute(
        sdl2.SDL_GL_CONTEXT_PROFILE_MASK, sdl2.SDL_GL_CONTEXT_PROFILE_COMPATIBILITY
    )

    window = sdl2.SDL_CreateWindow(
        f"VyperDrive - version {_APP_VERSION}".encode(),
        sdl2.SDL_WINDOWPOS_CENTERED,
        sdl2.SDL_WINDOWPOS_CENTERED,
        DEFAULT_WINDOW_WIDTH,
        DEFAULT_WINDOW_HEIGHT,
        sdl2.SDL_WINDOW_SHOWN | sdl2.SDL_WINDOW_RESIZABLE | sdl2.SDL_WINDOW_OPENGL,
    )
    renderer = sdl2.SDL_CreateRenderer(window, -1, sdl2.SDL_RENDERER_ACCELERATED)
    gl_ctx = sdl2.SDL_GL_GetCurrentContext() or sdl2.SDL_GL_CreateContext(window)
    core_gl_ctx = sdl2.SDL_GL_CreateContext(window)
    sdl2.SDL_GL_MakeCurrent(window, gl_ctx)
    gl_fbo = SDLGLFramebuffer()
    if core is not None:
        core.hw_proc_resolver = sdl2.SDL_GL_GetProcAddress

    desired_spec = sdl2.SDL_AudioSpec(
        freq=sample_rate, aformat=sdl2.AUDIO_S16LSB, channels=2, samples=512
    )
    obtained_spec = sdl2.SDL_AudioSpec(0, 0, 0, 0)

    audio_dev = sdl2.SDL_OpenAudioDevice(None, 0, desired_spec, obtained_spec, 0)
    if audio_dev > 0:
        sdl2.SDL_PauseAudioDevice(audio_dev, 0)

    def calc_audio_limits(target_fps: float) -> int:
        rate = obtained_spec.freq if obtained_spec.freq > 0 else sample_rate
        bytes_per_sec = rate * 2 * 2

        return int(bytes_per_sec * (5.0 / max(30.0, target_fps)))

    max_queued_bytes = calc_audio_limits(fps)

    # turn this off for now. needs work
    # net_host = NetplayHost(bind_ip="0.0.0.0", port=27015, sample_rate=sample_rate)
    # net_host.start()

    tex_w, tex_h = 320, 224
    tex_fmt = sdl2.SDL_PIXELFORMAT_RGB24
    cur_linear = False
    cur_scanline_alpha = 96

    texture = create_stream_texture(renderer, tex_fmt, tex_w, tex_h, linear=cur_linear)
    scanline_tex = build_scanline_texture(renderer, tex_h, opacity=cur_scanline_alpha)
    sdl2.SDL_RenderSetLogicalSize(renderer, 0, 0)

    rewind_buffer: deque[bytes] = deque(maxlen=90)
    running = True
    last_fps = 60.0
    _last_core_vframes = 0
    _last_core_id = None
    _prev_frame_ts = None

    def sync_overlay_hw() -> None:
        overlay.core = core
        if core is None:
            overlay.set_hardware_context({"wram": None, "sram": None})
            return
        overlay.set_hardware_context(
            {
                "wram": core.get_memory_view(RETRO_MEMORY_SYSTEM_RAM),
                "sram": core.get_memory_view(RETRO_MEMORY_SAVE_RAM),
                "vram": core.get_memory_view(RETRO_MEMORY_VIDEO_RAM),
                "gb_telemetry": core.get_memory_view(RETRO_MEMORY_RTC),
                "rom_path": current_rom,
            }
        )
        wram_view = core.get_memory_view(RETRO_MEMORY_SYSTEM_RAM)
        is_le = any(k in core.core_name.lower() for k in ("snes", "snes9x", "bsnes", "mgba", "gba", "nes", "fceumm", "mesen", "pcsx", "mednafen_psx", "duckstation", "swanstation", "flycast"))
        overlay.script_engine.bind_wram(wram_view, endian="<" if is_le else ">")
        if hasattr(overlay, "build_script_debugger_api"):
            overlay.script_engine.bind_debugger(overlay.build_script_debugger_api())

    def apply_logical_aspect(aspect: float, height: int) -> None:
        sdl2.SDL_RenderSetLogicalSize(renderer, 0, 0)

    def _calc_dock_rects(ww: int, wh: int, aspect: float = 0.0):
        ui_active = bool(getattr(overlay, "visible", False) or getattr(overlay, "_has_open_windows", False))
        crect = overlay.get_central_viewport_rect() if (ui_active and hasattr(overlay, "get_central_viewport_rect")) else None
        bx, by, bw, bh = crect if crect is not None else (0, 0, ww, wh)
        if aspect > 0.0:
            if bw / max(1.0, float(bh)) > aspect:
                dh = bh
                dw = max(1, int(round(dh * aspect)))
            else:
                dw = bw
                dh = max(1, int(round(dw / aspect)))
            dx = bx + (bw - dw) // 2
            dy = by + (bh - dh) // 2
        else:
            dx, dy, dw, dh = bx, by, bw, bh
        return (dx, dy, dw, dh), (dx, wh - (dy + dh), dw, dh)

    def update_core_pointer(win_x: int, win_y: int, pressed: bool) -> None:
        if core is None or not core.game_loaded:
            return
        w, h = ctypes.c_int(0), ctypes.c_int(0)
        sdl2.SDL_GetWindowSize(window, ctypes.byref(w), ctypes.byref(h))
        aspect = getattr(core, "aspect_ratio", 0.0)
        if aspect <= 0.0:
            aspect = core.frame_width / max(1.0, float(core.frame_height))
        (dx, dy, dw, dh), _ = _calc_dock_rects(w.value, h.value, aspect)
        vx, vy, vw, vh = float(dx), float(dy), float(max(1, dw)), float(max(1, dh))

        nx = int(((win_x - vx) / vw) * 65534.0 - 32767.0)
        ny = int(((win_y - vy) / vh) * 65534.0 - 32767.0)
        core.set_pointer(0, nx, ny, pressed)

    def sram_path_for(rom: Path) -> Path:
        base_save = (
            Path(core.save_dir)
            if core is not None
            else (_vd_data_dir() / "saves")
        )
        raw_name = getattr(core, "core_name", "") if core is not None else "default"
        core_slug = (
            "".join(c.lower() if c.isalnum() else "_" for c in raw_name).strip("_") or "default"
        )
        save_root = base_save / core_slug
        save_root.mkdir(parents=True, exist_ok=True)
        return save_root / f"{rom.stem}.srm"

    def state_path_for(rom: Path, slot: int) -> Path:
        base_states = _vd_data_dir() / "states"
        raw_name = getattr(core, "core_name", "") if core is not None else "default"
        core_slug = (
            "".join(c.lower() if c.isalnum() else "_" for c in raw_name).strip("_") or "default"
        )
        state_root = base_states / core_slug
        state_root.mkdir(parents=True, exist_ok=True)
        return state_root / f"{rom.stem}.ss{slot}"

    def get_active_state_thumb(slot: int) -> Path | None:
        if core is None or not core.game_loaded or current_rom is None:
            return None
        sp = state_path_for(current_rom, slot)
        tp = sp.with_name(f"{sp.name}.png")
        return tp if (sp.is_file() and tp.is_file()) else None

    def capture_state_thumbnail(out_path: Path) -> None:
        if core is None or not core.game_loaded:
            return
        try:
            from sdl2 import sdlimage
            w, h = int(core.frame_width), int(core.frame_height)
            if w <= 0 or h <= 0:
                return
            if not core.hw_frame_rendered and core.frame_buffer:
                bpp = 4 if core.pixel_format == RETRO_PIXEL_FORMAT_XRGB8888 else 2
                buf = ctypes.create_string_buffer(core.frame_buffer)
                surf = sdl2.SDL_CreateRGBSurfaceWithFormatFrom(
                    ctypes.cast(buf, ctypes.c_void_p), w, h, bpp * 8, int(core.frame_pitch), get_sdl_pixel_format(core.pixel_format)
                )
                if surf:
                    try:
                        rgba = sdl2.SDL_ConvertSurfaceFormat(surf, sdl2.SDL_PIXELFORMAT_ABGR8888, 0)
                        if rgba:
                            try:
                                sdlimage.IMG_SavePNG(rgba, str(out_path).encode("utf-8"))
                            finally:
                                sdl2.SDL_FreeSurface(rgba)
                    finally:
                        sdl2.SDL_FreeSurface(surf)

        except Exception as exc:
            print(f"[STATE] Thumbnail capture skipped: {exc}")

    HW_RESPAWN_KEYWORDS = (
        "azahar",
        "azahar_libretro",
        "citra",
        "blastem",
        "dolphin",
        "flycast",
        "lrps2",
        "mednafen_psx",
        "melonds",
        "melonds_libretro",
        "melondsds_libretro",
        "n64emu_libretro",
        "parallel_n64_libretro",
        "mupen",
        "mupen64plus_next_libretro",
        "parallel",
        "pcee",
        "pcee2_libretro",
        "pcsx",
        "pcsx_rearmed_libretro",
        "ppsspp",
        "swanstation",
        "xemu",
    )

    def is_fragile_core(path_or_name: str | None) -> bool:
        if not path_or_name:
            return False
        low = str(path_or_name).lower()
        return any(k in low for k in HW_RESPAWN_KEYWORDS)

    def cleanup_and_respawn(
        next_rom: Path | None = None,
        next_core: Path | str | None = None,
    ) -> None:
        """Flushes SRAM and releases audio before replacing the process via os.execv."""
        is_xemu = core is not None and "xemu" in f"{core.core_name} {core_path or ''}".lower()
        if current_rom is not None and core is not None and core.game_loaded and not is_xemu:
            core.save_sram(sram_path_for(current_rom))

        for ctrl in controllers.values():
            sdl2.SDL_GameControllerClose(ctrl)
        if audio_dev > 0 and not is_xemu:
            sdl2.SDL_CloseAudioDevice(audio_dev)

        if getattr(sys, "frozen", False) or "__compiled__" in globals():
            cmd = [sys.argv[0]]
        else:
            cmd = [sys.executable, "-m", "vyperdrive.frontend"]
        if next_rom is not None:
            cmd.extend(["--rom", str(next_rom)])
        if next_core is not None:
            cmd.extend(["--core", str(next_core)])
        if is_xemu:
            if core is not None and core.game_loaded:
                core.unload_rom()
            print(f"[POWER OFF] Replacing xemu process (PID {os.getpid()}) via execv to release qcow2 lock...", flush=True)
            sdl2.SDL_DestroyWindow(window)
        sys.stdout.flush()
        sys.stderr.flush()
        os.execv(cmd[0], cmd)

    def boot_rom(target_rom: Path | None) -> None:
        nonlocal \
            core, \
            core_gl_ctx, \
            fps, \
            sample_rate, \
            max_queued_bytes, \
            tex_w, \
            tex_h, \
            tex_fmt, \
            texture, \
            scanline_tex, \
            audio_dev, \
            obtained_spec
        if core is None:
            print(f"[CORE] No libretro core loaded. Select one under Core -> Load Core ({(".dll" if sys.platform == "win32" else ".so")}).")
            return
        if current_rom is not None and core.game_loaded:
            core.save_sram(sram_path_for(current_rom))

        rewind_buffer.clear()

        if not getattr(core, "is_native_vyper", False) and core.game_loaded and (core.hw_render_enabled or is_fragile_core(core_path)):
            cleanup_and_respawn(next_rom=target_rom, next_core=core_path)

        if "xemu" in f"{core.core_name} {core_path or ''}".lower():
            if os.environ.get("VYPERDRIVE_SYSTEM_DIR"):
                overlay.net_settings.system_dir_override = os.environ["VYPERDRIVE_SYSTEM_DIR"]
                if os.environ.get("XEMU_NET_UDP_LOCAL"):
                    overlay.net_settings.udp_local = os.environ["XEMU_NET_UDP_LOCAL"]
                if os.environ.get("XEMU_NET_UDP_REMOTE"):
                    overlay.net_settings.udp_remote = os.environ["XEMU_NET_UDP_REMOTE"]
            use_force = not bool(os.environ.get("VYPERDRIVE_SYSTEM_DIR"))
            overlay.resolved_udp_remote = apply_network_env(overlay.net_settings, force=use_force)
            for opt_k, opt_v in core.core_options.items():
                if "shader_cache" in opt_k.lower() and opt_v.lower() in ("disabled", "false", "off"):
                    core.set_core_option(opt_k, "enabled")

        saved_opt_path = overlay._core_options_path_for(core.core_name)
        if saved_opt_path.exists():
            try:
                for k, v in json.loads(saved_opt_path.read_text()).items():
                    core.set_core_option(k, v)
            except Exception:
                pass

        overlay.apply_selected_bios()
        sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
        av_info = core.load_rom(target_rom)
        sdl2.SDL_GL_MakeCurrent(window, gl_ctx)
        overlay.core_name = core.core_name
        overlay.set_core_options_schema(core.core_options, core.option_choices, core.option_labels, core.option_visible, core.option_descriptions, core.option_categories)

        if core.hw_render_enabled:
            if core.hw_context_type == RETRO_HW_CONTEXT_OPENGL_CORE:
                sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
                gl_fbo.destroy()
                gl_fbo.destroy_shaders()
                sdl2.SDL_GL_MakeCurrent(window, gl_ctx)
                if core_gl_ctx:
                    sdl2.SDL_GL_DeleteContext(core_gl_ctx)
                req_maj = max(4, int(getattr(core, "hw_version_major", 4) or 4))
                req_min = int(getattr(core, "hw_version_minor", 3) or 3) if req_maj == 4 else int(getattr(core, "hw_version_minor", 0) or 0)
                if req_maj == 4 and req_min < 3:
                    req_min = 3
                sdl2.SDL_GL_SetAttribute(sdl2.SDL_GL_CONTEXT_MAJOR_VERSION, req_maj)
                sdl2.SDL_GL_SetAttribute(sdl2.SDL_GL_CONTEXT_MINOR_VERSION, req_min)
                sdl2.SDL_GL_SetAttribute(
                    sdl2.SDL_GL_CONTEXT_PROFILE_MASK, sdl2.SDL_GL_CONTEXT_PROFILE_CORE
                )
                core_gl_ctx = sdl2.SDL_GL_CreateContext(window)
                sdl2.SDL_GL_SetAttribute(sdl2.SDL_GL_CONTEXT_MAJOR_VERSION, 3)
                sdl2.SDL_GL_SetAttribute(sdl2.SDL_GL_CONTEXT_MINOR_VERSION, 3)
                sdl2.SDL_GL_SetAttribute(
                    sdl2.SDL_GL_CONTEXT_PROFILE_MASK, sdl2.SDL_GL_CONTEXT_PROFILE_COMPATIBILITY
                )
            sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
            if core.hw_context_type == RETRO_HW_CONTEXT_VULKAN:
                if core.vk_context is None:
                    core.vk_context = VulkanHWContext(core.vk_negotiation)
                core.trigger_hw_context_reset()
            else:
                gl_fbo.destroy()
                max_w = max(av_info.geometry.max_width, av_info.geometry.base_width, 1920)
                max_h = max(av_info.geometry.max_height, av_info.geometry.base_height, 1440)
                core.hw_fbo_id = gl_fbo.allocate(
                    max_w, max_h, depth=core.hw_depth, stencil=core.hw_stencil
                )
                core.trigger_hw_context_reset()
            sdl2.SDL_GL_MakeCurrent(window, gl_ctx)
            sdl2.SDL_RenderFlush(renderer)
            overlay.ui.invalidate_textures()

        if target_rom is not None:
            srm_file = sram_path_for(target_rom)
            if srm_file.exists():
                core.load_sram(srm_file)
                if any(k in str(core_path).lower() for k in ("mupen", "parallel")):
                    core.reset()

        fps = av_info.timing.fps if av_info.timing.fps > 0 else 59.92274
        sample_rate = int(av_info.timing.sample_rate) if av_info.timing.sample_rate > 0 else 48000
        # net_host.sample_rate = sample_rate

        if audio_dev > 0 and obtained_spec.freq != sample_rate:
            sdl2.SDL_CloseAudioDevice(audio_dev)
            new_spec = sdl2.SDL_AudioSpec(
                freq=sample_rate, aformat=sdl2.AUDIO_S16LSB, channels=2, samples=512
            )
            audio_dev = sdl2.SDL_OpenAudioDevice(None, 0, new_spec, obtained_spec, 0)
            if audio_dev > 0:
                sdl2.SDL_PauseAudioDevice(audio_dev, 0)
        max_queued_bytes = calc_audio_limits(fps)

        new_fmt = get_sdl_pixel_format(core.pixel_format)
        tex_w, tex_h = core.frame_width, core.frame_height
        tex_fmt = new_fmt

        sdl2.SDL_DestroyTexture(texture)
        sdl2.SDL_DestroyTexture(scanline_tex)

        texture = create_stream_texture(
            renderer,
            tex_fmt,
            tex_w,
            tex_h,
            linear=overlay.video.linear_filter,
        )
        scanline_tex = build_scanline_texture(
            renderer,
            tex_h,
            opacity=overlay.video.scanline_alpha,
        )

        # ntsc filter applies super wide aspect ratio
        # logical_h = tex_h // 2 if tex_h > 240 else tex_h
        # sdl2.SDL_RenderSetLogicalSize(renderer, tex_w, logical_h)
        # ===========================================================
        # the fix:
        if core.hw_render_enabled:
            sdl2.SDL_RenderSetLogicalSize(renderer, 0, 0)
        else:
            apply_logical_aspect(av_info.geometry.aspect_ratio, tex_h)

        sync_overlay_hw()
        core_label = getattr(core, "core_name", None) or (
            Path(core_path).stem if core_path else "unknown"
        )
        overlay.set_core_input_descriptors(core_label, core.input_descriptors, port=0)
        boot_label = target_rom.name if target_rom is not None else "System BIOS"
        print(
            f"[{core_label}] Booted {boot_label} ({tex_w}x{tex_h} @ {fps:.2f} FPS, {sample_rate} Hz)"
        )
        mapping_lines = format_controller_mappings(overlay, core_label)
        if mapping_lines:
            print(f"[{core_label}] P1 Control Mapping:")
            for line in mapping_lines:
                print(line)

    def handle_reset() -> None:
        if core is None or not core.game_loaded or current_rom is None:
            return

        if not getattr(core, "is_native_vyper", False) and (core.hw_render_enabled or is_fragile_core(core_path)):
            cleanup_and_respawn(next_rom=current_rom, next_core=core_path)

        core.save_sram(sram_path_for(current_rom))
        rewind_buffer.clear()
        core.reset()

    def handle_power_off() -> None:
        nonlocal current_rom, tex_w, tex_h, tex_fmt, texture, scanline_tex, fire_tex

        if core is None or not core.game_loaded:
            return

        if not getattr(core, "is_native_vyper", False) and (core.hw_render_enabled or is_fragile_core(core_path)):
            cleanup_and_respawn(next_rom=None, next_core=core_path)

        if current_rom is not None and core.game_loaded:
            core.save_sram(sram_path_for(current_rom))

        # 1. Destroy HW GL resources on core_gl_ctx BEFORE unloading the ROM
        vk_to_close = None
        if core.hw_render_enabled:
            sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
            gl_fbo.destroy()
            core.trigger_hw_context_destroy()
            vk_to_close = core.vk_context
            core.vk_context = None

        core.unload_rom()

        if vk_to_close is not None:
            sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
            vk_to_close.destroy()

        # 2. Switch back to SDL2's gl_ctx and reset any leftover GL state
        sdl2.SDL_GL_MakeCurrent(window, gl_ctx)
        gl_disable_addr = sdl2.SDL_GL_GetProcAddress(b"glDisable")
        if gl_disable_addr:
            glDisable = ctypes.CFUNCTYPE(None, ctypes.c_uint)(gl_disable_addr)
            glDisable(0x0C11)  # GL_SCISSOR_TEST
            glDisable(0x0B90)  # GL_STENCIL_TEST
            glDisable(0x0B71)  # GL_DEPTH_TEST
            glDisable(0x0B44)  # GL_CULL_FACE
        sdl2.SDL_RenderFlush(renderer)

        current_rom = None
        rewind_buffer.clear()
        overlay.paused = True

        if audio_dev > 0:
            sdl2.SDL_ClearQueuedAudio(audio_dev)

        # Restore RGB24 texture & logical size for the idle splash + Doom fire
        tex_w, tex_h = splash_w, splash_h
        tex_fmt = sdl2.SDL_PIXELFORMAT_ABGR8888
        sdl2.SDL_DestroyTexture(texture)
        sdl2.SDL_DestroyTexture(scanline_tex)
        sdl2.SDL_DestroyTexture(fire_tex)
        texture = create_stream_texture(renderer, tex_fmt, tex_w, tex_h, linear=False)
        fire_tex = create_stream_texture(
            renderer,
            sdl2.SDL_PIXELFORMAT_RGB24,
            doom_fire.fw,
            doom_fire.fh,
            linear=False,
        )
        sdl2.SDL_SetTextureBlendMode(texture, sdl2.SDL_BLENDMODE_BLEND)
        sdl2.SDL_UpdateTexture(
            texture, None, fg_rgba_base.ctypes.data_as(ctypes.c_void_p), tex_w * 4
        )
        scanline_tex = build_scanline_texture(renderer, tex_h, opacity=overlay.video.scanline_alpha)
        sdl2.SDL_RenderSetLogicalSize(renderer, 0, 0)
        sync_overlay_hw()

        # remove gpgx!!!
        print(f"[{core.core_name}] Powered off -> returning to idle splash")

    def handle_load_rom(new_rom: Path) -> None:

        nonlocal current_rom
        if core is None:
            print(f"[CORE] No libretro core loaded. Select one under Core -> Load Core ({(".dll" if sys.platform == "win32" else ".so")}).")
            return
        current_rom = new_rom
        boot_rom(current_rom)
        overlay.paused = False

    def handle_boot_bios() -> None:
        nonlocal current_rom
        if core is None:
            return
        current_rom = None
        boot_rom(None)
        overlay.paused = False
        # overlay.visible = False

    pending_core_path: Path | None = None

    def handle_load_core(new_core_path: Path) -> None:
        nonlocal pending_core_path
        pending_core_path = new_core_path

    def handle_quit() -> None:

        nonlocal running
        running = False

    def toggle_fullscreen() -> None:
        flags = sdl2.SDL_GetWindowFlags(window)
        is_fs = bool(flags & sdl2.SDL_WINDOW_FULLSCREEN_DESKTOP)
        sdl2.SDL_SetWindowFullscreen(window, 0 if is_fs else sdl2.SDL_WINDOW_FULLSCREEN_DESKTOP)

    def capture_hw_thumbnail(out_path: Path) -> bool:
        try:
            from sdl2 import sdlimage
            glReadPixels = gl_fbo._proc(b"glReadPixels", None, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p)
            gl_fbo.glPixelStorei(0x0D05, 1)
            raw = None
            bw, bh = int(core.frame_width), int(core.frame_height)
            vk_tex_id = locals().get("self_last_vk_tex", 0)
            if core.vk_context is not None and vk_tex_id and bw > 0 and bh > 0:
                fid = ctypes.c_uint(0)
                gl_fbo.glGenFramebuffers(1, ctypes.byref(fid))
                tmp_fbo = int(fid.value)
                gl_fbo.glBindFramebuffer(gl_fbo.GL_READ_FRAMEBUFFER, tmp_fbo)
                gl_fbo.glFramebufferTexture2D(gl_fbo.GL_READ_FRAMEBUFFER, gl_fbo.GL_COLOR_ATTACHMENT0, gl_fbo.GL_TEXTURE_2D, int(vk_tex_id), 0)
                cand = np.empty((bh, bw, 4), dtype=np.uint8)
                glReadPixels(0, 0, bw, bh, gl_fbo.GL_RGBA, gl_fbo.GL_UNSIGNED_BYTE, cand.ctypes.data_as(ctypes.c_void_p))
                gl_fbo.glBindFramebuffer(gl_fbo.GL_READ_FRAMEBUFFER, 0)
                fid = ctypes.c_uint(tmp_fbo)
                gl_fbo.glDeleteFramebuffers(1, ctypes.byref(fid))
                if cand[:, :, :3].any():
                    raw = np.ascontiguousarray(cand[::-1])
            elif core.vk_context is None and gl_fbo.fbo and bw > 0 and bh > 0:
                gl_fbo.glBindFramebuffer(gl_fbo.GL_READ_FRAMEBUFFER, gl_fbo.fbo)
                cand = np.empty((bh, bw, 4), dtype=np.uint8)
                glReadPixels(0, 0, bw, bh, gl_fbo.GL_RGBA, gl_fbo.GL_UNSIGNED_BYTE, cand.ctypes.data_as(ctypes.c_void_p))
                gl_fbo.glBindFramebuffer(gl_fbo.GL_READ_FRAMEBUFFER, 0)
                if cand[:, :, :3].any():
                    raw = np.ascontiguousarray(cand[::-1]) if core.hw_bottom_left_origin else cand
            if raw is not None and bw > 0 and bh > 0:
                raw[:, :, 3] = 255
                surf = sdl2.SDL_CreateRGBSurfaceWithFormatFrom(raw.ctypes.data_as(ctypes.c_void_p), bw, bh, 32, bw * 4, sdl2.SDL_PIXELFORMAT_ABGR8888)
                if surf:
                    try:
                        sdlimage.IMG_SavePNG(surf, str(out_path).encode("utf-8"))
                    finally:
                        sdl2.SDL_FreeSurface(surf)
                return True
        except Exception as exc:
            print(f"[STATE] Pre-serialize HW thumbnail skipped: {exc}")
        return False

    ghost_recorder = GhostRecorder()
    ghost_player = GhostPlayer()
    scout_engine = ScoutEngine(workers=2)
    idle_frames = 0
    boot_frames = 0
    title_scout_tried = False
    pending_hw_thumb: Path | None = None

    def handle_save_state(slot: int | None = None) -> None:

        nonlocal pending_hw_thumb
        if core is None or not core.game_loaded or current_rom is None:
            return

        s = overlay.state_slot if slot is None else slot
        state_path = state_path_for(current_rom, s)
        tp = state_path.with_name(f"{state_path.name}.png")

        use_hw_ctx = bool(core.hw_frame_rendered and core_gl_ctx)
        pre_captured = False
        if use_hw_ctx:
            sdl2.SDL_RenderFlush(renderer)
            sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
        try:
            if use_hw_ctx:
                pre_captured = capture_hw_thumbnail(tp)
            blob = core.serialize_state(compress_level=3)
        finally:
            if use_hw_ctx:
                sdl2.SDL_GL_MakeCurrent(window, gl_ctx)
                sdl2.SDL_RenderFlush(renderer)
                overlay.ui.invalidate_textures()

        if blob:
            state_path.write_bytes(blob)
            if core.hw_frame_rendered:
                if pre_captured:
                    overlay.ui.clear_image_cache()
                else:
                    pending_hw_thumb = tp
            else:
                capture_state_thumbnail(tp)
                overlay.ui.clear_image_cache()
            print(f"[STATE] Saved -> {state_path.name} ({len(blob)} bytes)")

    def handle_load_state(slot: int | None = None) -> bool:

        if core is None or not core.game_loaded or current_rom is None:
            return False

        s = overlay.state_slot if slot is None else slot

        state_path = state_path_for(current_rom, s)
        if not state_path.exists():
            print(f"[STATE] No save state found: {state_path.name}")
            return False

        raw_state = state_path.read_bytes()
        use_hw_ctx = bool(core.hw_frame_rendered and core_gl_ctx)
        if use_hw_ctx:
            sdl2.SDL_RenderFlush(renderer)
            sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
        try:
            ok = core.deserialize_state(raw_state)
        finally:
            if use_hw_ctx:
                sdl2.SDL_GL_MakeCurrent(window, gl_ctx)
                sdl2.SDL_RenderFlush(renderer)
                overlay.ui.invalidate_textures()

        if ok:
            rewind_buffer.clear()
            print(f"[STATE] Loaded <- {state_path.name}")
            if overlay.ghost_replay_mode and not core.hw_render_enabled:
                ghost_disk = _ghost_path_for(core, current_rom)
                finished = ghost_recorder.stop()
                if finished is not None:
                    ghost_recorder.save_to_disk(ghost_disk)
                overlay.ghost_status_txt = ""
                replay_rec = ghost_recorder.last_completed or ghost_recorder.load_from_disk(ghost_disk)
                if replay_rec is not None and core_path is not None:
                    ghost_player.start(core_path, current_rom, replay_rec, core.core_options)
        return bool(ok)

    def handle_launch_p2_instance() -> str:
        import subprocess

        try:
            p2_sys = prepare_p2_system_dir()
            write_xemu_net_cfg(p2_sys, "127.0.0.1:9998", "127.0.0.1:9999")
            env = os.environ.copy()
            env["VYPERDRIVE_SYSTEM_DIR"] = str(p2_sys)
            env["XEMU_NET_UDP_LOCAL"] = "127.0.0.1:9998"
            env["XEMU_NET_UDP_REMOTE"] = "127.0.0.1:9999"
            if getattr(sys, "frozen", False) or "__compiled__" in globals():
                cmd = [sys.argv[0]]
            else:
                cmd = [sys.executable, "-m", "vyperdrive.frontend"]
            if current_rom is not None:
                cmd.extend(["--rom", str(current_rom)])
            if core_path is not None:
                cmd.extend(["--core", str(core_path)])
            subprocess.Popen(cmd, env=env, close_fds=True, start_new_session=True)
            return f"Launched P2 instance (sys={p2_sys.name}, 9998 <-> 9999)"
        except Exception as exc:
            return f"Failed to launch P2: {exc}"

    def handle_shader_changed(shader_path: Path | None) -> None:
        sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
        try:
            gl_fbo.load_libretro_shader(shader_path)
            if shader_path is not None:
                for k, v in overlay.video.shader_params.get(str(shader_path), {}).items():
                    gl_fbo.set_shader_parameter(k, float(v))
            print(f"[SHADER] Loaded -> {shader_path.name if shader_path else 'None'}")
        except Exception as exc:
            print(f"[SHADER] Failed to load {shader_path}: {exc}")
        finally:
            sdl2.SDL_GL_MakeCurrent(window, gl_ctx)

    overlay = VyperOverlay(
        window=window,
        renderer=renderer,
        rom_dir=default_rom_dir,
        core_dir=Path(core_path).resolve().parent if core_path else None,
        on_reset=handle_reset,
        on_power_off=handle_power_off,
        on_load_rom=handle_load_rom,
        on_boot_bios=handle_boot_bios,
        on_load_core=handle_load_core,
        on_quit=handle_quit,
        on_toggle_fullscreen=toggle_fullscreen,
        on_save_state=handle_save_state,
        on_load_state=handle_load_state,
        get_state_thumb_path=get_active_state_thumb,
        on_core_option_changed=lambda k, v: (
            (core.set_core_option(k, v), overlay.dynamic_option_visible.update(core.option_visible)) if core is not None else None
        ),
        on_shader_changed=handle_shader_changed,
        get_shader_parameters=gl_fbo.get_shader_parameters,
        on_shader_param_changed=gl_fbo.set_shader_parameter,
        on_launch_p2_instance=handle_launch_p2_instance,
        # net_host=net_host,
    )
    def _ghost_record_start() -> None:
        if core is None or not core.game_loaded or current_rom is None or core.hw_render_enabled:
            return
        scout_engine.stop()
        ghost_player.stop()
        blob = core.serialize_state(compress_level=3)
        if blob:
            overlay.ghost_status_txt = "REC GHOST"
            ghost_recorder.start(core.core_name, current_rom.name, blob, sprite_lock=overlay.ghost_tune.sprite_lock_mode)

    def _ghost_record_stop() -> None:
        if current_rom is None:
            return
        finished = ghost_recorder.stop()
        overlay.ghost_status_txt = ""
        if finished is not None:
            out_p = _ghost_path_for(core, current_rom, unique=True)
            ghost_recorder.save_to_disk(out_p)
            overlay.ghost_recordings_dir = out_p.parent
            overlay.ghost_loaded_name = out_p.name
            overlay._ghost_files_cache = None

    def _ghost_load_file(ghost_p: Path) -> None:
        rec = ghost_recorder.load_from_disk(ghost_p)
        if rec is not None:
            ghost_recorder.last_completed = rec
            overlay.ghost_loaded_name = ghost_p.name
            overlay.ghost_status_txt = f"Loaded {ghost_p.stem}"
        else:
            overlay.ghost_status_txt = f"Failed: {ghost_p.name}"

    def _ghost_play() -> None:
        if core is None or not core.game_loaded or current_rom is None or core_path is None or core.hw_render_enabled:
            return
        if ghost_recorder.recording:
            _ghost_record_stop()
        ghost_disk = _ghost_path_for(core, current_rom)
        replay_rec = ghost_recorder.last_completed or ghost_recorder.load_from_disk(ghost_disk)
        if replay_rec is not None:
            ghost_player.start(core_path, current_rom, replay_rec, core.core_options)
        else:
            print("[GHOST] No ghost recording found to play.")

    def _ghost_stop() -> None:
        ghost_player.stop()
        overlay.ghost_status_txt = ""

    overlay.on_ghost_record_start = _ghost_record_start
    overlay.on_ghost_record_stop = _ghost_record_stop
    overlay.on_ghost_play = _ghost_play
    overlay.on_ghost_stop = _ghost_stop
    overlay.on_ghost_load_file = _ghost_load_file
    from .ui.input.ghost_wheel_overlay import GhostWheelOverlay
    ghost_wheel = GhostWheelOverlay(
        on_record_start=_ghost_record_start,
        on_record_stop=_ghost_record_stop,
        on_play=_ghost_play,
        on_stop=_ghost_stop,
        on_load_file=_ghost_load_file,
    )
    overlay.ghost_wheel = ghost_wheel
    overlay.scout_engine = scout_engine
    from .overlay import THEME_PRESETS as _THEME_PRESETS
    from pathlib import Path as _GwPath
    _gw_themes_dir = _vd_data_dir() / "themes"
    _gw_themes_dir.mkdir(parents=True, exist_ok=True)
    def _gw_set_theme(name: str) -> None:
        overlay.theme.preset = name; overlay.theme.save(); overlay.apply_theme()
    def _gw_set_rounding(val: int) -> None:
        overlay.theme.rounding = float(max(0, min(10, int(val)))); overlay.theme.save(); overlay.apply_theme()
    def _gw_set_borders(flag: bool) -> None:
        overlay.theme.border_size = 1.0 if flag else 0.0; overlay.theme.save(); overlay.apply_theme()
    def _gw_set_doom_fire(flag: bool) -> None:
        overlay.theme.doom_fire = bool(flag); overlay.theme.save()
    def _gw_set_sheet(name: str | None) -> None:
        overlay.theme.button_sprite_path = (_gw_themes_dir / name) if name else None; overlay.theme.save()
    from .ui.input.guide_wheel_overlay import GuideWheelOverlay
    guide_wheel = GuideWheelOverlay(
        on_reset=handle_reset,
        on_load_rom=handle_load_rom,
        on_load_core=handle_load_core,
        get_rom_dir=lambda: overlay.rom_dir,
        set_rom_dir=lambda p: (setattr(overlay, "rom_dir", p), overlay.refresh_rom_list()),
        get_core_dir=lambda: overlay.core_dir,
        set_core_dir=lambda p: setattr(overlay, "core_dir", p),
        get_valid_exts=lambda: (
            {str(e).lower().lstrip(".") for e in (getattr(core, "valid_extensions", None) or ())}
            if core is not None
            else set()
        ),
        set_paused=lambda flag: setattr(overlay, "paused", bool(flag)),
        get_paused=lambda: bool(overlay.paused),
        on_save_state=handle_save_state,
        on_load_state=handle_load_state,
        get_state_slot=lambda: int(getattr(overlay, "state_slot", 0)),
        set_state_slot=lambda s: setattr(overlay, "state_slot", int(s) % 10),
        get_themes=lambda: list(_THEME_PRESETS),
        get_theme=lambda: str(overlay.theme.preset),
        on_set_theme=_gw_set_theme,
        get_corner_rounding=lambda: float(overlay.theme.rounding),
        set_corner_rounding=_gw_set_rounding,
        get_widget_borders=lambda: bool(overlay.theme.border_size > 0.0),
        set_widget_borders=_gw_set_borders,
        get_doom_fire=lambda: bool(overlay.theme.doom_fire),
        set_doom_fire=_gw_set_doom_fire,
        get_button_sheets=lambda: [x.name for x in sorted(_gw_themes_dir.glob("*.png"))],
        get_button_sheet=lambda: overlay.theme.button_sprite_path.name if overlay.theme.button_sprite_path else None,
        set_button_sheet=_gw_set_sheet,
        get_themes_dir=lambda: _gw_themes_dir,
    )
    overlay.guide_wheel = guide_wheel
    if core is not None and current_rom is not None:
        overlay.ghost_recordings_dir = _ghost_path_for(core, current_rom).parent
        overlay._ghost_files_cache = None
    overlay.resolved_udp_remote = initial_resolved_remote
    if os.environ.get("VYPERDRIVE_SYSTEM_DIR"):
        overlay.net_settings.system_dir_override = os.environ["VYPERDRIVE_SYSTEM_DIR"]
        if os.environ.get("XEMU_NET_UDP_LOCAL"):
            overlay.net_settings.udp_local = os.environ["XEMU_NET_UDP_LOCAL"]
        if os.environ.get("XEMU_NET_UDP_REMOTE"):
            overlay.net_settings.udp_remote = os.environ["XEMU_NET_UDP_REMOTE"]
    if core is not None:
        overlay.core_name = core.core_name
        overlay.set_valid_extensions(core.valid_extensions)
        overlay.set_core_input_descriptors(core.core_name, core.input_descriptors, port=0)
        overlay.set_core_options_schema(core.core_options, core.option_choices, core.option_labels, core.option_visible, core.option_descriptions, core.option_categories)
        for k, v in overlay.core_opts.to_libretro_dict().items():
            core.set_core_option(k, v)
        overlay.refresh_bios_list()
        overlay.apply_selected_bios()

    if overlay.video.shader_path is not None:
        handle_shader_changed(overlay.video.shader_path)

    # TODO: these settings are supposed to be saved to the config file!
    # overlay.video.scanlines = True
    # overlay.video.linear_filter = False # doesn't get saved!
    # =================================================================

    def load_idle_splash(img_path: Path | None) -> np.ndarray | None:
        nonlocal texture, scanline_tex, tex_w, tex_h
        if img_path is None or not img_path.exists():
            return None
        try:
            from sdl2 import sdlimage

            raw_surf = sdlimage.IMG_Load(str(img_path).encode("utf-8"))
            if not raw_surf:
                return None
            rgb_surf = sdl2.SDL_ConvertSurfaceFormat(raw_surf, sdl2.SDL_PIXELFORMAT_RGB24, 0)
            sdl2.SDL_FreeSurface(raw_surf)
            if not rgb_surf:
                return None
            try:
                sw = int(rgb_surf.contents.w)
                sh = int(rgb_surf.contents.h)
                pitch = int(rgb_surf.contents.pitch)
                pixels = rgb_surf.contents.pixels
                if (sw, sh) != (tex_w, tex_h):
                    sdl2.SDL_DestroyTexture(texture)
                    sdl2.SDL_DestroyTexture(scanline_tex)
                    tex_w, tex_h = sw, sh
                    texture = create_stream_texture(
                        renderer, sdl2.SDL_PIXELFORMAT_RGB24, tex_w, tex_h, linear=False
                    )
                    scanline_tex = build_scanline_texture(
                        renderer, tex_h, opacity=overlay.video.scanline_alpha
                    )
                arr = np.empty((sh, pitch), dtype=np.uint8)
                ctypes.memmove(arr.ctypes.data, pixels, sh * pitch)
                print(f"[SPLASH] Loaded {img_path.name} ({sw}x{sh})")
                return np.ascontiguousarray(arr[:, : sw * 3].reshape((sh, sw, 3)))
            finally:
                sdl2.SDL_FreeSurface(rgb_surf)
        except Exception as exc:
            print(f"[SPLASH] Could not load {img_path}: {exc}")
            return None

    def _accent_for_preset(preset_name: str) -> tuple[int, int, int]:
        pal = THEME_PRESETS.get(preset_name)
        if pal and "accent" in pal:
            a = pal["accent"]
            return (int(a[0] * 255), int(a[1] * 255), int(a[2] * 255))
        return (255, 62, 66)

    splash_bg = load_idle_splash(find_splash_image())
    splash_w, splash_h = tex_w, tex_h
    logo_base, logo_mask, logo_fire_mask = build_vyperdrive_boot_logo(
        tex_w,
        tex_h,
        bg_fb=theme_splash_image(splash_bg, overlay.theme.preset),
        accent_rgb=_accent_for_preset(overlay.theme.preset),
    )
    logo_fire_mask_u8 = np.ascontiguousarray((logo_fire_mask.astype(np.uint8)) * 255)

    def handle_theme_changed(preset_name: str) -> None:
        nonlocal logo_base, logo_mask, logo_fire_mask, logo_fire_mask_u8
        if "fg_rgba_base" not in locals():
            return
        logo_base, logo_mask, logo_fire_mask = build_vyperdrive_boot_logo(
            splash_w,
            splash_h,
            bg_fb=theme_splash_image(splash_bg, preset_name),
            accent_rgb=_accent_for_preset(preset_name),
        )
        logo_fire_mask_u8 = np.ascontiguousarray((logo_fire_mask.astype(np.uint8)) * 255)
        fg_rgba_base[:, :, :3] = logo_base
        fg_rgba_work[:, :, :3] = logo_base
        if "doom_fire" in locals():
            doom_fire.set_theme(preset_name)
        if core is None or not core.game_loaded:
            sdl2.SDL_UpdateTexture(
                texture, None, fg_rgba_base.ctypes.data_as(ctypes.c_void_p), splash_w * 4
            )

    overlay.on_theme_changed = handle_theme_changed
    yy, xx = np.indices((tex_h, tex_w), dtype=np.float32)
    logo_diag_grid = xx + yy * 0.85
    doom_fire = VyperDoomFire(tex_w, tex_h, pixel_scale=2, preset_name=overlay.theme.preset)
    for _ in range(160):
        doom_fire.step()

    fire_tex = create_stream_texture(
        renderer, sdl2.SDL_PIXELFORMAT_RGB24, doom_fire.fw, doom_fire.fh, linear=False
    )

    # Pre-built RGBA foreground mask (alpha=0 where Doom fire shows through)
    fg_rgba_base = np.zeros((tex_h, tex_w, 4), dtype=np.uint8)
    fg_rgba_base[:, :, :3] = logo_base
    fg_rgba_base[:, :, 3] = np.where(logo_fire_mask, 0, 255)
    fg_rgba_work = fg_rgba_base.copy()

    splash_composite_rgb = logo_base.copy()
    fire_row_idx = (np.arange(tex_h) * doom_fire.fh) // tex_h
    fire_col_idx = (np.arange(tex_w) * doom_fire.fw) // tex_w
    fire_lookup = np.ix_(fire_row_idx, fire_col_idx)

    if current_rom is not None:
        boot_rom(current_rom)
        # overlay.visible = False
    else:
        sdl2.SDL_DestroyTexture(texture)
        tex_fmt = sdl2.SDL_PIXELFORMAT_ABGR8888
        texture = create_stream_texture(renderer, tex_fmt, tex_w, tex_h, linear=False)
        sdl2.SDL_SetTextureBlendMode(texture, sdl2.SDL_BLENDMODE_BLEND)
        sdl2.SDL_RenderSetLogicalSize(renderer, 0, 0)
        sdl2.SDL_UpdateTexture(
            texture, None, fg_rgba_base.ctypes.data_as(ctypes.c_void_p), tex_w * 4
        )
    controllers: dict[int, ctypes.c_void_p] = {}
    inst_to_port: dict[int, int] = {}

    def open_controller_for_slot(device_index: int) -> None:
        if len(controllers) >= 2 or not sdl2.SDL_IsGameController(device_index):
            return
        ctrl = sdl2.SDL_GameControllerOpen(device_index)
        if not ctrl:
            return
        joy = sdl2.SDL_GameControllerGetJoystick(ctrl)
        inst_id = int(sdl2.SDL_JoystickInstanceID(joy))
        if inst_id in inst_to_port:
            sdl2.SDL_GameControllerClose(ctrl)
            return
        port = 0 if 0 not in controllers else 1
        controllers[port] = ctrl
        inst_to_port[inst_id] = port
        name = sdl2.SDL_GameControllerName(ctrl).decode("utf-8", errors="replace")
        print(f"Player {port + 1} Controller connected: {name}")

    for idx in range(sdl2.SDL_NumJoysticks()):
        open_controller_for_slot(idx)

    kb_bits = 0
    pad_bits: dict[int, int] = {0: 0, 1: 0}
    stick_bits: dict[int, int] = {0: 0, 1: 0}
    DEADZONE = 12000

    kb_rewind = False
    fast_forward = False
    event = sdl2.SDL_Event()
    frame = 0
    window_start = time.perf_counter()

    try:
        while running and not (core is not None and core.shutdown_requested):
            frame_start = time.perf_counter()

            if pending_core_path is not None:
                target_core = pending_core_path
                pending_core_path = None
                if core is not None and (
                    core.game_loaded or core.hw_render_enabled or is_fragile_core(core_path)
                ):
                    cleanup_and_respawn(next_rom=None, next_core=target_core)
                was_hw = core is not None and core.hw_render_enabled
                ghost_player.stop()
                if core is not None:
                    if was_hw and core_gl_ctx:
                        sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
                        gl_fbo.destroy()
                        gl_fbo.destroy_shaders()
                    core.close()
                    core = None
                    if was_hw and core_gl_ctx:
                        sdl2.SDL_GL_MakeCurrent(window, gl_ctx)
                        sdl2.SDL_GL_DeleteContext(core_gl_ctx)
                        core_gl_ctx = sdl2.SDL_GL_CreateContext(window)
                        sdl2.SDL_GL_MakeCurrent(window, gl_ctx)
                        if overlay.video.shader_path is not None:
                            handle_shader_changed(overlay.video.shader_path)
                        sdl2.SDL_RenderFlush(renderer)
                        overlay.ui.invalidate_textures()

                core_path = str(target_core.resolve())
                core = load_emulation_core(core_path)
                if core is None:
                    core_path = None
                    sync_overlay_hw()
                    overlay.set_valid_extensions([])
                    overlay.set_core_input_descriptors("", {}, port=0)
                    overlay.set_core_options_schema({}, {}, {}, {}, {}, {})
                    overlay.core_name = ""
                else:
                    core.hw_proc_resolver = sdl2.SDL_GL_GetProcAddress

                    for k, v in overlay.core_opts.to_libretro_dict().items():
                        core.set_core_option(k, v)

                    overlay.set_core_input_descriptors(core.core_name, core.input_descriptors, port=0)
                    overlay.set_core_options_schema(
                        core.core_options, core.option_choices, core.option_labels, core.option_visible, core.option_descriptions, core.option_categories
                    )
                    overlay.set_valid_extensions(core.valid_extensions)

                    overlay.core_name = core.core_name
                    overlay.refresh_bios_list()
                    overlay.apply_selected_bios()
                    sync_overlay_hw()
                    print(f"[CORE] Loaded {core.core_name} ({target_core.name})")

            touch_mode = (
                (
                    (v.lower() for k, v in core.core_options.items() if "touch_mode" in k.lower()),
                    "touch",
                )
                if core is not None
                else "touch"
            )

            want_rel_mouse = (
                core is not None
                and core.game_loaded
                and not overlay.paused
                and not overlay.visible
                and "melonds" in core.core_name.lower()
                and touch_mode == "mouse"
            )
            sdl2.SDL_SetRelativeMouseMode(sdl2.SDL_TRUE if want_rel_mouse else sdl2.SDL_FALSE)
            sdl2.SDL_ShowCursor(sdl2.SDL_DISABLE if want_rel_mouse else sdl2.SDL_ENABLE)
            if not want_rel_mouse and core is not None:
                core.mouse_buttons.clear()
                if overlay.paused or overlay.visible:
                    core.pointer_pressed.clear()

            while sdl2.SDL_PollEvent(ctypes.byref(event)) != 0:
                if event.type == sdl2.SDL_QUIT:
                    running = False
                    continue

                if overlay.handle_event(event):
                    continue

                key_map = overlay.bindings.key_map
                pad_btn_map = overlay.bindings.pad_btn_map

                if event.type == sdl2.SDL_KEYDOWN:
                    sym = event.key.keysym.sym
                    if getattr(core, "is_native_vyper", False):
                        prof0 = core.get_native_profile(0)
                        for b_idx, bound_sym in prof0.key_for_bit.items():
                            if bound_sym == sym:
                                core.set_native_button_bit(0, b_idx, True)
                    elif sym in key_map:
                        kb_bits |= 1 << key_map[sym]
                    elif sym == sdl2.SDLK_BACKSPACE:
                        kb_rewind = True
                    elif sym == sdl2.SDLK_TAB:
                        fast_forward = True
                    elif sym == sdl2.SDLK_F5:
                        handle_save_state()
                    elif sym == sdl2.SDLK_F8:
                        handle_load_state()
                    elif sym == sdl2.SDLK_F6 and getattr(overlay, "show_debugger_lite", False):
                        overlay.paused = not overlay.paused
                        overlay.dbg_step_frames_pending = 0
                        overlay.dbg_status_msg = "Paused (F6)" if overlay.paused else "Running (F6)"
                    elif sym == sdl2.SDLK_F10 and getattr(overlay, "show_debugger_lite", False):
                        overlay.paused = True
                        overlay.dbg_step_frames_pending = 1
                        overlay.dbg_status_msg = "Stepped +1f (F10)" 
                    elif sym == sdl2.SDLK_F11 or (
                        sym == sdl2.SDLK_RETURN and (event.key.keysym.mod & sdl2.KMOD_ALT)
                    ):
                        toggle_fullscreen()

                elif event.type == sdl2.SDL_KEYUP:
                    sym = event.key.keysym.sym
                    if getattr(core, "is_native_vyper", False):
                        prof0 = core.get_native_profile(0)
                        for b_idx, bound_sym in prof0.key_for_bit.items():
                            if bound_sym == sym:
                                core.set_native_button_bit(0, b_idx, False)
                    elif sym in key_map:
                        kb_bits &= ~(1 << key_map[sym])
                    elif sym == sdl2.SDLK_BACKSPACE:
                        kb_rewind = False
                    elif sym == sdl2.SDLK_TAB:
                        fast_forward = False

                elif event.type == sdl2.SDL_CONTROLLERDEVICEADDED:
                    open_controller_for_slot(event.cdevice.which)

                elif event.type == sdl2.SDL_CONTROLLERDEVICEREMOVED:
                    inst_id = int(event.cdevice.which)
                    port = inst_to_port.pop(inst_id, None)
                    if port is not None:
                        ctrl = controllers.pop(port, None)
                        if ctrl is not None:
                            sdl2.SDL_GameControllerClose(ctrl)
                        pad_bits[port] = 0
                        stick_bits[port] = 0
                        if core is not None and getattr(core, "is_native_vyper", False):
                            core.clear_native_port(port)
                        elif core is not None:
                            for idx in (
                                RETRO_DEVICE_INDEX_ANALOG_LEFT,
                                RETRO_DEVICE_INDEX_ANALOG_RIGHT,
                            ):
                                for ax in (RETRO_DEVICE_ID_ANALOG_X, RETRO_DEVICE_ID_ANALOG_Y):
                                    core.set_analog(port, idx, ax, 0)
                            core.set_analog(
                                port, RETRO_DEVICE_INDEX_ANALOG_BUTTON, RETRO_DEVICE_ID_JOYPAD_L2, 0
                            )
                            core.set_analog(
                                port, RETRO_DEVICE_INDEX_ANALOG_BUTTON, RETRO_DEVICE_ID_JOYPAD_R2, 0
                            )
                        print(f"Player {port + 1} Controller disconnected")

                elif event.type == sdl2.SDL_CONTROLLERBUTTONDOWN:
                    port = inst_to_port.get(int(event.cbutton.which))
                    if port is not None:
                        btn = int(event.cbutton.button)
                        if guide_wheel.handle_button_event(btn, True, blocked=False):
                            continue
                        if ghost_wheel.handle_button_event(
                            btn,
                            True,
                            core=core,
                            current_rom=current_rom,
                            core_path=core_path,
                            blocked=False,
                            is_recording=ghost_recorder.recording,
                            is_playing=ghost_player.active,
                        ):
                            continue
                        if getattr(core, "is_native_vyper", False):
                            prof = core.get_native_profile(port)
                            for b_idx, bound_btn in prof.pad_btn_for_bit.items():
                                if bound_btn == btn:
                                    core.set_native_button_bit(port, b_idx, True)
                        else:
                            p_map = overlay.bindings_for_port(port).pad_btn_map
                            if btn in p_map:
                                pad_bits[port] |= 1 << p_map[btn]

                elif event.type == sdl2.SDL_CONTROLLERBUTTONUP:
                    port = inst_to_port.get(int(event.cbutton.which))
                    if port is not None:
                        btn = int(event.cbutton.button)
                        if guide_wheel.handle_button_event(btn, False, blocked=False):
                            continue
                        if ghost_wheel.handle_button_event(
                            btn,
                            False,
                            core=core,
                            current_rom=current_rom,
                            core_path=core_path,
                            blocked=False,
                            is_recording=ghost_recorder.recording,
                            is_playing=ghost_player.active,
                        ):
                            continue
                        if getattr(core, "is_native_vyper", False):
                            prof = core.get_native_profile(port)
                            for b_idx, bound_btn in prof.pad_btn_for_bit.items():
                                if bound_btn == btn:
                                    core.set_native_button_bit(port, b_idx, False)
                        else:
                            p_map = overlay.bindings_for_port(port).pad_btn_map
                            if btn in p_map:
                                pad_bits[port] &= ~(1 << p_map[btn])

                elif event.type == sdl2.SDL_CONTROLLERAXISMOTION:
                    port = inst_to_port.get(int(event.caxis.which))
                    if port is None:
                        continue
                    axis = int(event.caxis.axis)
                    val = int(event.caxis.value)
                    if guide_wheel.handle_axis_event(axis, val):
                        continue
                    if ghost_wheel.handle_axis_event(
                        axis,
                        val,
                        core=core,
                        current_rom=current_rom,
                        core_path=core_path,
                        blocked=False,
                        is_recording=ghost_recorder.recording,
                        is_playing=ghost_player.active,
                    ):
                        continue
                    if getattr(core, "is_native_vyper", False):
                        core.set_native_axis_raw(port, axis, val)
                        continue
                    p_map = overlay.bindings_for_port(port).pad_btn_map
                    norm_val = 0 if abs(val) < DEADZONE else max(-32767, min(32767, val))

                    if axis in (
                        sdl2.SDL_CONTROLLER_AXIS_TRIGGERLEFT,
                        sdl2.SDL_CONTROLLER_AXIS_TRIGGERRIGHT,
                    ):
                        trig_val = max(0, min(32767, val))
                        pressed = trig_val > 8000
                        virt_btn = -100 if axis == sdl2.SDL_CONTROLLER_AXIS_TRIGGERLEFT else -101
                        retro_id = p_map.get(
                            virt_btn,
                            RETRO_DEVICE_ID_JOYPAD_L2
                            if axis == sdl2.SDL_CONTROLLER_AXIS_TRIGGERLEFT
                            else RETRO_DEVICE_ID_JOYPAD_R2,
                        )
                        if pressed:
                            pad_bits[port] |= 1 << retro_id
                        else:
                            pad_bits[port] &= ~(1 << retro_id)

                        if core is not None:
                            core.set_analog(port, RETRO_DEVICE_INDEX_ANALOG_BUTTON, retro_id, trig_val)

                    if core is not None:
                        is_ds_core = "melonds" in core.core_name.lower()
                        r_val = scale_stylus_axis(val) if is_ds_core else norm_val
                        if axis == sdl2.SDL_CONTROLLER_AXIS_LEFTX:
                            core.set_analog(
                                port,
                                RETRO_DEVICE_INDEX_ANALOG_LEFT,
                                RETRO_DEVICE_ID_ANALOG_X,
                                norm_val,
                            )
                        elif axis == sdl2.SDL_CONTROLLER_AXIS_LEFTY:
                            core.set_analog(
                                port,
                                RETRO_DEVICE_INDEX_ANALOG_LEFT,
                                RETRO_DEVICE_ID_ANALOG_Y,
                                norm_val,
                            )
                        elif axis == sdl2.SDL_CONTROLLER_AXIS_RIGHTX:
                            core.set_analog(
                                port, RETRO_DEVICE_INDEX_ANALOG_RIGHT, RETRO_DEVICE_ID_ANALOG_X, r_val
                            )
                        elif axis == sdl2.SDL_CONTROLLER_AXIS_RIGHTY:
                            core.set_analog(
                                port, RETRO_DEVICE_INDEX_ANALOG_RIGHT, RETRO_DEVICE_ID_ANALOG_Y, r_val
                            )

                    # Only mirror left stick to digital D-pad on 2D cores (keeps N64/3D analog sticks independent)
                    is_3d_core = core is not None and any(
                        k in core.core_name.lower()
                        for k in (
                            "mupen",
                            "parallel",
                            "flycast",
                            "pcsx",
                            "mednafen_psx",
                            "ppsspp",
                            "dolphin",
                            "lrps2",
                            "swanstation",
                            "azahar",
                            "citra",
                            "melonds",
                            "pcee",
                            "xemu",
                        )
                    )
                    if not is_3d_core:
                        lr_mask = (1 << RETRO_DEVICE_ID_JOYPAD_LEFT) | (
                            1 << RETRO_DEVICE_ID_JOYPAD_RIGHT
                        )
                        ud_mask = (1 << RETRO_DEVICE_ID_JOYPAD_UP) | (
                            1 << RETRO_DEVICE_ID_JOYPAD_DOWN
                        )
                        if axis == sdl2.SDL_CONTROLLER_AXIS_LEFTX:
                            stick_bits[port] &= ~lr_mask
                            if val < -DEADZONE:
                                stick_bits[port] |= 1 << RETRO_DEVICE_ID_JOYPAD_LEFT
                            elif val > DEADZONE:
                                stick_bits[port] |= 1 << RETRO_DEVICE_ID_JOYPAD_RIGHT
                        elif axis == sdl2.SDL_CONTROLLER_AXIS_LEFTY:
                            stick_bits[port] &= ~ud_mask
                            if val < -DEADZONE:
                                stick_bits[port] |= 1 << RETRO_DEVICE_ID_JOYPAD_UP
                            elif val > DEADZONE:
                                stick_bits[port] |= 1 << RETRO_DEVICE_ID_JOYPAD_DOWN

                elif event.type == sdl2.SDL_MOUSEMOTION:
                    if core is not None and core.game_loaded and not overlay.paused:
                        core.add_mouse_motion(0, event.motion.xrel, event.motion.yrel)
                        mx, my = ctypes.c_int(0), ctypes.c_int(0)
                        btn_mask = sdl2.SDL_GetMouseState(ctypes.byref(mx), ctypes.byref(my))
                        update_core_pointer(
                            mx.value, my.value, bool(btn_mask & sdl2.SDL_BUTTON_LMASK)
                        )

                elif event.type in (sdl2.SDL_MOUSEBUTTONDOWN, sdl2.SDL_MOUSEBUTTONUP):
                    pressed = event.type == sdl2.SDL_MOUSEBUTTONDOWN
                    if (
                        pressed
                        and event.button.button == sdl2.SDL_BUTTON_LEFT
                        and event.button.clicks == 2
                        and not want_rel_mouse
                    ):
                        toggle_fullscreen()
                        continue
                    if core is not None:
                        btn = event.button.button
                        if btn == sdl2.SDL_BUTTON_LEFT:
                            core.set_mouse_button(0, RETRO_DEVICE_ID_MOUSE_LEFT, pressed)
                            mx, my = ctypes.c_int(0), ctypes.c_int(0)
                            sdl2.SDL_GetMouseState(ctypes.byref(mx), ctypes.byref(my))
                            update_core_pointer(mx.value, my.value, pressed)
                        elif btn == sdl2.SDL_BUTTON_RIGHT:
                            core.set_mouse_button(0, RETRO_DEVICE_ID_MOUSE_RIGHT, pressed)
                        elif btn == sdl2.SDL_BUTTON_MIDDLE:
                            core.set_mouse_button(0, RETRO_DEVICE_ID_MOUSE_MIDDLE, pressed)

            p1_retro_bits = kb_bits | pad_bits[0] | stick_bits[0]
            p2_retro_bits = pad_bits[1] | stick_bits[1]
            is_idle = core is None or not core.game_loaded
            vxor_sess = getattr(overlay, "vxor_session", None)
            is_vxor_playing = not is_idle and bool(vxor_sess and vxor_sess.playing_live and not vxor_sess.scrubbing and not vxor_sess.recording)
            dbg_stepping = not is_idle and getattr(overlay, "dbg_step_frames_pending", 0) > 0
            is_paused = (overlay.paused and not is_vxor_playing and not dbg_stepping) or is_idle
            is_vxor_scrubbing = not is_paused and bool(vxor_sess and vxor_sess.scrubbing)
            is_rewinding = kb_rewind and not is_paused and not is_vxor_scrubbing and not is_vxor_playing

            if not is_paused:
                if core.hw_render_enabled:
                    sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
                if is_vxor_playing:
                    vxor_sess.step_playback(core)
                elif is_vxor_scrubbing:
                    pass
                elif is_rewinding:
                    if rewind_buffer and frame % 2 == 0:
                        if core.deserialize_state(rewind_buffer.pop()):
                            core.step_frame()
                else:
                    overlay.script_engine.update_bits(p1_retro_bits, p2_retro_bits)
                    eff_p2_bits = (p1_retro_bits & ~(1 << RETRO_DEVICE_ID_JOYPAD_START)) if overlay.script_engine.solo_route_p1_to_p2 else p2_retro_bits
                    if not getattr(core, "is_native_vyper", False):
                        apply_retro_bits(core, p1_retro_bits, port=0)
                        apply_retro_bits(core, eff_p2_bits, port=1)

                    overlay.script_engine.step_frame()
                    core.step_frame()
                    _sc_cpath = getattr(core, "core_path", None) or core_path
                    if current_rom is not None and not getattr(core, "is_native_vyper", False):
                        if not bool(getattr(overlay, "scout_hud_enabled", False)):
                            idle_frames = 0
                            scout_engine._dbg = "disabled"
                            if scout_engine.active:
                                scout_engine.stop(close_pano=True)
                        else:
                            any_input = bool((p1_retro_bits & 0xFFFF) or (eff_p2_bits & 0xFFFF))
                            scout_engine._dbg = f"cp={bool(_sc_cpath)} hw={core.hw_render_enabled} bits={p1_retro_bits:#x} idle={idle_frames} pn={scout_engine.player_node}"
                            if any_input:
                                idle_frames = 0
                                title_scout_tried = True
                                if scout_engine.active:
                                    scout_engine.stop(close_pano=False)
                            else:
                                idle_frames += 1
                                boot_frames += 1
                            scout_engine.update_live_player(core)
                            scout_engine.update_live_panorama(core, Path(_sc_cpath) if _sc_cpath else None, current_rom, True)
                            g_path = state_path_for(current_rom, 0).with_name(f"{current_rom.stem}.scout.json")
                            idle_limit = int(max(3.0, getattr(overlay, "scout_idle_sec", 15.0)) * 60)
                            if not scout_engine.active:
                                if scout_engine.player_node is None and not title_scout_tried and boot_frames >= 480:
                                    title_scout_tried = True
                                    sdir = state_path_for(current_rom, 0).parent
                                    cands = sorted(sdir.glob(f"{current_rom.stem}*.state"), key=lambda x: x.stat().st_mtime, reverse=True) if sdir.exists() else []
                                    if cands:
                                        scout_engine.start(Path(_sc_cpath), current_rom, cands[0].read_bytes(), core.core_options, mode_label="ATTRACT SCOUT", graph_path=g_path)
                                elif idle_frames >= idle_limit:
                                    snap_sc = core.serialize_state(compress_level=0)
                                    if snap_sc:
                                        scout_engine.start(Path(_sc_cpath), current_rom, snap_sc, core.core_options, mode_label="IDLE SCOUT", graph_path=g_path)
                            if scout_engine.active:
                                scout_engine.step()
                    if getattr(core, "_update_display_pending", False):
                        core._update_display_pending = False
                        cb = getattr(core, "_update_display_cb", None)
                        if cb is not None and core.game_loaded:
                            cb()
                    if getattr(core, "_option_vis_dirty", False):
                        core._option_vis_dirty = False
                        overlay.dynamic_option_visible.update(core.option_visible)
                    if getattr(overlay, "dbg_step_frames_pending", 0) > 0:
                        overlay.dbg_step_frames_pending -= 1
                        if overlay.dbg_step_frames_pending <= 0:
                            overlay.paused = True
                    if ghost_recorder.recording:
                        rec_p1 = int(core._pads[0].buttons) if getattr(core, "is_native_vyper", False) else p1_retro_bits
                        rec_p2 = int(core._pads[1].buttons) if getattr(core, "is_native_vyper", False) else eff_p2_bits
                        ghost_recorder.record_frame(
                            rec_p1, rec_p2,
                            frame_buf=core.frame_buffer,
                            width=core.frame_width,
                            height=core.frame_height,
                            pitch=core.frame_pitch,
                            pixel_format=core.pixel_format,
                            hud_top_pct=overlay.ghost_tune.hud_top_pct,
                        )
                    if ghost_player.active:
                        if ghost_player.step() and core.frame_buffer and ghost_player.core and ghost_player.core.frame_buffer:
                            overlay.ghost_status_txt = f"GHOST {ghost_player.cursor}/{len(ghost_player.recording.frames)}"
                            core.frame_buffer = composite_ghost_frame(
                                core.frame_buffer,
                                ghost_player.core.frame_buffer,
                                core.frame_width,
                                core.frame_height,
                                core.frame_pitch,
                                core.pixel_format,
                                opacity=overlay.ghost_opacity,
                                tune=overlay.ghost_tune,
                                sprite_lock=ghost_player.recording.sprite_lock if ghost_player.recording else False,
                                ghost_bg_buf=ghost_player.bg_core.frame_buffer if (ghost_player.bg_core and ghost_player.bg_core.frame_buffer) else None,
                                hw_cam_delta=(
                                    (lambda mod: (lambda g_xy, l_xy: (g_xy[0] - l_xy[0], g_xy[1] - l_xy[1]) if (g_xy and l_xy) else None)(
                                        mod._GHOST_GB_SCROLL.update(ghost_player.core),
                                        mod._LIVE_GB_SCROLL.update(core),
                                    ))(__import__("vyperdrive.ghost", fromlist=["_GHOST_GB_SCROLL"]))
                                    if "pyboy" in core.core_name.lower()
                                    else None
                                ),
                                ghost_cam_xy=(
                                    ghost_player.recording.cam_offsets[ghost_player.cursor - 1]
                                    if (ghost_player.recording and getattr(ghost_player.recording, "cam_offsets", None) and 0 < ghost_player.cursor <= len(ghost_player.recording.cam_offsets))
                                    else None
                                ),
                            )
                        else:
                            overlay.ghost_status_txt = ""

                    # Stream framebuffer + PCM audio to connected Guest Client
                    # if net_host.client_addr is not None and core.frame_buffer:
                    # pcm_bytes = bytes(core.audio_buffer) if core.audio_buffer else b""
                    # net_host.push_raw_frame(
                    # core.frame_buffer,
                    # core.frame_width,
                    # core.frame_height,
                    # core.frame_pitch,
                    # core.pixel_format == RETRO_PIXEL_FORMAT_XRGB8888,
                    # pcm_bytes,
                    # )

                    # if net_host.client_addr is None and frame % 30 == 0:
                    # snap = core.serialize_state(compress_level=1)
                    # if snap:
                    # rewind_buffer.append(snap)

                    # uncommenting the above broke REWIND

                    # don't save 3d hw core snapshots which tanks the fps (unplayable on azahar)
                    is_heavy_3d = any(
                        k in core.core_name.lower()
                        for k in (
                            "pcee",
                            "pcsx2",
                            "lrps2",
                            "parallel",
                            "mupen",
                            "flycast",
                            "dolphin",
                            "azahar",
                            "citra",
                        )
                    )
                    if (
                        not core.hw_render_enabled
                        and not is_heavy_3d
                        and frame % 4 == 0
                        and hasattr(core.lib, "retro_serialize_size") and 0 < core.lib.retro_serialize_size() <= 1_048_576
                    ):
                        snap = core.serialize_state(compress_level=1)
                        if snap:
                            rewind_buffer.append(snap)
                    if getattr(overlay, "vxor_session", None) and overlay.vxor_session.recording:
                        overlay.vxor_session.capture_frame(core, p1_retro_bits, eff_p2_bits)
                    elif getattr(overlay, "vxor_session", None) and overlay.vxor_session.playing_live:
                        overlay.vxor_session.tick_live()
                    # ===========================================================================

                if core.hw_render_enabled:
                    if core.vk_context is None and (
                        core.frame_width > gl_fbo.width or core.frame_height > gl_fbo.height
                    ):
                        core.hw_fbo_id = gl_fbo.allocate(
                            core.frame_width,
                            core.frame_height,
                            depth=core.hw_depth,
                            stencil=core.hw_stencil,
                        )
                        core.trigger_hw_context_reset()
                    sdl2.SDL_GL_MakeCurrent(window, gl_ctx)

            if overlay.video.scanline_alpha != cur_scanline_alpha:
                cur_scanline_alpha = overlay.video.scanline_alpha
                sdl2.SDL_DestroyTexture(scanline_tex)
                scanline_tex = build_scanline_texture(renderer, tex_h, opacity=cur_scanline_alpha)

            _need_wram_state = (
                bool(gl_fbo._lr_passes)
                or bool(getattr(overlay, "show_voxel3d", False))
                or bool(getattr(overlay, "scout_hud_enabled", False))
                or getattr(overlay.script_engine, "on_frame_cb", None) is not None
                or (bool(controllers) and bool(getattr(overlay, "wram_rumble", False)))
            )
            if (
                current_rom is not None
                and _need_wram_state
                and not getattr(core, "is_native_vyper", False)
                and not getattr(core, "hw_render_enabled", False)
            ):
                if getattr(gl_fbo, "_vd_rumble_rom", None) != str(current_rom):
                    gl_fbo._vd_rumble_rom = str(current_rom)
                    gl_fbo._vd_prev_hp = None
                    gl_fbo._vd_max_hp = 1.0
                _su = getattr(gl_fbo, "_state_uniforms", None)
                if _su is None:
                    _su = {}
                    gl_fbo._state_uniforms = _su
                _now_su = time.monotonic()
                _t0_su = getattr(gl_fbo, "_vd_t0", None)
                if _t0_su is None:
                    _t0_su = _now_su
                    gl_fbo._vd_t0 = _t0_su
                _su["u_vd_time"] = float(_now_su - _t0_su)
                _su["u_vd_player_u"] = -1.0
                _su["u_vd_player_v"] = -1.0
                _pdata = None
                if True:
                    try:
                        _sres = getattr(gl_fbo, "_vd_wram_res", None)
                        if _sres is None:
                            from vyperdrive.wram_profile import WramProfileResolver
                            _sres = WramProfileResolver()
                            gl_fbo._vd_wram_res = _sres
                        _sprof = _sres.resolve(Path(current_rom))
                        if _sprof is not None and hasattr(core, "get_memory_view"):
                            _dom_map = {
                                "SYSTEM_RAM": RETRO_MEMORY_SYSTEM_RAM,
                                "SAVE_RAM": RETRO_MEMORY_SAVE_RAM,
                                "VIDEO_RAM": RETRO_MEMORY_VIDEO_RAM,
                                "RTC": RETRO_MEMORY_RTC,
                            }
                            _dom_str = str(getattr(_sprof, "domain", "SYSTEM_RAM")).upper()
                            _mem_id = _dom_map.get(_dom_str, RETRO_MEMORY_SYSTEM_RAM)
                            _sview = core.get_memory_view(_mem_id)
                            if _sview is None and _mem_id == RETRO_MEMORY_SYSTEM_RAM and hasattr(overlay, "scout_engine"):
                                _tick = getattr(gl_fbo, "_vd_wram_tick", 0) + 1
                                gl_fbo._vd_wram_tick = _tick
                                if (_tick % 2) == 1:
                                    _raw_wram = overlay.scout_engine._extract_wram(core)
                                    if _raw_wram:
                                        gl_fbo._vd_cached_wram = memoryview(_raw_wram)
                                _sview = getattr(gl_fbo, "_vd_cached_wram", None)
                            if _sview is not None:
                                if getattr(_sview, "format", "B") != "B":
                                    _sview = _sview.cast("B")
                                _pdata = _sprof.read(_sview)

                        _su["u_vd_active"] = 1.0 if (_pdata is not None and _pdata.get("active", True)) else 0.0
                        if _pdata is not None:
                            for _pk, _pv in _pdata.items():
                                if isinstance(_pv, (int, float)):
                                    _su[f"u_vd_{_pk}"] = float(_pv)
                            _hp_val = _pdata.get("hp", _pdata.get("health", _pdata.get("life")))
                            if isinstance(_hp_val, (int, float)):
                                _prev_hp = getattr(gl_fbo, "_vd_prev_hp", None)
                                if _prev_hp is not None and _hp_val < _prev_hp:
                                    gl_fbo._vd_hit_t = _now_su
                                    _su["u_vd_hit_pulse"] = 1.0
                                    _p1_ctrl = controllers.get(0)
                                    if _p1_ctrl is not None and getattr(overlay, "wram_rumble", False) and hasattr(sdl2, "SDL_GameControllerRumble"):
                                        try:
                                            sdl2.SDL_GameControllerRumble(_p1_ctrl, 0xD000, 0xFFFF, 240)
                                        except Exception:
                                            pass
                                gl_fbo._vd_prev_hp = _hp_val
                                _max_hp = float(_pdata.get("max_hp", getattr(gl_fbo, "_vd_max_hp", max(1.0, float(_hp_val)))))
                                gl_fbo._vd_max_hp = max(_max_hp, float(_hp_val))
                                _su["u_vd_low_hp"] = 1.0 if (0 < _hp_val <= 0.25 * gl_fbo._vd_max_hp) else 0.0
                            _px, _py = float(_pdata.get("x", 0.0)), float(_pdata.get("y", 0.0))
                            _lxy = getattr(gl_fbo, "_vd_prev_xy", None)
                            _spd = float(((_px - _lxy[0]) ** 2 + (_py - _lxy[1]) ** 2) ** 0.5) if _lxy is not None else 0.0
                            gl_fbo._vd_prev_xy = (_px, _py)
                            _su["u_vd_speed"] = min(1.0, _spd / 8.0)
                            _fw = max(1.0, float(getattr(core, "frame_width", 256) or 256))
                            _fh = max(1.0, float(getattr(core, "frame_height", 224) or 224))
                            if "x" in _pdata and "y" in _pdata:
                                _cx = float(_pdata.get("cam_x", 0.0))
                                _cy = float(_pdata.get("cam_y", 0.0))
                                _su["u_vd_player_u"] = max(0.0, min(1.0, (_px - _cx) / _fw))
                                _su["u_vd_player_v"] = max(0.0, min(1.0, (_py - _cy) / _fh))
                            else:
                                _su["u_vd_player_u"] = -1.0
                                _su["u_vd_player_v"] = -1.0
                    except Exception:
                        pass
                _su["u_vd_paused"] = 1.0 if (overlay.paused or (_pdata is not None and bool(_pdata.get("pause_flag", 0)))) else 0.0
                _abuf = getattr(core, "audio_buffer", None)
                if _abuf:
                    try:
                        _arr = np.frombuffer(bytes(_abuf[-1024:]), dtype=np.int16)
                        _rms = float(np.sqrt(np.mean(_arr.astype(np.float32) ** 2)) / 32768.0) if _arr.size else 0.0
                        _su["u_vd_audio"] = float(min(1.0, _rms * 3.5))
                    except Exception:
                        _su["u_vd_audio"] = 0.0
                else:
                    _su["u_vd_audio"] = 0.0
                _hit_t = float(getattr(gl_fbo, "_vd_hit_t", 0.0))
                _su["u_vd_hit_pulse"] = max(0.0, 1.0 - (_now_su - _hit_t) / 0.35) if _hit_t > 0.0 else 0.0

            _v3d_on = bool(getattr(overlay, "show_voxel3d", False))
            gl_fbo._voxel3d_active = _v3d_on
            if _v3d_on and getattr(gl_fbo, "_voxel3d_renderer", None) is None:
                gl_fbo._voxel3d_renderer = getattr(overlay, "_voxel3d_renderer", None)
            has_gl_post = (
                bool(gl_fbo._lr_passes)
                or abs(overlay.video.gamma - 1.0) >= 1e-3
                or abs(overlay.video.brightness) >= 1e-3
                or _v3d_on
            )
            use_idle_gl = is_idle and has_gl_post
            use_sw_gl = (
                not is_idle
                and not core.hw_frame_rendered
                and bool(core.frame_buffer)
                and has_gl_post
            )

            if is_idle:
                fire_enabled = overlay.theme.doom_fire
                fire_small = doom_fire.step() if fire_enabled else None
                cycle = frame % (165 + 125)
                if cycle < 165:
                    active_logo_rgb = render_boot_logo_frame(
                        logo_base, logo_mask, logo_diag_grid, frame
                    )
                else:
                    active_logo_rgb = logo_base

                if use_idle_gl:
                    # Composite logo + fire into RGB24 buffer for OpenGL shader pass
                    splash_composite_rgb[:] = active_logo_rgb
                    if fire_small is not None:
                        fire_up = cv2.resize(fire_small, (tex_w, tex_h), interpolation=cv2.INTER_NEAREST)
                        cv2.copyTo(fire_up, logo_fire_mask_u8, splash_composite_rgb)
                    else:
                        splash_composite_rgb[logo_fire_mask] = (6, 6, 10)
                else:
                    if fire_small is not None:
                        sdl2.SDL_UpdateTexture(
                            fire_tex, None, fire_small.ctypes.data_as(ctypes.c_void_p), doom_fire.fw * 3
                        )
                    if cycle < 165:
                        fg_rgba_work[:, :, :3] = active_logo_rgb
                        sdl2.SDL_UpdateTexture(
                            texture, None, fg_rgba_work.ctypes.data_as(ctypes.c_void_p), tex_w * 4
                        )
                    elif cycle == 165:
                        sdl2.SDL_UpdateTexture(
                            texture, None, fg_rgba_base.ctypes.data_as(ctypes.c_void_p), tex_w * 4
                        )
            elif not core.hw_frame_rendered and not use_sw_gl:
                cur_fmt = get_sdl_pixel_format(core.pixel_format)
                need_recreate = (
                    (core.frame_width != tex_w)
                    or (core.frame_height != tex_h)
                    or (cur_fmt != tex_fmt)
                    or (overlay.video.linear_filter != cur_linear)
                )
                if need_recreate:
                    tex_w = core.frame_width
                    tex_h = core.frame_height
                    tex_fmt = cur_fmt
                    cur_linear = overlay.video.linear_filter
                    sdl2.SDL_DestroyTexture(texture)
                    sdl2.SDL_DestroyTexture(scanline_tex)
                    texture = create_stream_texture(
                        renderer, tex_fmt, tex_w, tex_h, linear=cur_linear
                    )
                    scanline_tex = build_scanline_texture(
                        renderer, tex_h, opacity=cur_scanline_alpha
                    )
                    # logical_h = tex_h // 2 if tex_h > 240 else tex_h
                    # sdl2.SDL_RenderSetLogicalSize(renderer, tex_w, logical_h)
                    aspect = getattr(core, "aspect_ratio", 0.0)
                    apply_logical_aspect(aspect, tex_h)

                if core.frame_buffer:
                    sdl2.SDL_UpdateTexture(texture, None, core.frame_buffer, core.frame_pitch)

            sdl_dst = None
            if not is_idle and core.hw_frame_rendered:
                sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
                win_w, win_h = ctypes.c_int(0), ctypes.c_int(0)
                sdl2.SDL_GetWindowSize(window, ctypes.byref(win_w), ctypes.byref(win_h))
                hw_aspect = getattr(core, "aspect_ratio", 0.0)
                if hw_aspect == 0.0:
                    hw_aspect = core.frame_width / max(1.0, float(core.frame_height))
                (sdx, sdy, sdw, sdh), hw_gl_rect = _calc_dock_rects(win_w.value, win_h.value, hw_aspect)
                sdl_dst = sdl2.SDL_Rect(sdx, sdy, sdw, sdh)
                eff_bottom_left = False if core.vk_context is not None else core.hw_bottom_left_origin
                if core.vk_context is not None:
                    ext_tex = core.vk_context.submit_and_blit_to_gl_tex(
                        core.frame_width, core.frame_height
                    )
                    if ext_tex:
                        self_last_vk_tex = ext_tex
                    else:
                        ext_tex = locals().get("self_last_vk_tex", 0)
                    gl_fbo.blit_external_texture(
                        ext_tex,
                        core.frame_width,
                        core.frame_height,
                        win_w.value,
                        win_h.value,
                        bottom_left=eff_bottom_left,
                        linear=overlay.video.linear_filter,
                        gamma=overlay.video.gamma,
                        brightness=overlay.video.brightness,
                        dst_rect=hw_gl_rect,
                    )
                else:
                    gl_fbo.blit_to_window(
                        win_w.value,
                        win_h.value,
                        core.frame_width,
                        core.frame_height,
                        bottom_left=eff_bottom_left,
                        linear=overlay.video.linear_filter,
                        gamma=overlay.video.gamma,
                        brightness=overlay.video.brightness,
                        dst_rect=hw_gl_rect,
                    )
                if pending_hw_thumb is not None:
                    try:
                        from sdl2 import sdlimage
                        glReadPixels = gl_fbo._proc(b"glReadPixels", None, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p)
                        gl_fbo.glPixelStorei(0x0D05, 1)
                        raw = None
                        bw, bh = int(core.frame_width), int(core.frame_height)
                        vk_tex_id = locals().get("ext_tex", 0) or locals().get("self_last_vk_tex", 0)
                        if core.vk_context is not None and vk_tex_id and bw > 0 and bh > 0:
                            fid = ctypes.c_uint(0)
                            gl_fbo.glGenFramebuffers(1, ctypes.byref(fid))
                            tmp_fbo = int(fid.value)
                            gl_fbo.glBindFramebuffer(gl_fbo.GL_READ_FRAMEBUFFER, tmp_fbo)
                            gl_fbo.glFramebufferTexture2D(gl_fbo.GL_READ_FRAMEBUFFER, gl_fbo.GL_COLOR_ATTACHMENT0, gl_fbo.GL_TEXTURE_2D, int(vk_tex_id), 0)
                            raw = np.empty((bh, bw, 4), dtype=np.uint8)
                            glReadPixels(0, 0, bw, bh, gl_fbo.GL_RGBA, gl_fbo.GL_UNSIGNED_BYTE, raw.ctypes.data_as(ctypes.c_void_p))
                            gl_fbo.glBindFramebuffer(gl_fbo.GL_READ_FRAMEBUFFER, 0)
                            fid = ctypes.c_uint(tmp_fbo)
                            gl_fbo.glDeleteFramebuffers(1, ctypes.byref(fid))
                            raw = np.ascontiguousarray(raw[::-1])
                        elif core.vk_context is None and gl_fbo.fbo and bw > 0 and bh > 0:
                            gl_fbo.glBindFramebuffer(gl_fbo.GL_READ_FRAMEBUFFER, gl_fbo.fbo)
                            cand = np.empty((bh, bw, 4), dtype=np.uint8)
                            glReadPixels(0, 0, bw, bh, gl_fbo.GL_RGBA, gl_fbo.GL_UNSIGNED_BYTE, cand.ctypes.data_as(ctypes.c_void_p))
                            gl_fbo.glBindFramebuffer(gl_fbo.GL_READ_FRAMEBUFFER, 0)
                            if cand[:, :, :3].any():
                                raw = np.ascontiguousarray(cand[::-1]) if core.hw_bottom_left_origin else cand
                        if raw is None or not raw[:, :, :3].any():
                            bw, bh = int(win_w.value), int(win_h.value)
                            if bw > 0 and bh > 0:
                                gl_fbo.glBindFramebuffer(gl_fbo.GL_READ_FRAMEBUFFER, 0)
                                raw = np.empty((bh, bw, 4), dtype=np.uint8)
                                glReadPixels(0, 0, bw, bh, gl_fbo.GL_RGBA, gl_fbo.GL_UNSIGNED_BYTE, raw.ctypes.data_as(ctypes.c_void_p))
                                raw = np.ascontiguousarray(raw[::-1])
                        if raw is not None and bw > 0 and bh > 0:
                            raw[:, :, 3] = 255
                            surf = sdl2.SDL_CreateRGBSurfaceWithFormatFrom(raw.ctypes.data_as(ctypes.c_void_p), bw, bh, 32, bw * 4, sdl2.SDL_PIXELFORMAT_ABGR8888)
                            if surf:
                                try:
                                    sdlimage.IMG_SavePNG(surf, str(pending_hw_thumb).encode("utf-8"))
                                finally:
                                    sdl2.SDL_FreeSurface(surf)
                            overlay.ui.clear_image_cache()
                    except Exception as exc:
                        print(f"[STATE] HW thumbnail skipped: {exc}")
                    finally:
                        pending_hw_thumb = None
                sdl2.SDL_GL_MakeCurrent(window, gl_ctx)
                sdl2.SDL_RenderFlush(renderer)

            elif use_sw_gl:
                sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
                win_w, win_h = ctypes.c_int(0), ctypes.c_int(0)
                sdl2.SDL_GetWindowSize(window, ctypes.byref(win_w), ctypes.byref(win_h))
                aspect = getattr(core, "aspect_ratio", 0.0)
                if aspect == 0.0:
                    aspect = core.frame_width / max(1.0, float(core.frame_height))
                (sdx, sdy, sdw, sdh), (dst_x, dst_y, dst_w, dst_h) = _calc_dock_rects(win_w.value, win_h.value, aspect)
                sdl_dst = sdl2.SDL_Rect(sdx, sdy, sdw, sdh)

                sw_tex = gl_fbo.upload_sw_frame(
                    core.frame_buffer,
                    core.frame_width,
                    core.frame_height,
                    core.frame_pitch,
                    core.pixel_format,
                )
                gl_fbo.blit_external_texture(
                    sw_tex,
                    core.frame_width,
                    core.frame_height,
                    win_w.value,
                    win_h.value,
                    bottom_left=False,
                    linear=overlay.video.linear_filter,
                    gamma=overlay.video.gamma,
                    brightness=overlay.video.brightness,
                    dst_rect=(dst_x, dst_y, dst_w, dst_h),
                )
                sdl2.SDL_GL_MakeCurrent(window, gl_ctx)
                sdl2.SDL_RenderFlush(renderer)

            elif use_idle_gl:
                sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
                win_w, win_h = ctypes.c_int(0), ctypes.c_int(0)
                sdl2.SDL_GetWindowSize(window, ctypes.byref(win_w), ctypes.byref(win_h))
                sw_tex = gl_fbo.upload_rgb24_frame(
                    splash_composite_rgb.ctypes.data_as(ctypes.c_void_p), tex_w, tex_h
                )
                (sdx, sdy, sdw, sdh), idle_gl_rect = _calc_dock_rects(win_w.value, win_h.value, 0.0)
                sdl_dst = sdl2.SDL_Rect(sdx, sdy, sdw, sdh)
                gl_fbo.blit_external_texture(
                    sw_tex,
                    tex_w,
                    tex_h,
                    win_w.value,
                    win_h.value,
                    bottom_left=False,
                    linear=overlay.video.linear_filter,
                    gamma=overlay.video.gamma,
                    brightness=overlay.video.brightness,
                    dst_rect=idle_gl_rect,
                )
                sdl2.SDL_GL_MakeCurrent(window, gl_ctx)
                sdl2.SDL_RenderFlush(renderer)

            else:
                sdl2.SDL_RenderClear(renderer)
                win_w, win_h = ctypes.c_int(0), ctypes.c_int(0)
                sdl2.SDL_GetWindowSize(window, ctypes.byref(win_w), ctypes.byref(win_h))
                sdl_aspect = 0.0
                if not is_idle:
                    sdl_aspect = getattr(core, "aspect_ratio", 0.0)
                    if sdl_aspect == 0.0:
                        sdl_aspect = core.frame_width / max(1.0, float(core.frame_height))
                (sdx, sdy, sdw, sdh), _ = _calc_dock_rects(win_w.value, win_h.value, sdl_aspect)
                sdl_dst = sdl2.SDL_Rect(sdx, sdy, sdw, sdh)
                if is_idle and overlay.theme.doom_fire:
                    sdl2.SDL_RenderCopy(renderer, fire_tex, None, sdl_dst)
                sdl2.SDL_RenderCopy(renderer, texture, None, sdl_dst)

            if overlay.video.scanlines:
                sdl2.SDL_RenderCopy(renderer, scanline_tex, None, sdl_dst)

            rom_label = current_rom.name if current_rom is not None else ("System BIOS" if (core is not None and core.game_loaded) else "No ROM Loaded")
            if core is not None and (overlay.show_cpu_vdp or overlay.show_mem_viewer or getattr(overlay, "show_gb_ppu_viewer", False) or getattr(overlay, "show_debugger_lite", False) or overlay.script_engine.on_frame_cb is not None):
                sync_overlay_hw()
                if getattr(overlay, "show_debugger_lite", False) and not overlay.paused:
                    overlay.check_debugger_breaks()
            if core is not None:
                _cur_gdir = _ghost_dir_for(core)
                if getattr(overlay, "ghost_recordings_dir", None) != _cur_gdir:
                    overlay.ghost_recordings_dir = _cur_gdir
                    overlay._ghost_files_cache = None
                ghost_wheel.ghost_dir = _cur_gdir
                ghost_wheel.rom_stem = current_rom.stem if current_rom is not None else ""
                ghost_wheel.loaded_name = getattr(overlay, "ghost_loaded_name", "")
            if _prev_frame_ts is not None:
                overlay.record_frametime((frame_start - _prev_frame_ts) * 1000.0)
            _prev_frame_ts = frame_start
            overlay.render(rom_label, last_fps, rewinding=is_rewinding)
            sdl2.SDL_RenderPresent(renderer)

            is_native_core = core is not None and type(core).__name__ == "VyperNativeCore"
            is_ps2 = core is not None and not is_native_core and any(
                k in core.core_name.lower() for k in ("pcee", "pcsx2", "lrps2")
            )
            is_xbox = core is not None and not is_native_core and "xemu" in f"{core.core_name} {core_path or ''}".lower()

            if audio_dev > 0:
                vxor_s = getattr(overlay, "vxor_session", None)
                if getattr(vxor_s, "just_took_over", False):
                    sdl2.SDL_ClearQueuedAudio(audio_dev)
                    vxor_s.just_took_over = False
                if is_paused or is_rewinding or is_vxor_scrubbing or fast_forward:
                    sdl2.SDL_ClearQueuedAudio(audio_dev)

                    if core is not None:
                        core.report_audio_buffer_status(False, 0, False)

                elif core is not None:
                    if core.audio_buffer:
                        audio_bytes = bytes(core.audio_buffer)
                        sdl2.SDL_QueueAudio(audio_dev, audio_bytes, len(audio_bytes))

                    queued = sdl2.SDL_GetQueuedAudioSize(audio_dev)
                    occupancy = int((queued * 100) / max(1, max_queued_bytes))
                    underrun = queued < (max_queued_bytes // 5)
                    core.report_audio_buffer_status(True, occupancy, underrun)

                    # Keep audio buffer near ~55% so PCEE2 doesn't throttle/hold frames
                    if is_ps2:
                        target_bytes = int(max_queued_bytes * 0.55)
                        wait_start = time.perf_counter()
                        while (
                            sdl2.SDL_GetQueuedAudioSize(audio_dev) > target_bytes
                            and (time.perf_counter() - wait_start) < 0.016
                        ):
                            time.sleep(0.0005)
                    elif is_xbox:
                        xbox_max_bytes = int(max_queued_bytes * 0.30)
                        while sdl2.SDL_GetQueuedAudioSize(audio_dev) > xbox_max_bytes:
                            time.sleep(0.0005)
                    else:
                        while sdl2.SDL_GetQueuedAudioSize(audio_dev) > max_queued_bytes:
                            time.sleep(0.001)

            native_self_paced = (
                is_native_core
                and core.game_loaded
                and not (is_paused or is_rewinding or is_vxor_scrubbing)
            )
            if not fast_forward and not native_self_paced:
                target_fps = 60.0 if (is_paused or is_rewinding or is_vxor_scrubbing) else max(30.0, fps)
                target_dt = 1.0 / target_fps
                elapsed = time.perf_counter() - frame_start
                if elapsed < target_dt - 0.001:
                    time.sleep(target_dt - elapsed - 0.0005)

            frame += 1
            now = time.perf_counter()
            if id(core) != _last_core_id:
                _last_core_id = id(core)
                _last_core_vframes = getattr(core, "video_frame_count", 0) if core is not None else 0
                window_start = now
            dt_win = now - window_start
            if dt_win >= 0.5:
                if core is not None and core.game_loaded and not is_paused:
                    cur_vf = getattr(core, "video_frame_count", None)
                    if cur_vf is not None:
                        last_fps = max(0.0, (cur_vf - _last_core_vframes) / max(1e-6, dt_win))
                        _last_core_vframes = cur_vf
                    else:
                        last_fps = frame / max(1e-6, dt_win)
                        frame = 0
                else:
                    last_fps = frame / max(1e-6, dt_win)
                    _last_core_vframes = getattr(core, "video_frame_count", 0) if core is not None else 0
                window_start = now
                frame = 0
            if current_rom is not None and core is not None and core.game_loaded and frame == 0 and int(now) % 5 == 0:
                core.save_sram(sram_path_for(current_rom))

    finally:
        # net_host.stop()
        if current_rom is not None and core is not None and core.game_loaded:
            core.save_sram(sram_path_for(current_rom))

        is_xemu = core is not None and "xemu" in f"{core.core_name} {core_path or ''}".lower()
        vk_ctx_to_destroy = core.vk_context if core is not None else None
        if core is not None and core.hw_render_enabled and core_gl_ctx:
            sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
            core.trigger_hw_context_destroy()
            sdl2.SDL_GL_MakeCurrent(window, gl_ctx)

        overlay.shutdown()
        for ctrl in controllers.values():
            sdl2.SDL_GameControllerClose(ctrl)
        if audio_dev > 0:
            sdl2.SDL_CloseAudioDevice(audio_dev)
        sdl2.SDL_DestroyTexture(fire_tex)
        sdl2.SDL_DestroyTexture(texture)
        sdl2.SDL_DestroyTexture(scanline_tex)
        if core_gl_ctx:
            sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
            gl_fbo.destroy()
            gl_fbo.destroy_shaders()
            sdl2.SDL_GL_MakeCurrent(window, gl_ctx)
        sdl2.SDL_DestroyRenderer(renderer)
        used_vulkan = core is not None and core.hw_context_type == RETRO_HW_CONTEXT_VULKAN
        if is_xemu:
            if core is not None and core.game_loaded:
                core.unload_rom()
            sdl2.SDL_DestroyWindow(window)
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(0)
        ghost_player.stop()
        if core is not None and core.game_loaded:
            if core_gl_ctx:
                sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
            core.unload_rom()
        if vk_ctx_to_destroy is not None:
            if core is not None:
                core.vk_context = None
            if core_gl_ctx:
                sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
            vk_ctx_to_destroy.destroy()
        if core is not None:
            if core_gl_ctx:
                sdl2.SDL_GL_MakeCurrent(window, core_gl_ctx)
            core.close()
        if core_gl_ctx:
            sdl2.SDL_GL_MakeCurrent(window, None)
            sdl2.SDL_GL_DeleteContext(core_gl_ctx)
        sdl2.SDL_DestroyWindow(window)
        if not used_vulkan:
            sdl2.SDL_Quit()


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="VyperDrive Libretro Frontend")
    parser.add_argument("rom", nargs="?", default=None, help="Path to ROM file")
    parser.add_argument("core", nargs="?", default=None, help="Path to libretro core (.so / .dll)")
    parser.add_argument("--rom", dest="rom_flag", default=None, help="Path to ROM file")
    parser.add_argument(
        "--core", dest="core_flag", default=None, help="Path to libretro core (.so / .dll)"
    )
    args = parser.parse_args()

    rom_arg = args.rom_flag or args.rom
    core_arg = args.core_flag or args.core
    run_core(rom_arg, core_arg)


if __name__ == "__main__":
    main()
    # run_core(rom_arg, core_arg)
