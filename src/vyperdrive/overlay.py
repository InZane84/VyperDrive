# SPDX-License-Identifier: MIT

from __future__ import annotations
from vyperdrive.paths import config_dir as _vd_cfg_dir, data_dir as _vd_data_dir
from .vxor_replay import VxorReplaySession

import os
import contextlib
import ctypes
import io as py_io
import json
import subprocess
import sys
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import sdl2
from imgui_bundle import imgui, imgui_color_text_edit as ed

from .artwork import ArtworkManager
from .gb_hw_regs import GB_HW_REGS, decode_gb_hw_live, gb_hw_label, get_gb_hw_reg
from .ghost import GhostTuneSettings
from .script_engine import LiveScriptEngine
from .libretro_core import (
    RETRO_DEVICE_ID_JOYPAD_A,
    RETRO_DEVICE_ID_JOYPAD_B,
    RETRO_DEVICE_ID_JOYPAD_DOWN,
    RETRO_DEVICE_ID_JOYPAD_L,
    RETRO_DEVICE_ID_JOYPAD_L2,
    RETRO_DEVICE_ID_JOYPAD_L3,
    RETRO_DEVICE_ID_JOYPAD_LEFT,
    RETRO_DEVICE_ID_JOYPAD_R,
    RETRO_DEVICE_ID_JOYPAD_R2,
    RETRO_DEVICE_ID_JOYPAD_R3,
    RETRO_DEVICE_ID_JOYPAD_RIGHT,
    RETRO_DEVICE_ID_JOYPAD_SELECT,
    RETRO_DEVICE_ID_JOYPAD_START,
    RETRO_DEVICE_ID_JOYPAD_UP,
    RETRO_DEVICE_ID_JOYPAD_X,
    RETRO_DEVICE_ID_JOYPAD_Y,
)

PAD_AXIS_L2 = -100
PAD_AXIS_R2 = -101

# ImDrawVert memory layout (20 bytes): float x, float y, float u, float v, uint32 col
_IMGUI_VERT_DTYPE = np.dtype(
    [("x", "<f4"), ("y", "<f4"), ("u", "<f4"), ("v", "<f4"), ("col", "<u4")]
)
# SDL_Vertex memory layout (20 bytes): float x, float y, uint32 color, float u, float v
_SDL_VERT_DTYPE = np.dtype([("x", "<f4"), ("y", "<f4"), ("col", "<u4"), ("u", "<f4"), ("v", "<f4")])
"""
GENESIS_BUTTONS: list[tuple[str, int]] = [
    ("Up", 0x01),
    ("Down", 0x02),
    ("Left", 0x04),
    ("Right", 0x08),
    ("A", 0x40),
    ("B", 0x10),
    ("C", 0x20),
    ("Start", 0x80),
]"""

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

DEFAULT_RETROPAD_ORDER: list[int] = [
    RETRO_DEVICE_ID_JOYPAD_UP,
    RETRO_DEVICE_ID_JOYPAD_DOWN,
    RETRO_DEVICE_ID_JOYPAD_LEFT,
    RETRO_DEVICE_ID_JOYPAD_RIGHT,
    RETRO_DEVICE_ID_JOYPAD_B,
    RETRO_DEVICE_ID_JOYPAD_A,
    RETRO_DEVICE_ID_JOYPAD_Y,
    RETRO_DEVICE_ID_JOYPAD_X,
    RETRO_DEVICE_ID_JOYPAD_L,
    RETRO_DEVICE_ID_JOYPAD_R,
    RETRO_DEVICE_ID_JOYPAD_L2,
    RETRO_DEVICE_ID_JOYPAD_R2,
    RETRO_DEVICE_ID_JOYPAD_L3,
    RETRO_DEVICE_ID_JOYPAD_R3,
    RETRO_DEVICE_ID_JOYPAD_SELECT,
    RETRO_DEVICE_ID_JOYPAD_START,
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
    PAD_AXIS_L2: "L2 Trigger",
    PAD_AXIS_R2: "R2 Trigger",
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
class VideoSettings:
    """Live video presentation settings toggled via the Video menu."""

    CONFIG_PATH = _vd_cfg_dir() / "video.json"

    scanlines: bool = False
    scanline_alpha: int = 96
    linear_filter: bool = False
    gamma: float = 1.0
    brightness: float = 0.0
    radv_gpl: bool = False

    shader_dir: Path = field(
        default_factory=lambda: (
            _vd_data_dir() / "shaders"
            if (_vd_data_dir() / "shaders").is_dir()
            else Path.home()
        )
    )
    shader_path: Path | None = None
    shader_params: dict[str, dict[str, float]] = field(default_factory=dict)

    def save(self) -> None:
        self.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "scanlines": self.scanlines,
            "scanline_alpha": self.scanline_alpha,
            "linear_filter": self.linear_filter,
            "gamma": self.gamma,
            "brightness": self.brightness,
            "radv_gpl": self.radv_gpl,
            "shader_dir": str(self.shader_dir),
            "shader_path": str(self.shader_path) if self.shader_path else None,
            "shader_params": self.shader_params,
        }
        self.CONFIG_PATH.write_text(json.dumps(payload, indent=2))

    @classmethod
    def load(cls) -> VideoSettings:
        cfg = cls()
        if not cfg.CONFIG_PATH.exists():
            return cfg
        try:
            data = json.loads(cfg.CONFIG_PATH.read_text())
            cfg.scanlines = bool(data.get("scanlines", cfg.scanlines))
            cfg.scanline_alpha = int(data.get("scanline_alpha", cfg.scanline_alpha))
            cfg.linear_filter = bool(data.get("linear_filter", cfg.linear_filter))
            cfg.gamma = float(data.get("gamma", cfg.gamma))
            cfg.brightness = float(data.get("brightness", cfg.brightness))
            cfg.radv_gpl = bool(data.get("radv_gpl", cfg.radv_gpl))
            if data.get("shader_dir"):
                p = Path(data["shader_dir"]).expanduser()
                if p.is_dir():
                    cfg.shader_dir = p
            if data.get("shader_path"):
                sp = Path(data["shader_path"]).expanduser()
                if sp.is_file():
                    cfg.shader_path = sp
            if isinstance(data.get("shader_params"), dict):
                cfg.shader_params = {
                    str(k): {str(pk): float(pv) for pk, pv in v.items()}
                    for k, v in data["shader_params"].items()
                    if isinstance(v, dict)
                }
        except Exception:
            pass
        return cfg

THEME_PRESETS: dict[str, dict[str, tuple[float, float, float, float]]] = {
    "Vyper Cyber": {
        "bg": (0.07, 0.08, 0.11, 0.96),
        "popup": (0.09, 0.10, 0.14, 0.98),
        "menubar": (0.05, 0.06, 0.09, 1.00),
        "btn": (0.14, 0.22, 0.30, 1.00),
        "btn_hover": (0.18, 0.42, 0.55, 1.00),
        "btn_active": (0.10, 0.65, 0.78, 1.00),
        "header": (0.16, 0.34, 0.46, 0.85),
        "accent": (0.20, 0.80, 0.95, 1.00),
        "border": (0.22, 0.45, 0.58, 0.60),
        "text": (0.45, 0.93, 1.00, 1.00),
        "text_disabled": (0.28, 0.56, 0.65, 1.00),
    },
    "Sega Genesis": {
        "bg": (0.06, 0.06, 0.08, 0.96),
        "popup": (0.09, 0.09, 0.12, 0.98),
        "menubar": (0.04, 0.04, 0.06, 1.00),
        "btn": (0.12, 0.24, 0.58, 1.00),
        "btn_hover": (0.18, 0.36, 0.82, 1.00),
        "btn_active": (0.78, 0.14, 0.18, 1.00),
        "header": (0.15, 0.30, 0.70, 0.85),
        "accent": (0.25, 0.52, 1.00, 1.00),
        "border": (0.30, 0.45, 0.85, 0.65),
        "text": (0.58, 0.78, 1.00, 1.00),
        "text_disabled": (0.36, 0.48, 0.70, 1.00),
    },
    "SNES Classic": {
        "bg": (0.16, 0.15, 0.19, 0.96),
        "popup": (0.20, 0.19, 0.24, 0.98),
        "menubar": (0.12, 0.11, 0.15, 1.00),
        "btn": (0.33, 0.27, 0.52, 1.00),
        "btn_hover": (0.45, 0.37, 0.70, 1.00),
        "btn_active": (0.58, 0.48, 0.85, 1.00),
        "header": (0.38, 0.31, 0.60, 0.85),
        "accent": (0.64, 0.54, 0.92, 1.00),
        "border": (0.50, 0.44, 0.68, 0.60),
        "text": (0.84, 0.76, 1.00, 1.00),
        "text_disabled": (0.54, 0.48, 0.68, 1.00),
    },
    "Dracula": {
        "bg": (0.11, 0.12, 0.16, 0.96),
        "popup": (0.15, 0.16, 0.21, 0.98),
        "menubar": (0.09, 0.10, 0.13, 1.00),
        "btn": (0.27, 0.28, 0.35, 1.00),
        "btn_hover": (0.38, 0.45, 0.64, 1.00),
        "btn_active": (0.74, 0.58, 0.98, 1.00),
        "header": (0.30, 0.33, 0.45, 0.85),
        "accent": (1.00, 0.47, 0.78, 1.00),
        "border": (0.38, 0.45, 0.64, 0.60),
        "text": (0.98, 0.64, 0.86, 1.00),
        "text_disabled": (0.56, 0.44, 0.64, 1.00),
    },
    "Nord": {
        "bg": (0.18, 0.20, 0.25, 0.96),
        "popup": (0.21, 0.24, 0.30, 0.98),
        "menubar": (0.14, 0.16, 0.20, 1.00),
        "btn": (0.26, 0.30, 0.37, 1.00),
        "btn_hover": (0.37, 0.51, 0.67, 1.00),
        "btn_active": (0.53, 0.75, 0.82, 1.00),
        "header": (0.30, 0.34, 0.42, 0.85),
        "accent": (0.53, 0.75, 0.82, 1.00),
        "border": (0.37, 0.51, 0.67, 0.55),
        "text": (0.64, 0.86, 0.92, 1.00),
        "text_disabled": (0.44, 0.56, 0.64, 1.00),
    },
    "Catppuccin Mocha": {
        "bg": (0.12, 0.12, 0.18, 0.96),
        "popup": (0.15, 0.15, 0.22, 0.98),
        "menubar": (0.09, 0.09, 0.15, 1.00),
        "btn": (0.27, 0.28, 0.35, 1.00),
        "btn_hover": (0.45, 0.48, 0.65, 1.00),
        "btn_active": (0.71, 0.75, 1.00, 1.00),
        "header": (0.35, 0.36, 0.47, 0.85),
        "accent": (0.80, 0.65, 0.97, 1.00),
        "border": (0.42, 0.44, 0.58, 0.60),
        "text": (0.84, 0.74, 0.98, 1.00),
        "text_disabled": (0.50, 0.46, 0.64, 1.00),
    },
    "Gruvbox Dark": {
        "bg": (0.16, 0.16, 0.16, 0.96),
        "popup": (0.20, 0.19, 0.18, 0.98),
        "menubar": (0.11, 0.12, 0.13, 1.00),
        "btn": (0.31, 0.29, 0.27, 1.00),
        "btn_hover": (0.49, 0.44, 0.39, 1.00),
        "btn_active": (0.84, 0.60, 0.13, 1.00),
        "header": (0.36, 0.33, 0.30, 0.85),
        "accent": (0.98, 0.74, 0.18, 1.00),
        "border": (0.49, 0.44, 0.39, 0.60),
        "text": (0.98, 0.80, 0.34, 1.00),
        "text_disabled": (0.64, 0.53, 0.28, 1.00),
    },
    "Tokyo Night": {
        "bg": (0.10, 0.11, 0.15, 0.96),
        "popup": (0.13, 0.14, 0.20, 0.98),
        "menubar": (0.08, 0.08, 0.12, 1.00),
        "btn": (0.20, 0.23, 0.35, 1.00),
        "btn_hover": (0.28, 0.34, 0.54, 1.00),
        "btn_active": (0.48, 0.64, 0.97, 1.00),
        "header": (0.24, 0.27, 0.42, 0.85),
        "accent": (0.48, 0.64, 0.97, 1.00),
        "border": (0.34, 0.37, 0.54, 0.60),
        "text": (0.58, 0.73, 1.00, 1.00),
        "text_disabled": (0.36, 0.45, 0.66, 1.00),
    },
    "PlayStation XMB": {
        "bg": (0.04, 0.08, 0.18, 0.96),
        "popup": (0.06, 0.11, 0.24, 0.98),
        "menubar": (0.03, 0.06, 0.14, 1.00),
        "btn": (0.09, 0.20, 0.44, 1.00),
        "btn_hover": (0.14, 0.34, 0.72, 1.00),
        "btn_active": (0.22, 0.52, 0.96, 1.00),
        "header": (0.11, 0.26, 0.56, 0.85),
        "accent": (0.40, 0.72, 1.00, 1.00),
        "border": (0.25, 0.48, 0.85, 0.60),
        "text": (0.54, 0.84, 1.00, 1.00),
        "text_disabled": (0.34, 0.54, 0.76, 1.00),
    },
    "Green CRT": {
        "bg": (0.02, 0.08, 0.03, 0.96),
        "popup": (0.03, 0.11, 0.04, 0.98),
        "menubar": (0.01, 0.05, 0.02, 1.00),
        "btn": (0.05, 0.24, 0.08, 1.00),
        "btn_hover": (0.08, 0.42, 0.14, 1.00),
        "btn_active": (0.14, 0.68, 0.22, 1.00),
        "header": (0.06, 0.32, 0.10, 0.85),
        "accent": (0.22, 1.00, 0.38, 1.00),
        "border": (0.12, 0.56, 0.20, 0.65),
        "text": (0.26, 1.00, 0.42, 1.00),
        "text_disabled": (0.15, 0.62, 0.25, 1.00),
    },
    "Amber CRT": {
        "bg": (0.09, 0.06, 0.02, 0.96),
        "popup": (0.12, 0.08, 0.03, 0.98),
        "menubar": (0.06, 0.04, 0.01, 1.00),
        "btn": (0.26, 0.16, 0.04, 1.00),
        "btn_hover": (0.44, 0.27, 0.06, 1.00),
        "btn_active": (0.72, 0.45, 0.08, 1.00),
        "header": (0.34, 0.21, 0.05, 0.85),
        "accent": (1.00, 0.68, 0.14, 1.00),
        "border": (0.58, 0.36, 0.08, 0.65),
        "text": (1.00, 0.76, 0.24, 1.00),
        "text_disabled": (0.64, 0.45, 0.14, 1.00),
    },
    "Red CRT": {
        "bg": (0.09, 0.02, 0.02, 0.96),
        "popup": (0.12, 0.03, 0.03, 0.98),
        "menubar": (0.06, 0.01, 0.01, 1.00),
        "btn": (0.28, 0.05, 0.06, 1.00),
        "btn_hover": (0.46, 0.08, 0.10, 1.00),
        "btn_active": (0.74, 0.14, 0.16, 1.00),
        "header": (0.36, 0.06, 0.08, 0.85),
        "accent": (1.00, 0.24, 0.26, 1.00),
        "border": (0.60, 0.12, 0.14, 0.65),
        "text": (1.00, 0.36, 0.38, 1.00),
        "text_disabled": (0.64, 0.22, 0.24, 1.00),
    },
    "ImGui Dark (Default)": {},
}

@dataclass
class ThemeSettings:
    """Persistent ImGui theme & custom button sprite settings."""

    CONFIG_PATH = _vd_cfg_dir() / "theme.json"

    preset: str = "Vyper Cyber"
    rounding: float = 4.0
    border_size: float = 1.0
    button_sprite_path: Path | None = None
    sprite_slice_px: int = 6
    pixel_art_sprites: bool = True
    doom_fire: bool = True

    def save(self) -> None:
        self.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "preset": self.preset,
            "rounding": self.rounding,
            "border_size": self.border_size,
            "button_sprite_path": str(self.button_sprite_path) if self.button_sprite_path else None,
            "sprite_slice_px": self.sprite_slice_px,
            "pixel_art_sprites": self.pixel_art_sprites,
            "doom_fire": self.doom_fire,
        }
        self.CONFIG_PATH.write_text(json.dumps(payload, indent=2))

    @classmethod
    def load(cls) -> ThemeSettings:
        cfg = cls()
        if not cfg.CONFIG_PATH.exists():
            return cfg
        try:
            data = json.loads(cfg.CONFIG_PATH.read_text())
            if data.get("preset") in THEME_PRESETS:
                cfg.preset = data["preset"]
            cfg.rounding = float(data.get("rounding", cfg.rounding))
            cfg.border_size = float(data.get("border_size", cfg.border_size))
            cfg.sprite_slice_px = int(data.get("sprite_slice_px", cfg.sprite_slice_px))
            cfg.pixel_art_sprites = bool(data.get("pixel_art_sprites", cfg.pixel_art_sprites))
            cfg.doom_fire = bool(data.get("doom_fire", cfg.doom_fire))
            if data.get("button_sprite_path"):
                sp = Path(data["button_sprite_path"]).expanduser()
                if sp.is_file():
                    cfg.button_sprite_path = sp
        except Exception:
            pass
        return cfg

@dataclass
class NetworkSettings:
    """Persistent Xbox System Link (UDP / Bridged) and system directory settings."""

    CONFIG_PATH = _vd_cfg_dir() / "network.json"

    udp_local: str = "0.0.0.0:9999"
    udp_remote: str = "127.0.0.1:1337"
    pcap_iface: str = "eth0"
    system_dir_override: str = ""

    def save(self) -> None:
        self.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "udp_local": self.udp_local,
            "udp_remote": self.udp_remote,
            "pcap_iface": self.pcap_iface,
            "system_dir_override": self.system_dir_override,
        }
        self.CONFIG_PATH.write_text(json.dumps(payload, indent=2))

    @classmethod
    def load(cls) -> NetworkSettings:
        cfg = cls()
        if not cfg.CONFIG_PATH.exists():
            return cfg
        try:
            data = json.loads(cfg.CONFIG_PATH.read_text())
            cfg.udp_local = str(data.get("udp_local", cfg.udp_local))
            cfg.udp_remote = str(data.get("udp_remote", cfg.udp_remote))
            cfg.pcap_iface = str(data.get("pcap_iface", cfg.pcap_iface))
            cfg.system_dir_override = str(data.get("system_dir_override", cfg.system_dir_override))
        except Exception:
            pass
        return cfg


@dataclass
class CoreSettings:
    """Live Genesis Plus GX libretro core options persisted to disk."""

    CONFIG_PATH = _vd_cfg_dir() / "core_options.json"

    no_sprite_limit: bool = True
    overclock: str = "100%"
    audio_filter: str = "disabled"
    ym2612: str = "mame (ym2612)"

    OVERCLOCK_CHOICES = ["100%", "125%", "150%", "175%", "200%"]
    AUDIO_FILTER_CHOICES = ["disabled", "low-pass"]
    YM2612_CHOICES = ["mame (ym2612)", "nuked (ym2612)", "nuked (ym3438)"]

    def to_libretro_dict(self) -> dict[str, str]:
        return {
            "genesis_plus_gx_no_sprite_limit": "enabled" if self.no_sprite_limit else "disabled",
            "genesis_plus_gx_overclock": self.overclock,
            "genesis_plus_gx_audio_filter": self.audio_filter,
            "genesis_plus_gx_ym2612": self.ym2612,
        }

    def save(self) -> None:
        self.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        self.CONFIG_PATH.write_text(json.dumps(self.to_libretro_dict(), indent=2))

    @classmethod
    def load(cls) -> CoreSettings:
        cfg = cls()
        if not cfg.CONFIG_PATH.exists():
            return cfg
        try:
            data = json.loads(cfg.CONFIG_PATH.read_text())
            cfg.no_sprite_limit = (
                data.get("genesis_plus_gx_no_sprite_limit", "enabled") == "enabled"
            )
            if data.get("genesis_plus_gx_overclock") in cls.OVERCLOCK_CHOICES:
                cfg.overclock = data["genesis_plus_gx_overclock"]
            if data.get("genesis_plus_gx_audio_filter") in cls.AUDIO_FILTER_CHOICES:
                cfg.audio_filter = data["genesis_plus_gx_audio_filter"]
            if data.get("genesis_plus_gx_ym2612") in cls.YM2612_CHOICES:
                cfg.ym2612 = data["genesis_plus_gx_ym2612"]
        except Exception:
            pass
        return cfg


@dataclass
class ControlBindings:
    """Stores RetroPad button ID -> SDL GameController / Keyboard mappings."""

    # retro_id (0..15) -> SDL GameController button ID
    pad_for_retro: dict[int, int] = field(
        default_factory=lambda: {
            RETRO_DEVICE_ID_JOYPAD_UP: sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP,
            RETRO_DEVICE_ID_JOYPAD_DOWN: sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN,
            RETRO_DEVICE_ID_JOYPAD_LEFT: sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT,
            RETRO_DEVICE_ID_JOYPAD_RIGHT: sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT,
            RETRO_DEVICE_ID_JOYPAD_B: sdl2.SDL_CONTROLLER_BUTTON_A,  # Cross -> RetroPad B / Neo Geo A / Genesis B
            RETRO_DEVICE_ID_JOYPAD_A: sdl2.SDL_CONTROLLER_BUTTON_B,  # Circle -> RetroPad A / Neo Geo B / Genesis C
            RETRO_DEVICE_ID_JOYPAD_Y: sdl2.SDL_CONTROLLER_BUTTON_X,  # Square -> RetroPad Y / Neo Geo C / Genesis A
            RETRO_DEVICE_ID_JOYPAD_X: sdl2.SDL_CONTROLLER_BUTTON_Y,  # Triangle -> RetroPad X / Neo Geo D / Genesis Y
            RETRO_DEVICE_ID_JOYPAD_L: sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER,
            RETRO_DEVICE_ID_JOYPAD_R: sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER,
            RETRO_DEVICE_ID_JOYPAD_L2: PAD_AXIS_L2,
            RETRO_DEVICE_ID_JOYPAD_R2: PAD_AXIS_R2,
            RETRO_DEVICE_ID_JOYPAD_L3: sdl2.SDL_CONTROLLER_BUTTON_LEFTSTICK,
            RETRO_DEVICE_ID_JOYPAD_R3: sdl2.SDL_CONTROLLER_BUTTON_RIGHTSTICK,
            RETRO_DEVICE_ID_JOYPAD_SELECT: sdl2.SDL_CONTROLLER_BUTTON_BACK,  # Share -> Select / Coin
            RETRO_DEVICE_ID_JOYPAD_START: sdl2.SDL_CONTROLLER_BUTTON_START,  # Options -> Start
        }
    )
    # retro_id (0..15) -> SDL Keycode
    key_for_retro: dict[int, int] = field(
        default_factory=lambda: {
            RETRO_DEVICE_ID_JOYPAD_UP: sdl2.SDLK_UP,
            RETRO_DEVICE_ID_JOYPAD_DOWN: sdl2.SDLK_DOWN,
            RETRO_DEVICE_ID_JOYPAD_LEFT: sdl2.SDLK_LEFT,
            RETRO_DEVICE_ID_JOYPAD_RIGHT: sdl2.SDLK_RIGHT,
            RETRO_DEVICE_ID_JOYPAD_Y: sdl2.SDLK_z,
            RETRO_DEVICE_ID_JOYPAD_B: sdl2.SDLK_x,
            RETRO_DEVICE_ID_JOYPAD_A: sdl2.SDLK_c,
            RETRO_DEVICE_ID_JOYPAD_L: sdl2.SDLK_a,
            RETRO_DEVICE_ID_JOYPAD_X: sdl2.SDLK_s,
            RETRO_DEVICE_ID_JOYPAD_R: sdl2.SDLK_d,
            RETRO_DEVICE_ID_JOYPAD_L2: sdl2.SDLK_q,
            RETRO_DEVICE_ID_JOYPAD_R2: sdl2.SDLK_e,
            RETRO_DEVICE_ID_JOYPAD_L3: sdl2.SDLK_1,
            RETRO_DEVICE_ID_JOYPAD_R3: sdl2.SDLK_2,
            RETRO_DEVICE_ID_JOYPAD_SELECT: sdl2.SDLK_RSHIFT,
            RETRO_DEVICE_ID_JOYPAD_START: sdl2.SDLK_RETURN,
        }
    )

    @property
    def pad_btn_map(self) -> dict[int, int]:
        """Returns {SDL_CONTROLLER_BUTTON_*: retro_id}."""
        return {btn: retro_id for retro_id, btn in self.pad_for_retro.items()}

    @property
    def key_map(self) -> dict[int, int]:
        """Returns {SDLK_*: retro_id}."""
        return {sym: retro_id for retro_id, sym in self.key_for_retro.items()}

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "pad_for_retro": {str(k): v for k, v in self.pad_for_retro.items()},
            "key_for_retro": {str(k): v for k, v in self.key_for_retro.items()},
        }
        path.write_text(json.dumps(payload, indent=2))

    @classmethod
    def load(cls, path: Path) -> ControlBindings:
        bindings = cls()
        if not path.exists():
            return bindings
        try:
            data = json.loads(path.read_text())
            if "pad_for_retro" in data:
                bindings.pad_for_retro = {int(k): int(v) for k, v in data["pad_for_retro"].items()}
            if "key_for_retro" in data:
                bindings.key_for_retro = {int(k): int(v) for k, v in data["key_for_retro"].items()}
        except Exception:
            pass
        return bindings



class UIFontManager:
    CONFIG_PATH = str(_vd_cfg_dir() / "ui_font.json")
    SKIP_KEYWORDS = (
        "emoji", "symbol", "nerd", "awesome", "dingbat", "webding",
        "wingding", "math", "braille", "lastresort", "unifont", "cjk",
    )

    def __init__(self, renderer=None):
        self.renderer = renderer
        self.font_name = "DejaVu Sans"
        self.font_size = 17.0
        self.font_scale = 1.0
        self.fonts = {}
        self.available_paths = {}
        self.search_query = ""
        self._pending_font = None
        self._load_config()
        self._discover_english_fonts()

    def _load_config(self):
        try:
            if os.path.exists(self.CONFIG_PATH):
                with open(self.CONFIG_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self.font_name = data.get("font_name", self.font_name)
                self.font_size = float(data.get("font_size", self.font_size))
                self.font_scale = float(data.get("font_scale", self.font_scale))
        except Exception:
            pass

    def save_config(self):
        try:
            os.makedirs(os.path.dirname(self.CONFIG_PATH), exist_ok=True)
            with open(self.CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "font_name": self.font_name,
                        "font_size": self.font_size,
                        "font_scale": self.font_scale,
                    },
                    f,
                    indent=2,
                )
        except Exception:
            pass

    def _discover_english_fonts(self):
        import subprocess
        self.available_paths = {"Default (ProggyClean)": None}
        found = {}
        try:
            out = subprocess.check_output(
                ["fc-list", ":lang=en", "family", "style", "file"],
                text=True,
                stderr=subprocess.DEVNULL,
            )
            for line in out.splitlines():
                # Format: /path/to/font.ttf: Family Name:style=Regular
                parts = line.split(":")
                if len(parts) < 2:
                    continue
                path = parts[0].strip()
                low_path = path.lower()
                if not low_path.endswith((".ttf", ".otf")):
                    continue
                if any(k in low_path for k in self.SKIP_KEYWORDS):
                    continue
                family = parts[1].split(",")[0].strip()
                style = ""
                for seg in parts[2:]:
                    if seg.strip().startswith("style="):
                        style = seg.strip()[6:].split(",")[0].strip()
                        break
                label = f"{family} ({style})" if style and style.lower() not in ("regular", "normal") else family
                if label not in found:
                    found[label] = path
        except Exception:
            pass

        for name in sorted(found.keys(), key=lambda s: s.lower()):
            self.available_paths[name] = found[name]

    def _load_font_into_atlas(self, name):
        if name in self.fonts:
            return self.fonts[name]
        io = imgui.get_io()
        if hasattr(imgui, "ConfigFlags_") and hasattr(imgui.ConfigFlags_, "docking_enable"):
            io.config_flags |= imgui.ConfigFlags_.docking_enable

        if name == "Default (ProggyClean)":
            fnt = io.fonts.add_font_default()
            self.fonts[name] = fnt
            return fnt
        path = self.available_paths.get(name)
        if not path or not os.path.exists(path):
            return None
        try:
            fnt = io.fonts.add_font_from_file_ttf(path, self.font_size)
            if fnt is not None:
                self.fonts[name] = fnt
                return fnt
        except Exception:
            pass
        return None

    def register_fonts(self):
        self._load_font_into_atlas("Default (ProggyClean)")
        if self.font_name in self.available_paths:
            self._load_font_into_atlas(self.font_name)
        for preferred in (
            "DejaVu Sans", "Noto Sans", "Inter", "Roboto",
            "JetBrains Mono", "Fira Code", "Liberation Sans",
            "Cantarell", "Ubuntu", "Hack",
        ):
            if preferred in self.available_paths:
                self._load_font_into_atlas(preferred)
        if self.font_name not in self.fonts:
            self.font_name = next((k for k in self.fonts if k != "Default (ProggyClean)"), "Default (ProggyClean)")
        self.apply_scale()

    def apply_scale(self):
        style = imgui.get_style()
        if hasattr(style, "font_scale_main"):
            style.font_scale_main = self.font_scale

    def _rebuild_sdl_font_texture(self):
        if self.renderer is not None and hasattr(self.renderer, "invalidate_textures"):
            self.renderer.invalidate_textures()

    def process_pending(self):
        if not self._pending_font:
            return
        name = self._pending_font
        self._pending_font = None
        if name not in self.fonts:
            fnt = self._load_font_into_atlas(name)
            if fnt is None:
                return
            self._rebuild_sdl_font_texture()
        self.font_name = name
        self.save_config()

    def push_active(self):
        fnt = self.fonts.get(self.font_name)
        if fnt is not None:
            try:
                imgui.push_font(fnt, self.font_size * self.font_scale)
                return True
            except TypeError:
                imgui.push_font(fnt)
                return True
        return False

    def draw_menu(self):
        if imgui.begin_menu("Font"):
            imgui.text_disabled("UI Text Scale")
            for scale_val, label in [
                (0.85, "85% (Compact)"),
                (1.00, "100% (Default)"),
                (1.15, "115% (Medium)"),
                (1.30, "130% (Large)"),
                (1.50, "150% (Handheld / Couch)"),
            ]:
                selected = abs(self.font_scale - scale_val) < 0.01
                clicked, _ = imgui.menu_item(label, "", selected)
                if clicked:
                    self.font_scale = scale_val
                    self.apply_scale()
                    self.save_config()

            imgui.separator()
            imgui.text_disabled(f"English Fonts ({len(self.available_paths)})")
            imgui.set_next_item_width(240.0)
            _, self.search_query = imgui.input_text("##font_search", self.search_query, 64)
            imgui.separator()

            q = self.search_query.strip().lower()
            if imgui.begin_child("##font_list_scroll", imgui.ImVec2(280.0, 280.0), False):
                for name in self.available_paths.keys():
                    if q and q not in name.lower():
                        continue
                    selected = (name == self.font_name)
                    clicked, _ = imgui.menu_item(name, "", selected)
                    if clicked and not selected:
                        self._pending_font = name
                imgui.end_child()
            imgui.end_menu()


class SDL2ImGuiRenderer:
    """Renders Dear ImGui draw lists directly onto an SDL_Renderer via SDL_RenderGeometry."""

    def __init__(self, window: ctypes.c_void_p, renderer: ctypes.c_void_p) -> None:
        self.window = window
        self.renderer = renderer
        self.ctx = imgui.create_context()
        imgui.set_current_context(self.ctx)
        self.font_mgr = UIFontManager(self)
        self.font_mgr.register_fonts()

        imgui.get_style().scale_all_sizes(1.15)

        imgui.set_current_context(self.ctx)
        io = imgui.get_io()
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.set_ini_filename("")
        imgui.style_colors_dark()
        self._textures: dict[int, ctypes.c_void_p] = {}
        self._img_textures: dict[str, int] = {}
        self._next_img_id: int = -1

    def _get_raw_mouse_pos(self) -> tuple[float, float]:
        """Reads true OS window mouse coordinates unaffected by SDL_RenderSetLogicalSize."""
        mx, my = ctypes.c_int(0), ctypes.c_int(0)
        sdl2.SDL_GetMouseState(ctypes.byref(mx), ctypes.byref(my))
        return float(mx.value), float(my.value)

    def process_event(self, event: sdl2.SDL_Event) -> bool:
        """Forwards SDL2 mouse/keyboard events to ImGui. Returns True if ImGui captured input."""
        imgui.set_current_context(self.ctx)
        io = imgui.get_io()
        etype = event.type

        if etype == sdl2.SDL_MOUSEMOTION:
            mx, my = self._get_raw_mouse_pos()
            io.add_mouse_pos_event(mx, my)
            return io.want_capture_mouse
        if etype in (sdl2.SDL_MOUSEBUTTONDOWN, sdl2.SDL_MOUSEBUTTONUP):
            mx, my = self._get_raw_mouse_pos()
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
                sdl2.SDLK_KP_ENTER: imgui.Key.keypad_enter,
                sdl2.SDLK_ESCAPE: imgui.Key.escape,
                sdl2.SDLK_DELETE: imgui.Key.delete,
                sdl2.SDLK_LEFT: imgui.Key.left_arrow,
                sdl2.SDLK_RIGHT: imgui.Key.right_arrow,
                sdl2.SDLK_UP: imgui.Key.up_arrow,
                sdl2.SDLK_DOWN: imgui.Key.down_arrow,
                sdl2.SDLK_HOME: imgui.Key.home,
                sdl2.SDLK_END: imgui.Key.end,
                sdl2.SDLK_PAGEUP: imgui.Key.page_up,
                sdl2.SDLK_PAGEDOWN: imgui.Key.page_down,
                sdl2.SDLK_a: imgui.Key.a,
                sdl2.SDLK_c: imgui.Key.c,
                sdl2.SDLK_v: imgui.Key.v,
                sdl2.SDLK_x: imgui.Key.x,
                sdl2.SDLK_y: imgui.Key.y,
                sdl2.SDLK_z: imgui.Key.z,
            }
            mod = event.key.keysym.mod
            io.add_key_event(imgui.Key.mod_ctrl, bool(mod & sdl2.KMOD_CTRL))
            io.add_key_event(imgui.Key.mod_shift, bool(mod & sdl2.KMOD_SHIFT))
            io.add_key_event(imgui.Key.mod_alt, bool(mod & sdl2.KMOD_ALT))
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
        mx, my = self._get_raw_mouse_pos()
        io.add_mouse_pos_event(mx, my)
        io.delta_time = 1.0 / 60.0
        self.font_mgr.process_pending()
        imgui.new_frame()
        if hasattr(imgui, "dock_space_over_viewport") and hasattr(imgui, "DockNodeFlags_"):
            self._dockspace_id = imgui.dock_space_over_viewport(
                0,
                imgui.get_main_viewport(),
                imgui.DockNodeFlags_.passthru_central_node,
            )
        self._pushed_font = self.font_mgr.push_active()

    def _sync_textures(self, draw_data: imgui.ImDrawData) -> None:
        for tex in draw_data.textures:
            if tex.status in (
                imgui.ImTextureStatus.want_create,
                imgui.ImTextureStatus.want_updates,
            ):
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

    def get_central_viewport_rect(self) -> tuple[int, int, int, int] | None:
        return getattr(self, "_cached_central_rect", None)

    def _update_central_viewport_rect(self, status_bar_h: float = 0.0) -> None:
        vp = imgui.get_main_viewport()
        if vp is None:
            return
        x0, y0 = float(vp.work_pos.x), float(vp.work_pos.y)
        w0, h0 = float(vp.work_size.x), float(vp.work_size.y)

        dock_id = getattr(self, "_dockspace_id", 0)
        if dock_id and hasattr(imgui, "internal") and hasattr(imgui.internal, "dock_builder_get_central_node"):
            node = imgui.internal.dock_builder_get_central_node(dock_id)
            if node is not None and node.size.x > 32.0 and node.size.y > 32.0:
                x0, y0 = float(node.pos.x), float(node.pos.y)
                w0, h0 = float(node.size.x), float(node.size.y)

        if status_bar_h > 0.0:
            bottom = min(y0 + h0, float(vp.pos.y + vp.size.y) - status_bar_h)
            h0 = max(32.0, bottom - y0)

        self._cached_central_rect = (
            int(round(x0)),
            int(round(y0)),
            int(round(w0)),
            int(round(h0)),
        )

    def render(self) -> None:
        imgui.set_current_context(self.ctx)
        if getattr(self, '_pushed_font', False):
            imgui.pop_font()
            self._pushed_font = False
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

    def load_image_texture(self, img_path: Path, nearest: bool = False) -> tuple[int, int, int] | None:
        """Loads an image file into an SDL_Texture registered for imgui.image(). Returns (tex_id, w, h)."""
        key = f"{img_path}|{'nearest' if nearest else 'linear'}"
        if key in self._img_textures:
            tid = self._img_textures[key]
            sdl_tex = self._textures.get(tid)
            if sdl_tex:
                w, h = ctypes.c_int(0), ctypes.c_int(0)
                sdl2.SDL_QueryTexture(sdl_tex, None, None, ctypes.byref(w), ctypes.byref(h))
                return tid, w.value, h.value
            return None

        if not img_path.exists():
            return None

        try:
            from sdl2 import sdlimage

            raw_surf = sdlimage.IMG_Load(str(img_path).encode("utf-8"))
            if not raw_surf:
                return None
            rgba_surf = sdl2.SDL_ConvertSurfaceFormat(raw_surf, sdl2.SDL_PIXELFORMAT_ABGR8888, 0)
            sdl2.SDL_FreeSurface(raw_surf)
            if not rgba_surf:
                return None
            try:
                w, h = int(rgba_surf.contents.w), int(rgba_surf.contents.h)
                hint = b"nearest" if nearest else b"linear"
                sdl2.SDL_SetHint(sdl2.SDL_HINT_RENDER_SCALE_QUALITY, hint)
                sdl_tex = sdl2.SDL_CreateTextureFromSurface(self.renderer, rgba_surf)
                if not sdl_tex:
                    return None
                sdl2.SDL_SetTextureBlendMode(sdl_tex, sdl2.SDL_BLENDMODE_BLEND)
                tid = self._next_img_id
                self._next_img_id -= 1
                self._textures[tid] = sdl_tex
                self._img_textures[key] = tid
                return tid, w, h
            finally:
                sdl2.SDL_FreeSurface(rgba_surf)
        except Exception:
            return None

    def update_rgba_texture(self, key: str, rgba_arr: np.ndarray) -> int | None:
        """Uploads a contiguous (H, W, 4) uint8 RGBA array into a cached nearest-neighbor SDL_Texture."""
        h, w = int(rgba_arr.shape[0]), int(rgba_arr.shape[1])
        cache_key = f"dyn_rgba|{key}|{w}x{h}"
        tid = self._img_textures.get(cache_key)
        sdl_tex = self._textures.get(tid) if tid is not None else None
        if sdl_tex is None:
            sdl2.SDL_SetHint(sdl2.SDL_HINT_RENDER_SCALE_QUALITY, b"nearest")
            sdl_tex = sdl2.SDL_CreateTexture(
                self.renderer,
                sdl2.SDL_PIXELFORMAT_ABGR8888,
                sdl2.SDL_TEXTUREACCESS_STREAMING,
                w,
                h,
            )
            if not sdl_tex:
                return None
            sdl2.SDL_SetTextureBlendMode(sdl_tex, sdl2.SDL_BLENDMODE_BLEND)
            tid = self._next_img_id
            self._next_img_id -= 1
            self._textures[tid] = sdl_tex
            self._img_textures[cache_key] = tid
        arr_c = np.ascontiguousarray(rgba_arr, dtype=np.uint8)
        if not hasattr(self, "_img_buffers"):
            self._img_buffers = {}
        self._img_buffers[cache_key] = arr_c
        sdl2.SDL_UpdateTexture(sdl_tex, None, arr_c.ctypes.data_as(ctypes.c_void_p), w * 4)
        return tid

    def update_rgba_subrect(self, key: str, full_w: int, full_h: int, x: int, y: int, patch_rgba: np.ndarray) -> int | None:
        cache_key = f"dyn_rgba|{key}|{full_w}x{full_h}"
        tid = self._img_textures.get(cache_key)
        sdl_tex = self._textures.get(tid) if tid is not None else None
        if sdl_tex is None:
            return None
        ph, pw = int(patch_rgba.shape[0]), int(patch_rgba.shape[1])
        if pw <= 0 or ph <= 0:
            return tid
        patch_c = np.ascontiguousarray(patch_rgba, dtype=np.uint8)
        rect = sdl2.SDL_Rect(int(x), int(y), pw, ph)
        sdl2.SDL_UpdateTexture(sdl_tex, ctypes.byref(rect), patch_c.ctypes.data_as(ctypes.c_void_p), pw * 4)
        return tid

    def clear_image_cache(self) -> None:
        for tid in self._img_textures.values():
            tex = self._textures.pop(tid, None)
            if tex:
                sdl2.SDL_DestroyTexture(tex)
        self._img_textures.clear()

    def invalidate_textures(self) -> None:
        for tex in self._textures.values():
            sdl2.SDL_DestroyTexture(tex)
        self._textures.clear()
        self._img_textures.clear()
        imgui.set_current_context(self.ctx)
        for tex in imgui.get_platform_io().textures:
            tex.set_tex_id(0)
            tex.set_status(imgui.ImTextureStatus.want_create)


    def shutdown(self) -> None:
        for tex in self._textures.values():
            sdl2.SDL_DestroyTexture(tex)
        self._textures.clear()
        imgui.destroy_context(self.ctx)


class VyperOverlay:
    """Esc-toggled in-game overlay for Pause/Reset, ROM loading, and Controller Remapping."""

    CONFIG_PATH = _vd_cfg_dir() / "controls.json"

    def __init__(
        self,
        window: ctypes.c_void_p,
        renderer: ctypes.c_void_p,
        rom_dir: Path,
        on_reset: Callable[[], None],
        on_load_rom: Callable[[Path], None],
        on_quit: Callable[[], None],
        on_save_state: Callable[[], None],
        on_load_state: Callable[[int], bool],
        on_power_off: Callable[[], None] | None = None,
        hw: dict[str, Any] | None = None,
        on_core_option_changed: Callable[[str, str], None] | None = None,
        net_host: Any = None,
        core_dir: Path | None = None,
        on_load_core: Callable[[Path], None] | None = None,
        on_shader_changed: Callable[[Path | None], None] | None = None,
        get_shader_parameters: Callable[[], list[dict]] | None = None,
        on_shader_param_changed: Callable[[str, float], None] | None = None,
        on_toggle_fullscreen: Callable[[], None] | None = None,
        on_launch_p2_instance: Callable[[], str] | None = None,
        on_theme_changed: Callable[[str], None] | None = None,
        get_state_thumb_path: Callable[[int], Path | None] | None = None,
        on_boot_bios: Callable[[], None] | None = None,
    ) -> None:
        self.on_theme_changed = on_theme_changed
        self.get_state_thumb_path = get_state_thumb_path
        self.ui = SDL2ImGuiRenderer(window, renderer)
        self.show_hidden_dirs: bool = True
        self.on_toggle_fullscreen = on_toggle_fullscreen
        self.rom_dir = rom_dir

        vd_cores = _vd_data_dir() / "cores"
        vd_cores.mkdir(parents=True, exist_ok=True)
        self.core_dir = core_dir if (core_dir is not None and core_dir.is_dir()) else vd_cores
        self.on_load_core = on_load_core

        self.start_dir = Path.cwd()
        self.on_reset = on_reset
        self.on_power_off = on_power_off
        self.on_load_rom = on_load_rom
        self.on_boot_bios = on_boot_bios

        self.valid_extensions: set[str] = {
            # Sega (Genesis / MD, Master System, Game Gear, 32X, Saturn, Dreamcast)
            ".md",
            ".bin",
            ".gen",
            ".smd",
            ".sms",
            ".sg",
            ".gg",
            ".32x",
            ".cdi",
            ".gdi",
            # Nintendo (NES/FDS, SNES, N64, GB/GBC/GBA, DS, 3DS, GameCube/Wii)
            ".nes",
            ".fds",
            ".smc",
            ".sfc",
            ".z64",
            ".n64",
            ".v64",
            ".gb",
            ".gbc",
            ".gba",
            ".nds",
            ".dsi",
            ".3ds",
            ".3dsx",
            ".cci",
            ".cxi",
            ".app",
            ".bcxi",
            ".bcci",
            ".bcia",
            ".rvz",
            ".gcm",
            ".gcz",
            ".wbfs",
            ".wad",
            ".dol",
            ".elf",
            # Sony (PS1, PS2, PSP) & Disc Images
            ".cue",
            ".chd",
            ".iso",
            ".pbp",
            ".m3u",
            ".cso",
            # Arcade / Archives
            ".zip",
            ".7z",
            ".neo",
        }

        self.on_quit = on_quit
        self.on_save_state = on_save_state
        self.on_load_state = on_load_state
        self.state_slot: int = 0
        self._state_status: str = ""
        self.ghost_replay_mode: bool = False
        self.ghost_tune = GhostTuneSettings.load()
        self.ghost_opacity: float = self.ghost_tune.opacity
        self.ghost_status_txt: str = ""
        self.scout_engine = None
        self.scout_hud_enabled: bool = False
        self.scout_active_room_only: bool = False
        self.scout_zoom: float = 1.0
        self.scout_pan_x: float = 0.0
        self.scout_pan_y: float = 0.0
        self.scout_follow_player: bool = True
        self._scout_win_placed: bool = False
        self.scout_visual_tiles: bool = True
        self.scout_sotn_blocks: bool = True
        self.scout_idle_sec: float = 15.0

        self.visible = True
        self.paused = False
        self.core_name: str = "default"
        self.active_port: int = 0  # 0 = Player 1, 1 = Player 2
        self.core_descriptors: dict[tuple[int, int], str] = {}
        self.bindings_by_port: dict[int, ControlBindings] = {
            0: ControlBindings.load(self._bindings_path_for("default", 0)),
            1: ControlBindings.load(self._bindings_path_for("default", 1)),
        }

        self.net_host = net_host
        self.on_launch_p2_instance = on_launch_p2_instance
        self.net_settings = NetworkSettings.load()
        self._net_status_msg: str = ""
        self.resolved_udp_remote: str = ""
        self._puid_copied_until: float = 0.0

        self.video = VideoSettings.load()
        self.on_shader_changed = on_shader_changed
        self.get_shader_parameters = get_shader_parameters
        self.on_shader_param_changed = on_shader_param_changed
        self._shader_dir_input: str = str(self.video.shader_dir)
        self.shader_sub_dirs: list[Path] = []
        self.shader_files: list[Path] = []
        self.refresh_shader_list()

        self.artwork = ArtworkManager()
        self._hovered_rom: Path | None = None
        self._art_category_idx: int = 0
        self._art_categories = [
            ("Box Art", "Named_Boxarts"),
            ("Title", "Named_Titles"),
            ("Snap", "Named_Snaps"),
        ]

        self.on_core_option_changed = on_core_option_changed
        self.dynamic_core_options: dict[str, str] = {}
        self.dynamic_option_choices: dict[str, list[str]] = {}
        self.dynamic_option_labels: dict[str, str] = {}
        self.dynamic_option_visible: dict[str, bool] = {}
        self.dynamic_option_descriptions: dict[str, str] = {}
        self.dynamic_option_categories: dict[str, str] = {}
        self.core_opts = CoreSettings.load()
        self._core_opt_filter: str = ""
        self._core_opt_selected_cat: str = ""
        self._core_opt_hovered: tuple[str, str, str] | None = None
        self.selected_bios_by_core: dict[str, str] = {}
        self._bios_files: list[Path] = []
        self._load_bios_selections()

        # Floating inspector window visibility (remain open even when top bar closes)
        self.show_cpu_vdp: bool = False
        self.show_gb_ppu_viewer: bool = False
        self.show_debugger_lite: bool = False
        self.show_ram_tools: bool = False
        self.show_frametime_graph: bool = False
        self.show_voxel3d: bool = False
        self.voxel_image_path: str | None = None
        self._pending_voxel_image: str | None = None
        self._voxel_dialog_open: bool = False
        self.wram_rumble: bool = False
        self._frametime_history: list[float] = []
        self.dbg_step_frames_pending: int = 0
        self.dbg_break_in_input: int = 1
        self.dbg_follow_pc: bool = True
        self.dbg_goto_addr: str = "C000"
        self.dbg_view_addr: int = 0xC000
        self.dbg_breakpoints: dict[int, bool] = {}
        self._pyboy_hook_core = None
        self._pyboy_hooked_addrs: set[int] = set()
        self._pyboy_hook_hit: tuple[int, int, int, int, int, int] | None = None
        self._pyboy_last_hook_regs: dict[str, int] | None = None
        self.dbg_bp_input: str = ""
        self.dbg_watches: list[dict[str, Any]] = []
        self.dbg_watch_name: str = ""
        self.dbg_watch_addr: str = ""
        self.dbg_watch_size: int = 0
        self.dbg_status_msg: str = "Ready (F6: Pause, F10: +1f)"
        self._dbg_rom_bytes: bytes = b""
        self._dbg_loaded_rom: str = ""
        self._dbg_profile_rom: str = ""
        self.dbg_scan_val: str = "0"
        self.dbg_scan_size: int = 0
        self.dbg_scan_results: list[tuple[int, int]] | None = None
        self.dbg_right_w: float = 290.0 
        self._gb_tilemap_sel: int = 0
        self._gb_oam_active_only: bool = True
        self.show_mem_viewer: bool = False
        self.show_py_console: bool = False
        self.show_coop_script: bool = False
        self.core = None
        self.show_vxor_window: bool = False
        self.show_code_editor: bool = False
        self.show_shader_params: bool = False
        self.show_core_options: bool = False
        self.show_native_controls: bool = False
        self.native_listening_for: tuple[str, int | str] | None = None
        self._code_editor = None
        self._code_editor_path: str = ""
        self._code_editor_lang: int = 0
        self._code_editor_status: str = ""
        self._code_editor_minimap: bool = True
        self.vxor_session = VxorReplaySession(keyframe_interval=120)
        self.vxor_path: str = "replays/session.vxor"
        self.script_engine = LiveScriptEngine()
        self._script_path_input: str = "scripts/enemy_possession.py"
        self._script_lang_idx: int = 0
        self._live_script_buf: str = "def on_frame():\n    p2 = get_input(2)\n    if p2.get('a'):\n        log('P2 pressed A @ frame', frame())\n"

        # Memory viewer state
        self._mem_region: int = 0
        self._mem_addr_input: str = "FF0000"
        self._mem_base_addr: int = 0xFF0000

        # Python hardware console state
        self._py_input: str = ""
        self._py_history: list[tuple[tuple[float, float, float, float], str]] = [
            (
                self._theme_accent(),
                "VyperDrive Hardware REPL ready. Locals: cpu, bus, vdp, wram, z80, psg, sram, peek8, poke8, peek16, poke16",
            )
        ]
        self._py_cmd_log: list[str] = []
        self._py_cmd_idx: int = -1
        self._py_scroll_bottom: bool = False
        self._py_ns: dict[str, Any] = {}

        # Hardware references
        self.hw: dict[str, Any] = {}
        if hw:
            self.set_hardware_context(hw)

        self.listening_for: tuple[str, int] | None = None
        self.show_hidden_dirs: bool = False
        self.sub_dirs: list[Path] = []
        self.rom_files: list[Path] = []
        self.refresh_rom_list()
        self.core_sub_dirs: list[Path] = []
        self.core_files: list[Path] = []
        self.refresh_core_list()

        self.theme = ThemeSettings.load()
        self.apply_theme()

    @property
    def bindings(self) -> ControlBindings:
        return self.bindings_by_port[self.active_port]

    @bindings.setter
    def bindings(self, value: ControlBindings) -> None:
        self.bindings_by_port[self.active_port] = value

    def bindings_for_port(self, port: int) -> ControlBindings:
        return self.bindings_by_port.setdefault(
            port, ControlBindings.load(self._bindings_path_for(self.core_name, port))
        )

    def _bindings_path_for(self, core_name: str, port: int = 0) -> Path:
        slug = "".join(c.lower() if c.isalnum() else "_" for c in core_name).strip("_") or "default"
        suffix = "" if port == 0 else f"_p{port + 1}"
        return _vd_cfg_dir() / f"controls_{slug}{suffix}.json"

    def _bios_config_path(self) -> Path:
        return _vd_cfg_dir() / "bios_selection.json"

    def _load_bios_selections(self) -> None:
        p = self._bios_config_path()
        if p.exists():
            try:
                self.selected_bios_by_core = {str(k): str(v) for k, v in json.loads(p.read_text()).items()}
            except Exception:
                self.selected_bios_by_core = {}

    def _save_bios_selections(self) -> None:
        p = self._bios_config_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.selected_bios_by_core, indent=2))

    def get_bios_dir_for_active_core(self) -> Path:
        sys_root = _vd_data_dir() / "system"
        low = (self.core_name or "").lower()
        if any(k in low for k in ("pcsx2", "pcee", "lrps2", "parallel ps2", "ps2")):
            d = sys_root / "pcsx2" / "bios"
            d.mkdir(parents=True, exist_ok=True)
            return d
        sys_root.mkdir(parents=True, exist_ok=True)
        return sys_root

    def refresh_bios_list(self) -> list[Path]:
        bdir = self.get_bios_dir_for_active_core()
        skip_exts = {".nvm", ".mec", ".txt", ".md", ".json", ".ini", ".cfg", ".log"}
        if bdir.is_dir():
            self._bios_files = sorted(
                [f for f in bdir.iterdir() if f.is_file() and f.suffix.lower() not in skip_exts],
                key=lambda x: x.name.lower(),
            )
        else:
            self._bios_files = []
        return self._bios_files

    def get_selected_bios(self) -> str:
        return self.selected_bios_by_core.get(self.core_name, "")

    def apply_selected_bios(self) -> None:
        if self.on_core_option_changed is None or not self.core_name or self.core_name == "default":
            return
        sel = self.get_selected_bios()
        if sel and not (self.get_bios_dir_for_active_core() / sel).is_file():
            sel = ""
        self.on_core_option_changed("vyper_bios_file", sel)

    def _render_bios_selector_section(self) -> None:
        low = (self.core_name or "").lower()
        if not low or low == "default" or not any(k in low for k in ("pcsx2", "pcee", "lrps2", "parallel ps2", "ps2")):
            return
        files = self._bios_files if self._bios_files else self.refresh_bios_list()
        cur_bios = self.get_selected_bios()
        if cur_bios and not any(f.name == cur_bios for f in files):
            cur_bios = ""
        imgui.separator()
        imgui.text_colored(self._theme_accent(), "BIOS Selector:")
        if imgui.is_item_hovered():
            imgui.set_tooltip(f"Folder: {self.get_bios_dir_for_active_core()}")
        display_lbl = cur_bios if cur_bios else "Auto (Match Game Region)"
        imgui.set_next_item_width(340.0)
        if imgui.begin_combo("##CoreBiosSelector", display_lbl):
            is_auto = cur_bios == ""
            if imgui.selectable("Auto (Match Game Region)", is_auto)[0]:
                self.selected_bios_by_core[self.core_name] = ""
                self._save_bios_selections()
                self.apply_selected_bios()
            if is_auto:
                imgui.set_item_default_focus()
            for bf in files:
                is_sel = bf.name == cur_bios
                if imgui.selectable(bf.name, is_sel)[0]:
                    self.selected_bios_by_core[self.core_name] = bf.name
                    self._save_bios_selections()
                    self.apply_selected_bios()
                if is_sel:
                    imgui.set_item_default_focus()
            imgui.end_combo()
        imgui.same_line()
        if imgui.button("Refresh##BiosRefresh"):
            self.refresh_bios_list()
        if self.on_boot_bios is not None:
            if imgui.button("Boot into BIOS", imgui.ImVec2(-1.0, 0.0)):
                self.apply_selected_bios()
                self.on_boot_bios()
                imgui.close_current_popup()

    def _core_options_path_for(self, core_name: str) -> Path:
        slug = "".join(c.lower() if c.isalnum() else "_" for c in core_name).strip("_") or "default"
        return _vd_cfg_dir() / f"core_options_{slug}.json"

    def set_core_input_descriptors(
        self, core_name: str, descriptors: dict[tuple[int, int], str], port: int = 0
    ) -> None:
        """Updates the Controls menu with the active core's button labels and loads P1/P2 profiles."""
        self.core_name = core_name or "default"
        self.core_descriptors = dict(descriptors)
        self.listening_for = None
        self.native_listening_for = None
        if getattr(self.core, "is_native_vyper", False):
            self.core.get_native_profile(0)
            self.core.get_native_profile(1)
            return
        self.bindings_by_port[0] = ControlBindings.load(self._bindings_path_for(self.core_name, 0))
        self.bindings_by_port[1] = ControlBindings.load(self._bindings_path_for(self.core_name, 1))

    def set_valid_extensions(self, extensions: list[str] | set[str]) -> None:
        """Restricts the ROM file browser to the active core's supported extensions."""
        normalized = {f".{ext.lstrip('.').lower()}" for ext in extensions if ext.strip()}
        # N64 cores advertise .bin alongside .z64/.n64/.v64, which pulls in PSX/Genesis .bin dumps
        if ".z64" in normalized and ".bin" in normalized:
            normalized.discard(".bin")
        self.valid_extensions = normalized
        self.refresh_rom_list()

    def set_core_options_schema(
        self,
        values: dict[str, str],
        choices: dict[str, list[str]],
        labels: dict[str, str] | None = None,
        visible: dict[str, bool] | None = None,
        descriptions: dict[str, str] | None = None,
        categories: dict[str, str] | None = None,
    ) -> None:
        """Populates the Core menu with native libretro options exposed by the active core."""
        self.dynamic_core_options = dict(values)
        self.dynamic_option_choices = {k: list(v) for k, v in choices.items()}
        self.dynamic_option_labels = dict(labels) if labels else {}
        self.dynamic_option_visible = dict(visible) if visible else {}
        self.dynamic_option_descriptions = dict(descriptions) if descriptions else {}
        self.dynamic_option_categories = dict(categories) if categories else {}

        opt_path = self._core_options_path_for(self.core_name)
        if opt_path.exists():
            try:
                saved = json.loads(opt_path.read_text())
                for k, v in saved.items():
                    if k in self.dynamic_option_choices and v in self.dynamic_option_choices[k]:
                        self.dynamic_core_options[k] = v
                        if self.on_core_option_changed is not None:
                            self.on_core_option_changed(k, v)
            except Exception:
                pass

    def get_control_mapping_rows(self, port: int | None = None) -> list[tuple[int, str, str, str, str]]:
        """Returns (retro_id, Core Action, RetroPad Name, Keyboard Label, Controller Label)."""
        p = self.active_port if port is None else port
        port_descs = {btn_id: label for (pt, btn_id), label in self.core_descriptors.items() if pt == p}
        target_bindings = self.bindings_for_port(p)

        if port_descs:
            ordered_ids = [r_id for r_id in DEFAULT_RETROPAD_ORDER if r_id in port_descs]
            for r_id in sorted(port_descs):
                if r_id not in ordered_ids:
                    ordered_ids.append(r_id)
            items = [(r_id, port_descs[r_id]) for r_id in ordered_ids]
        else:
            items = [(r_id, f"RetroPad {RETROPAD_NAMES[r_id]}") for r_id in DEFAULT_RETROPAD_ORDER]

        rows: list[tuple[int, str, str, str, str]] = []
        for retro_id, action_label in items:
            rp_name = RETROPAD_NAMES.get(retro_id, f"ID_{retro_id}")
            key_txt = format_key_sym(target_bindings.key_for_retro.get(retro_id))
            pad_txt = format_pad_btn(target_bindings.pad_for_retro.get(retro_id))
            rows.append((retro_id, action_label, rp_name, key_txt, pad_txt))
        return rows

    def _display_core_name(self) -> str:
        if not self.core_name or self.core_name == "default":
            return "No CORE loaded"
        return self.core_name.replace(" (VyperNative)", " - VyperHost")

    def _render_bottom_status_bar(self, current_rom_name: str, fps: float) -> None:
        io = imgui.get_io()
        bar_h = imgui.get_frame_height() + 4.0
        imgui.set_next_window_pos((0.0, io.display_size.y - bar_h), imgui.Cond_.always)
        imgui.set_next_window_size((io.display_size.x, bar_h), imgui.Cond_.always)
        imgui.set_next_window_bg_alpha(0.85)
        flags = (
            imgui.WindowFlags_.no_decoration
            | imgui.WindowFlags_.no_move
            | imgui.WindowFlags_.no_resize
            | imgui.WindowFlags_.no_saved_settings
            | imgui.WindowFlags_.no_nav
            | imgui.WindowFlags_.no_inputs
            | imgui.WindowFlags_.no_scrollbar
        )
        if imgui.begin("##BottomStatusBar", None, flags):
            state_tag = "PAUSED" if self.paused else "RUNNING"
            state_color = (1.0, 0.78, 0.25, 1.0) if self.paused else (0.45, 0.95, 0.6, 1.0)
            imgui.text_colored(state_color, f"[{state_tag}]")
            imgui.same_line()

            core_label = self._display_core_name()
            imgui.text(f"  {core_label}")

            net_backend = self.dynamic_core_options.get("xemu_network_backend", "").lower()
            active_remote = self.resolved_udp_remote.strip() or self.net_settings.udp_remote.strip()
            if net_backend == "udp" and active_remote:
                raw_remote = self.net_settings.udp_remote.strip()
                resolved_ip = (
                    self.resolved_udp_remote.split(":", 1)[0]
                    if ":" in self.resolved_udp_remote
                    else ""
                )
                raw_host = raw_remote.split(":", 1)[0] if ":" in raw_remote else raw_remote
                if self.resolved_udp_remote.strip() and self.resolved_udp_remote.strip() != raw_remote and resolved_ip == raw_host:
                    label = self.resolved_udp_remote.strip()
                elif resolved_ip and resolved_ip != raw_host:
                    label = f"{raw_remote} ({resolved_ip})"
                else:
                    label = active_remote
                imgui.same_line()
                imgui.text_colored(
                    self._theme_accent(),
                    f"  |  Connected to: {label}",
                )


            g_part = f"  |  {self.ghost_status_txt}" if self.ghost_status_txt else ""
            ms_str = f"{(1000.0 / fps):.1f} ms" if fps > 0.1 else "-- ms"
            right_txt = f"Slot {self.state_slot} (.ss{self.state_slot}){g_part}  |  {fps:.1f} FPS ({ms_str})"
            text_w = imgui.calc_text_size(right_txt).x
            avail_x = imgui.get_content_region_avail().x
            if avail_x > text_w + 12.0:
                imgui.same_line(io.display_size.x - text_w - 12.0)
                imgui.text_colored(self._theme_accent(), right_txt)
        imgui.end()

    def set_hardware_context(self, hw: dict[str, Any]) -> None:
        """Binds live emulator components (cpu, bus, vdp, wram, z80, psg, sram) to the inspectors & REPL."""
        self.hw.update(hw)
        bus = self.hw.get("bus")
        if "wram" not in self.hw and bus is not None and hasattr(bus, "wram"):
            self.hw["wram"] = bus.wram
        if "sram" not in self.hw and bus is not None and hasattr(bus, "sram"):
            self.hw["sram"] = bus.sram
        if "vdp" not in self.hw and bus is not None and hasattr(bus, "vdp"):
            self.hw["vdp"] = bus.vdp
        if "z80" not in self.hw and bus is not None and hasattr(bus, "z80"):
            self.hw["z80"] = bus.z80
        if "psg" not in self.hw and bus is not None and hasattr(bus, "psg"):
            self.hw["psg"] = bus.psg

        for k in ("cpu", "bus", "vdp", "wram", "z80", "psg", "sram", "vram"):
            self._py_ns.setdefault(k, None)
        self._py_ns.update(self.hw)
        self._py_ns["peek8"] = self._peek8
        self._py_ns["poke8"] = self._poke8
        self._py_ns["peek16"] = self._peek16
        self._py_ns["poke16"] = self._poke16
        if hasattr(self, "build_script_debugger_api"):
            self._py_ns.update(self.build_script_debugger_api())

    def _theme_accent(self) -> tuple[float, float, float, float]:
        theme = getattr(self, "theme", None)
        pal = THEME_PRESETS.get(theme.preset) if theme is not None else None
        if pal and "accent" in pal:
            return pal["accent"]
        return (0.45, 0.92, 1.0, 1.0)

    def record_frametime(self, dt_ms: float) -> None:
        if not getattr(self, "show_frametime_graph", False):
            return
        hist = self._frametime_history
        hist.append(float(max(0.1, min(250.0, dt_ms))))
        if len(hist) > 240:
            del hist[:-240]

    def _render_frametime_graph(self, fps: float) -> None:
        io = imgui.get_io()
        top_offset = (imgui.get_frame_height() + 12.0) if self.visible else 12.0
        win_w, win_h = 460.0, 126.0
        imgui.set_next_window_pos((max(12.0, io.display_size.x - win_w - 12.0), top_offset), imgui.Cond_.first_use_ever)
        imgui.set_next_window_size((win_w, win_h), imgui.Cond_.always)
        imgui.set_next_window_bg_alpha(0.76)
        flags = (
            imgui.WindowFlags_.no_title_bar
            | imgui.WindowFlags_.no_resize
            | imgui.WindowFlags_.no_saved_settings
            | imgui.WindowFlags_.no_focus_on_appearing
            | imgui.WindowFlags_.no_nav
        )
        if imgui.begin("##FrametimeGraphHUD", None, flags):
            acc = self._theme_accent()
            hist = self._frametime_history
            cur_ms = hist[-1] if hist else (1000.0 / fps if fps > 0.1 else 16.67)
            avg_ms = (sum(hist) / len(hist)) if hist else cur_ms
            max_ms = max(hist) if hist else cur_ms

            imgui.text_colored(acc, f"{fps:5.1f} FPS")
            imgui.same_line()
            imgui.text_disabled(f"|  avg {avg_ms:4.1f} ms  |  max {max_ms:4.1f} ms")

            avail = imgui.get_content_region_avail()
            gw = max(60.0, avail.x)
            gh = max(44.0, avail.y - 2.0)
            p0 = imgui.get_cursor_screen_pos()
            p1 = (p0[0] + gw, p0[1] + gh)
            dl = imgui.get_window_draw_list()

            col_bg = imgui.get_color_u32((acc[0] * 0.10, acc[1] * 0.10, acc[2] * 0.10, 0.55))
            col_border = imgui.get_color_u32((acc[0], acc[1], acc[2], 0.35))
            col_ref = imgui.get_color_u32((acc[0], acc[1], acc[2], 0.24))
            col_fill = imgui.get_color_u32((acc[0], acc[1], acc[2], 0.18))
            col_line = imgui.get_color_u32((acc[0], acc[1], acc[2], 0.95))

            dl.add_rect_filled(p0, p1, col_bg, 3.0)
            dl.add_rect(p0, p1, col_border, 3.0)

            scale_max = max(40.0, min(100.0, max_ms * 1.15))
            y_16 = p1[1] - (16.67 / scale_max) * gh
            y_33 = p1[1] - (33.33 / scale_max) * gh
            if p0[1] < y_16 < p1[1]:
                dl.add_line((p0[0] + 1.0, y_16), (p1[0] - 1.0, y_16), col_ref, 1.0)
            if p0[1] < y_33 < p1[1]:
                dl.add_line((p0[0] + 1.0, y_33), (p1[0] - 1.0, y_33), col_ref, 1.0)

            n = len(hist)
            if n > 1:
                step_x = (gw - 4.0) / 239.0
                start_x = p1[0] - 2.0 - (n - 1) * step_x
                pts = []
                for idx, val in enumerate(hist):
                    px = start_x + idx * step_x
                    norm = min(1.0, val / scale_max)
                    py = p1[1] - 2.0 - norm * (gh - 4.0)
                    pts.append((px, py))
                for idx in range(len(pts) - 1):
                    x0, y0 = pts[idx]
                    x1, y1 = pts[idx + 1]
                    dl.add_quad_filled((x0, y0), (x1, y1), (x1, p1[1] - 1.0), (x0, p1[1] - 1.0), col_fill)
                dl.add_polyline(pts, col_line, 1.6, 0)

            imgui.dummy((gw, gh))
        imgui.end()

    def apply_theme(self) -> None:
        imgui.set_current_context(self.ui.ctx)
        imgui.style_colors_dark()
        style = imgui.get_style()
        style.window_rounding = self.theme.rounding
        style.child_rounding = self.theme.rounding
        style.frame_rounding = self.theme.rounding
        style.popup_rounding = self.theme.rounding
        style.grab_rounding = self.theme.rounding
        style.window_border_size = self.theme.border_size
        style.frame_border_size = self.theme.border_size
        style.popup_border_size = self.theme.border_size

        pal = THEME_PRESETS.get(self.theme.preset)
        if not pal:
            return

        mapping = [
            (imgui.Col_.window_bg, "bg"),
            (imgui.Col_.popup_bg, "popup"),
            (imgui.Col_.menu_bar_bg, "menubar"),
            (imgui.Col_.button, "btn"),
            (imgui.Col_.button_hovered, "btn_hover"),
            (imgui.Col_.button_active, "btn_active"),
            (imgui.Col_.header, "header"),
            (imgui.Col_.header_hovered, "btn_hover"),
            (imgui.Col_.header_active, "btn_active"),
            (imgui.Col_.frame_bg, "btn"),
            (imgui.Col_.frame_bg_hovered, "btn_hover"),
            (imgui.Col_.frame_bg_active, "btn_active"),
            (imgui.Col_.check_mark, "accent"),
            (imgui.Col_.slider_grab, "accent"),
            (imgui.Col_.slider_grab_active, "btn_active"),
            (imgui.Col_.border, "border"),
            (imgui.Col_.text, "text"),
            (imgui.Col_.text_disabled, "text_disabled"),
        ]
        for col_id, key in mapping:
            if key in pal:
                style.set_color_(col_id, imgui.ImVec4(*pal[key]))
        if getattr(self, "on_theme_changed", None) is not None:
            self.on_theme_changed(self.theme.preset)

    def _ui_button(self, label: str, size: tuple[float, float] = (0.0, 0.0)) -> bool:
     """Drop-in replacement for imgui.button() that draws a 9-sliced sprite sheet if configured."""
     sp = self.theme.button_sprite_path
     if sp is None:
         return imgui.button(label, size)

     tex_info = self.ui.load_image_texture(sp, nearest=self.theme.pixel_art_sprites)
     if tex_info is None:
         return imgui.button(label, size)

     tid, tw, th = tex_info
     visible_text = label.split("##", 1)[0]
     style = imgui.get_style()
     txt_sz = imgui.calc_text_size(visible_text)

     w = size[0] if size[0] > 0 else (
         imgui.get_content_region_avail().x if size[0] < 0 else txt_sz.x + style.frame_padding.x * 2.0
     )
     h = size[1] if size[1] > 0 else txt_sz.y + style.frame_padding.y * 2.0

     clicked = imgui.invisible_button(label, imgui.ImVec2(w, h))
     p_min = imgui.get_item_rect_min()
     p_max = imgui.get_item_rect_max()

     # Sprite sheet expects 3 vertical states: [0: Normal, 1: Hover, 2: Active]
     state_idx = 2 if imgui.is_item_active() else (1 if imgui.is_item_hovered() else 0)
     state_h = max(1, th // 3)
     v0 = (state_idx * state_h) / th
     v1 = ((state_idx + 1) * state_h) / th

     # 9-slice UV + screen coordinates so corners never stretch
     s = float(min(self.theme.sprite_slice_px, tw // 3, state_h // 3))
     du = s / max(1, tw)
     dv = s / max(1, th)
     sx0, sx1 = min(p_min.x + s, (p_min.x + p_max.x) * 0.5), max(p_max.x - s, (p_min.x + p_max.x) * 0.5)
     sy0, sy1 = min(p_min.y + s, (p_min.y + p_max.y) * 0.5), max(p_max.y - s, (p_min.y + p_max.y) * 0.5)

     xs = [p_min.x, sx0, sx1, p_max.x]
     ys = [p_min.y, sy0, sy1, p_max.y]
     us = [0.0, du, 1.0 - du, 1.0]
     vs = [v0, v0 + dv, v1 - dv, v1]

     dl = imgui.get_window_draw_list()
     tex_ref = imgui.ImTextureRef(tid)
     for row in range(3):
         for col in range(3):
             dl.add_image(
                 tex_ref,
                 imgui.ImVec2(xs[col], ys[row]),
                 imgui.ImVec2(xs[col + 1], ys[row + 1]),
                 imgui.ImVec2(us[col], vs[row]),
                 imgui.ImVec2(us[col + 1], vs[row + 1]),
             )

     # Centered label with subtle 1px drop shadow
     tx = p_min.x + (w - txt_sz.x) * 0.5
     ty = p_min.y + (h - txt_sz.y) * 0.5 + (1.0 if state_idx == 2 else 0.0)
     dl.add_text(imgui.ImVec2(tx + 1.0, ty + 1.0), imgui.get_color_u32((0.0, 0.0, 0.0, 0.85)), visible_text)
     dl.add_text(imgui.ImVec2(tx, ty), imgui.get_color_u32(imgui.Col_.text), visible_text)
     return clicked

    def _peek8(self, addr: int) -> int:
        bus = self.hw.get("bus")
        if bus is not None and hasattr(bus, "read8"):
            return int(bus.read8(addr & 0xFFFFFF)) & 0xFF
        wram = self.hw.get("wram")
        if wram is not None and 0xFF0000 <= (addr & 0xFFFFFF) <= 0xFFFFFF:
            return int(wram[addr & 0xFFFF])
        return 0

    def _poke8(self, addr: int, val: int) -> None:
        bus = self.hw.get("bus")
        if bus is not None and hasattr(bus, "write8"):
            bus.write8(addr & 0xFFFFFF, val & 0xFF)
            return
        wram = self.hw.get("wram")
        if wram is not None and 0xFF0000 <= (addr & 0xFFFFFF) <= 0xFFFFFF:
            wram[addr & 0xFFFF] = val & 0xFF

    def _peek16(self, addr: int) -> int:
        bus = self.hw.get("bus")
        if bus is not None and hasattr(bus, "read16"):
            return int(bus.read16(addr & 0xFFFFFF)) & 0xFFFF
        return (self._peek8(addr) << 8) | self._peek8(addr + 1)

    def _poke16(self, addr: int, val: int) -> None:
        bus = self.hw.get("bus")
        if bus is not None and hasattr(bus, "write16"):
            bus.write16(addr & 0xFFFFFF, val & 0xFFFF)
            return
        self._poke8(addr, (val >> 8) & 0xFF)
        self._poke8(addr + 1, val & 0xFF)

    def refresh_rom_list(self) -> None:
        self.sub_dirs: list[Path] = []
        self.rom_files = []
        if self.rom_dir.is_dir():
            for p in sorted(self.rom_dir.iterdir(), key=lambda x: x.name.lower()):
                if not self.show_hidden_dirs and p.name.startswith("."):
                    continue
                if p.is_dir():
                    self.sub_dirs.append(p)
                elif p.suffix.lower() in self.valid_extensions:
                    self.rom_files.append(p)

    def refresh_core_list(self) -> None:
        self.core_sub_dirs = []
        self.core_files = []
        if self.core_dir.is_dir():
            for p in sorted(self.core_dir.iterdir(), key=lambda x: x.name.lower()):
                if not self.show_hidden_dirs and p.name.startswith("."):
                    continue
                if p.is_dir():
                    self.core_sub_dirs.append(p)
                elif p.suffix.lower() in {".so", ".dll"}:
                    self.core_files.append(p)

    def refresh_shader_list(self) -> None:
        self.shader_sub_dirs = []
        self.shader_files = []
        self._shader_dir_input = str(self.video.shader_dir)
        if self.video.shader_dir.is_dir():
            for p in sorted(self.video.shader_dir.iterdir(), key=lambda x: x.name.lower()):
                if not self.show_hidden_dirs and p.name.startswith("."):
                    continue
                if p.is_dir():
                    self.shader_sub_dirs.append(p)
                elif p.suffix.lower() in {".glsl", ".glslp"}:
                    self.shader_files.append(p)

    def toggle(self) -> None:
        self.visible = not self.visible
        self.listening_for = None
        if self.visible:
            self.refresh_rom_list()

    @property
    def _has_open_windows(self) -> bool:
        return self.show_cpu_vdp or self.show_mem_viewer or self.show_gb_ppu_viewer or self.show_debugger_lite or self.show_ram_tools or self.show_py_console or self.show_coop_script or self.show_vxor_window or self.show_code_editor or self.show_shader_params or self.show_voxel3d or self.show_core_options or self.show_native_controls

    def _open_voxel_image_dialog(self) -> None:
        if self._voxel_dialog_open:
            return
        self._voxel_dialog_open = True

        def _worker() -> None:
            import shutil
            import subprocess
            chosen: str | None = None
            try:
                if shutil.which("zenity"):
                    r = subprocess.run(
                        [
                            "zenity",
                            "--file-selection",
                            "--title=Select Image to Voxelize",
                            "--file-filter=Images | *.png *.jpg *.jpeg *.webp *.bmp *.gif *.tga",
                        ],
                        capture_output=True,
                        text=True,
                    )
                    if r.returncode == 0:
                        chosen = r.stdout.strip()
                elif shutil.which("kdialog"):
                    r = subprocess.run(
                        [
                            "kdialog",
                            "--getopenfilename",
                            ".",
                            "*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tga|Image Files",
                        ],
                        capture_output=True,
                        text=True,
                    )
                    if r.returncode == 0:
                        chosen = r.stdout.strip()
                else:
                    import tkinter as tk
                    from tkinter import filedialog
                    root = tk.Tk()
                    root.withdraw()
                    chosen = filedialog.askopenfilename(
                        title="Select Image to Voxelize",
                        filetypes=[
                            ("Image Files", "*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tga"),
                            ("All Files", "*.*"),
                        ],
                    )
                    root.destroy()
            except Exception as e:
                print(f"[VOXEL3D] File dialog error: {e}", flush=True)
            finally:
                if chosen:
                    self._pending_voxel_image = chosen
                self._voxel_dialog_open = False

        import threading
        threading.Thread(target=_worker, daemon=True).start()

    def handle_event(self, event: sdl2.SDL_Event) -> bool:
        """Intercepts Esc toggle and active button-remapping capture. Returns True if consumed."""
        if event.type == sdl2.SDL_KEYDOWN and event.key.keysym.sym == sdl2.SDLK_ESCAPE:
            if self.native_listening_for is not None:
                self.native_listening_for = None
            elif self.listening_for is not None:
                self.listening_for = None
            else:
                self.toggle()
            return True

        if (
            event.type == sdl2.SDL_KEYDOWN
            and event.key.keysym.sym == sdl2.SDLK_SPACE
            and not event.key.repeat
            and self.native_listening_for is None
            and self.listening_for is None
            and not imgui.get_io().want_text_input
        ):
            space_bound = (
                sdl2.SDLK_SPACE in self.core.get_native_profile(0).key_for_bit.values()
                if getattr(self.core, "is_native_vyper", False)
                else sdl2.SDLK_SPACE in self.bindings.key_map
            )
            if not space_bound:
                self.paused = not self.paused
                return True

        if self.native_listening_for is not None and getattr(self.core, "is_native_vyper", False):
            kind, target = self.native_listening_for
            prof = self.core.get_native_profile(self.active_port)
            if event.type == sdl2.SDL_KEYDOWN and event.key.keysym.sym in (sdl2.SDLK_BACKSPACE, sdl2.SDLK_DELETE):
                if kind == "pad_btn":
                    prof.pad_btn_for_bit.pop(int(target), None)
                elif kind == "key_btn":
                    prof.key_for_bit.pop(int(target), None)
                elif kind == "axis":
                    prof.axis_map.pop(str(target), None)
                self.core.save_native_profile(self.active_port)
                self.native_listening_for = None
                return True
            if kind == "pad_btn":
                btn: int | None = None
                if event.type == sdl2.SDL_CONTROLLERBUTTONDOWN:
                    btn = int(event.cbutton.button)
                elif event.type == sdl2.SDL_CONTROLLERAXISMOTION and event.caxis.value > 16000:
                    if event.caxis.axis == sdl2.SDL_CONTROLLER_AXIS_TRIGGERLEFT:
                        btn = -100
                    elif event.caxis.axis == sdl2.SDL_CONTROLLER_AXIS_TRIGGERRIGHT:
                        btn = -101
                if btn is not None:
                    for b_idx, bound in list(prof.pad_btn_for_bit.items()):
                        if bound == btn and b_idx != int(target):
                            del prof.pad_btn_for_bit[b_idx]
                    prof.pad_btn_for_bit[int(target)] = btn
                    self.core.save_native_profile(self.active_port)
                    self.native_listening_for = None
                    return True
            elif kind == "key_btn" and event.type == sdl2.SDL_KEYDOWN:
                sym = int(event.key.keysym.sym)
                for b_idx, bound in list(prof.key_for_bit.items()):
                    if bound == sym and b_idx != int(target):
                        del prof.key_for_bit[b_idx]
                prof.key_for_bit[int(target)] = sym
                self.core.save_native_profile(self.active_port)
                self.native_listening_for = None
                return True
            elif kind == "axis" and event.type == sdl2.SDL_CONTROLLERAXISMOTION and abs(int(event.caxis.value)) > 16000:
                prof.axis_map[str(target)] = int(event.caxis.axis)
                self.core.save_native_profile(self.active_port)
                self.native_listening_for = None
                return True

        if self.listening_for is not None:
            mode, retro_id = self.listening_for
            if event.type == sdl2.SDL_KEYDOWN and event.key.keysym.sym in (
                sdl2.SDLK_BACKSPACE,
                sdl2.SDLK_DELETE,
            ):
                if mode == "pad":
                    self.bindings.pad_for_retro.pop(retro_id, None)
                else:
                    self.bindings.key_for_retro.pop(retro_id, None)
                self.bindings.save(self._bindings_path_for(self.core_name, self.active_port))
                self.listening_for = None
                return True

            if mode == "pad":
                btn: int | None = None
                if event.type == sdl2.SDL_CONTROLLERBUTTONDOWN:
                    btn = int(event.cbutton.button)
                elif event.type == sdl2.SDL_CONTROLLERAXISMOTION and event.caxis.value > 16000:
                    if event.caxis.axis == sdl2.SDL_CONTROLLER_AXIS_TRIGGERLEFT:
                        btn = PAD_AXIS_L2
                    elif event.caxis.axis == sdl2.SDL_CONTROLLER_AXIS_TRIGGERRIGHT:
                        btn = PAD_AXIS_R2

                if btn is not None:
                    for r_id, b in list(self.bindings.pad_for_retro.items()):
                        if b == btn and r_id != retro_id:
                            del self.bindings.pad_for_retro[r_id]
                    self.bindings.pad_for_retro[retro_id] = btn
                    self.bindings.save(self._bindings_path_for(self.core_name, self.active_port))
                    self.listening_for = None
                    return True

            if mode == "key" and event.type == sdl2.SDL_KEYDOWN:
                sym = int(event.key.keysym.sym)
                for r_id, k in list(self.bindings.key_for_retro.items()):
                    if k == sym and r_id != retro_id:
                        del self.bindings.key_for_retro[r_id]
                self.bindings.key_for_retro[retro_id] = sym
                self.bindings.save(self._bindings_path_for(self.core_name, self.active_port))
                self.listening_for = None
                return True

        if self.visible or self._has_open_windows:
            return self.ui.process_event(event)
        return False

    @staticmethod
    def _parse_hud_color(hex_str: str) -> int:
        s = hex_str.strip().lstrip("#")
        try:
            if len(s) == 6:
                r, g, b, a = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), 255
            elif len(s) == 8:
                r, g, b, a = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), int(s[6:8], 16)
            else:
                r, g, b, a = 0, 255, 102, 255
        except ValueError:
            r, g, b, a = 0, 255, 102, 255
        return imgui.get_color_u32((r / 255.0, g / 255.0, b / 255.0, a / 255.0))

    def _render_script_hud(self) -> None:
        cmds = getattr(self.script_engine, "draw_cmds", None)
        if not cmds:
            return
        io = imgui.get_io()
        ww, wh = float(io.display_size.x), float(io.display_size.y)
        ui_active = bool(self.visible or self._has_open_windows)
        crect = self.get_central_viewport_rect() if ui_active else None
        bx, by, bw, bh = (float(v) for v in crect) if crect is not None else (0.0, 0.0, ww, wh)

        fw = float(getattr(self.core, "frame_width", 0) or 160)
        fh = float(getattr(self.core, "frame_height", 0) or 144)
        aspect = float(getattr(self.core, "aspect_ratio", 0.0) or (fw / max(1.0, fh)))
        if bw / max(1.0, bh) > aspect:
            dh = bh
            dw = dh * aspect
        else:
            dw = bw
            dh = dw / max(0.01, aspect)
        dx = bx + (bw - dw) * 0.5
        dy = by + (bh - dh) * 0.5
        sx = dw / max(1.0, fw)
        sy = dh / max(1.0, fh)

        dl = imgui.get_background_draw_list()
        shadow_col = imgui.get_color_u32((0.0, 0.0, 0.0, 0.85))
        for cmd in cmds:
            kind = cmd[0]
            if kind == "rect":
                _, x, y, w, h, col_s, thick = cmd
                dl.add_rect(
                    imgui.ImVec2(dx + x * sx, dy + y * sy),
                    imgui.ImVec2(dx + (x + w) * sx, dy + (y + h) * sy),
                    self._parse_hud_color(col_s),
                    0.0,
                    thick,
                    0,
                )
            elif kind == "box":
                _, x, y, w, h, col_s = cmd
                dl.add_rect_filled(
                    imgui.ImVec2(dx + x * sx, dy + y * sy),
                    imgui.ImVec2(dx + (x + w) * sx, dy + (y + h) * sy),
                    self._parse_hud_color(col_s),
                )
            elif kind == "line":
                _, x1, y1, x2, y2, col_s, thick = cmd
                dl.add_line(
                    imgui.ImVec2(dx + x1 * sx, dy + y1 * sy),
                    imgui.ImVec2(dx + x2 * sx, dy + y2 * sy),
                    self._parse_hud_color(col_s),
                    thick,
                )
            elif kind == "text":
                _, x, y, txt, col_s = cmd
                px, py = dx + x * sx, dy + y * sy
                dl.add_text(imgui.ImVec2(px + 1.0, py + 1.0), shadow_col, txt)
                dl.add_text(imgui.ImVec2(px, py), self._parse_hud_color(col_s), txt)

    def get_central_viewport_rect(self) -> tuple[int, int, int, int] | None:
        return self.ui.get_central_viewport_rect() if hasattr(self.ui, "get_central_viewport_rect") else None

    def render(self, current_rom_name: str, fps: float, rewinding: bool = False) -> None:
        active_osd = (
            self.core.get_active_osd()
            if (self.core is not None and hasattr(self.core, "get_active_osd"))
            else []
        )
        has_script_hud = bool(getattr(self.script_engine, "draw_cmds", None))
        has_ghost_wheel = bool(getattr(getattr(self, "ghost_wheel", None), "active", False))
        has_guide_wheel = bool(getattr(getattr(self, "guide_wheel", None), "active", False))
        has_ft_graph = bool(getattr(self, "show_frametime_graph", False))
        has_voxel3d = bool(getattr(self, "show_voxel3d", False))
        sc = getattr(self, "scout_engine", None)
        has_scout_hud = bool(getattr(self, "scout_hud_enabled", False) and sc is not None and (sc.active or len(sc.nodes) > 0))
        if not self.visible and not rewinding and not self._has_open_windows and not active_osd and not has_script_hud and not has_ghost_wheel and not has_guide_wheel and not has_ft_graph and not has_voxel3d and not has_scout_hud:
            return

        self.ui.new_frame()
        if has_script_hud:
            self._render_script_hud()
        if has_ft_graph:
            self._render_frametime_graph(fps)
        if has_scout_hud:
            self._render_scout_graph(sc)

        if active_osd:
            y_off = (imgui.get_frame_height() + 14.0) if self.visible else 12.0
            imgui.set_next_window_pos((12.0, y_off), imgui.Cond_.always)
            imgui.set_next_window_bg_alpha(0.78)
            osd_flags = (
                imgui.WindowFlags_.no_decoration
                | imgui.WindowFlags_.always_auto_resize
                | imgui.WindowFlags_.no_saved_settings
                | imgui.WindowFlags_.no_focus_on_appearing
                | imgui.WindowFlags_.no_nav
                | imgui.WindowFlags_.no_inputs
            )
            if imgui.begin("##CoreOSDMessages", None, osd_flags):
                acc = self._theme_accent()
                imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + 560.0)
                for idx, (msg_txt, alpha) in enumerate(active_osd):
                    if idx > 0:
                        imgui.separator()
                    imgui.text_colored((acc[0], acc[1], acc[2], alpha), msg_txt)
                imgui.pop_text_wrap_pos()
            imgui.end()

        # Bottom-left rewind badge when rewinding without the main top menu open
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

        # 1. Top Strip Bar (toggled via Esc)
        if self.visible:
            self._render_main_menu_bar(current_rom_name, fps)
            self._render_bottom_status_bar(current_rom_name, fps)

        if getattr(self, "_show_core_downloader", False):
            imgui.set_next_window_size(imgui.ImVec2(760, 560), imgui.Cond_.first_use_ever)
            opened, self._show_core_downloader = imgui.begin("Libretro Core Downloader", True)
            if opened:
                if getattr(self, "_core_downloader_panel", None) is None:
                    from vyperdrive.core_downloader import CoreDownloaderPanel
                    self._core_downloader_panel = CoreDownloaderPanel()
                self._core_downloader_panel.draw()
            imgui.end()

        # 2. Floating Hardware Inspector Windows (stay open & live even when top bar closes)
        if not self._is_debug_core_supported():
            self.show_debugger_lite = False
            self.show_cpu_vdp = False
            self.show_gb_ppu_viewer = False
            self.show_mem_viewer = False
            self.show_coop_script = False
            self.show_vxor_window = False
            self.vxor_session.recording = False
            self.vxor_session.playing_live = False
            self.vxor_session.scrubbing = False
        if self.show_debugger_lite:
            self._render_debugger_lite_window()
        if self.show_ram_tools:
            self._render_ram_tools_window()
        if self.show_cpu_vdp:
            self._render_cpu_vdp_window()
        if self.show_gb_ppu_viewer:
            self._render_gb_ppu_window()
        if self.show_mem_viewer:
            self._render_memory_viewer_window()
        if self.show_py_console:
            self._render_python_console_window()
        if self.show_coop_script:
            self._render_coop_script_window()
        if self.show_vxor_window:
            self._render_vxor_window(self.core)
        if self.show_code_editor:
            self._render_code_editor_window()
        if self.show_shader_params:
            self._render_shader_params_window()
        _pend_vimg = getattr(self, "_pending_voxel_image", None)
        if _pend_vimg is not None:
            self._pending_voxel_image = None
            if _pend_vimg == "":
                self.voxel_image_path = None
                if getattr(self, "_voxel3d_renderer", None) is not None:
                    self._voxel3d_renderer.clear_image()
            else:
                if getattr(self, "_voxel3d_renderer", None) is None:
                    from vyperdrive.voxel3d_renderer import Voxel3DRenderer
                    self._voxel3d_renderer = Voxel3DRenderer()
                self._voxel3d_renderer.set_image_path(_pend_vimg)
                self.voxel_image_path = _pend_vimg
                self.show_voxel3d = True

        if self.show_voxel3d:
            if getattr(self, "_voxel3d_renderer", None) is None:
                from vyperdrive.voxel3d_renderer import Voxel3DRenderer
                self._voxel3d_renderer = Voxel3DRenderer()
            self.show_voxel3d = self._voxel3d_renderer.render_imgui_window(self.show_voxel3d)
        if self.show_core_options:
            self._render_core_options_window()
        if self.show_native_controls:
            self._render_native_controls_window()

        gw = getattr(self, "ghost_wheel", None)
        if gw is not None:
            imgui.set_current_context(self.ui.ctx)
            gw.render(
                is_recording=(self.ghost_status_txt == "REC GHOST"),
                is_playing=self.ghost_status_txt.startswith("GHOST "),
                accent_rgba=self._theme_accent(),
                menu_bar_open=bool(self.visible),
            )
        guide_w = getattr(self, "guide_wheel", None)
        if guide_w is not None:
            imgui.set_current_context(self.ui.ctx)
            guide_w.render(accent_rgba=self._theme_accent(), ui=self.ui)
        bar_h = (imgui.get_frame_height() + 4.0) if self.visible else 0.0
        self.ui._update_central_viewport_rect(status_bar_h=bar_h)
        self.ui.render()

    def _is_debug_core_supported(self) -> bool:
        if self.core is None:
            return False
        if bool(getattr(self.core, "hw_render_enabled", False)):
            return False
        name = " ".join(str(x) for x in (
            getattr(self.core, "core_name", ""),
            self.core_name or "",
            getattr(self.core, "core_path", ""),
        )).lower()
        blocked_3d = (
            "mupen", "parallel", "flycast", "pcsx", "mednafen_psx", "beetle_psx",
            "ppsspp", "dolphin", "lrps2", "swanstation", "azahar", "citra",
            "melonds", "desmume", "pcee", "xemu", "xbox", "kronos", "yabause",
            "beetle_saturn", "play!", "reicast", "n64", "3ds", "ps2", "psp",
            "dreamcast", "saturn", "gamecube", "wii", "psx", "nds",
        )
        if any(k in name for k in blocked_3d):
            return False
        supported = (
            "pyboy", "genesis", "picodrive", "blastem", "smsplus",
            "snes", "bsnes", "fceumm", "mesen", "nestopia", "quicknes",
        )
        return any(k in name for k in supported)

    def _render_main_menu_bar(self, current_rom_name: str, fps: float) -> None:
        if imgui.begin_main_menu_bar():
            # --- System Dropdown ---
            if imgui.begin_menu("System"):
                # remove this ==============================================
                if imgui.menu_item("Resume (Esc)", "", False, True)[0]:
                    self.visible = False
                    self.listening_for = None
                # ==========================================================

                pause_label = "Unpause Emulation" if self.paused else "Pause Emulation"
                if imgui.menu_item(pause_label, "Space", self.paused, True)[0]:
                    self.paused = not self.paused
                imgui.separator()
                if imgui.menu_item("Hard Reset", "", False, True)[0]:
                    self.on_reset()
                    self.visible = True
                if imgui.menu_item("Power Off", "", False, current_rom_name != "No ROM Loaded")[0]:
                    if self.on_power_off is not None:
                        self.on_power_off()
                imgui.separator()
                if imgui.menu_item("Quit", "", False, True)[0]:
                    self.on_quit()
                imgui.end_menu()

            # --- Core Options Dropdown ---
            if imgui.begin_menu("Core"):
                if imgui.begin_menu(f"Load Core ({(".dll" if sys.platform == "win32" else ".so")})"):
                    if imgui.button("Up (..)##CoreUp"):
                        if self.core_dir.parent != self.core_dir:
                            self.core_dir = self.core_dir.parent
                            self.refresh_core_list()
                    imgui.same_line()
                    if imgui.button("~/emu"):
                        user_cores = Path.home() / "emu"
                        if user_cores.is_dir():
                            self.core_dir = user_cores
                            self.refresh_core_list()
                    if sys.platform != "win32":
                        imgui.same_line()
                        if imgui.button("/usr/lib/libretro"):
                            sys_cores = Path("/usr/lib/libretro")
                            if sys_cores.is_dir():
                                self.core_dir = sys_cores
                                self.refresh_core_list()
                    else:
                        win_ra_cores = Path("C:/RetroArch-Win64/cores")
                        if win_ra_cores.is_dir():
                            imgui.same_line()
                            if imgui.button("RetroArch Cores"):
                                self.core_dir = win_ra_cores
                                self.refresh_core_list()
                    imgui.same_line()
                    if imgui.button("VyperDrive##CoreVD"):
                        vd_cores = _vd_data_dir() / "cores"
                        vd_cores.mkdir(parents=True, exist_ok=True)
                        self.core_dir = vd_cores
                        self.refresh_core_list()
                    imgui.same_line()
                    if imgui.button("Refresh##CoreRefresh"):
                        self.refresh_core_list()
                    imgui.same_line()
                    changed_h, self.show_hidden_dirs = imgui.checkbox(
                        "Hidden##CoreHidden", self.show_hidden_dirs
                    )
                    if changed_h:
                        self.refresh_core_list()

                    imgui.text_disabled(f"Folder: {self.core_dir}")
                    imgui.separator()

                    if not self.core_sub_dirs and not self.core_files:
                        imgui.text(f"No folders or {(".dll" if sys.platform == "win32" else ".so")} libretro cores here.")
                    else:
                        if imgui.begin_child(
                            "CoreMenuScroll", imgui.ImVec2(380.0, 260.0), imgui.ChildFlags_.borders
                        ):
                            for d in self.core_sub_dirs:
                                clicked, _ = imgui.selectable(
                                    "[DIR] " + d.name.encode("utf-8", "replace").decode("utf-8") + "/",
                                    False,
                                    imgui.SelectableFlags_.no_auto_close_popups.value,
                                )
                                if clicked:
                                    self.core_dir = d
                                    self.refresh_core_list()
                                    break
                            for c_path in self.core_files:
                                is_active = self.core_name.lower() in c_path.stem.lower()
                                clicked, _ = imgui.selectable(c_path.name.encode("utf-8", "replace").decode("utf-8"), is_active)
                                if clicked and self.on_load_core is not None:
                                    self.on_load_core(c_path)
                        imgui.end_child()
                    imgui.end_menu()

                self._render_bios_selector_section()
                if self.dynamic_option_choices and self.on_core_option_changed is not None:
                    imgui.separator()
                    self._render_core_options_contents(is_popup=True)
                imgui.separator()
                if imgui.button("Core Downloader...", imgui.ImVec2(-1.0, 0.0)):
                    self._show_core_downloader = True
                    imgui.close_current_popup()

            # these need to be auto-populated from the loaded CORE!

                # CPU Overclock Combo
                """imgui.text("68K CPU Overclock:")
                imgui.set_next_item_width(150.0)
                oc_idx = self.core_opts.OVERCLOCK_CHOICES.index(self.core_opts.overclock)
                changed, new_oc_idx = imgui.combo(
                    "##CoreOverclock", oc_idx, self.core_opts.OVERCLOCK_CHOICES
                    )
                if changed:
                    self.core_opts.overclock = self.core_opts.OVERCLOCK_CHOICES[new_oc_idx]
                    self.core_opts.save()
                    if self.on_core_option_changed:
                        self.on_core_option_changed(
                            "genesis_plus_gx_overclock", self.core_opts.overclock
                        )

                # Audio Filter Combo
                imgui.text("FM Audio Filter:")
                imgui.set_next_item_width(150.0)
                af_idx = self.core_opts.AUDIO_FILTER_CHOICES.index(self.core_opts.audio_filter)
                changed, new_af_idx = imgui.combo(
                    "##CoreAudioFilter", af_idx, self.core_opts.AUDIO_FILTER_CHOICES
                )
                if changed:
                    self.core_opts.audio_filter = self.core_opts.AUDIO_FILTER_CHOICES[new_af_idx]
                    self.core_opts.save()
                    if self.on_core_option_changed:
                        self.on_core_option_changed(
                            "genesis_plus_gx_audio_filter", self.core_opts.audio_filter
                        )

                # YM2612 Chip Model Combo
                imgui.text("YM2612 Synth Core:")
                imgui.set_next_item_width(150.0)
                ym_idx = self.core_opts.YM2612_CHOICES.index(self.core_opts.ym2612)
                changed, new_ym_idx = imgui.combo(
                    "##CoreYM2612", ym_idx, self.core_opts.YM2612_CHOICES
                )
                if changed:
                    self.core_opts.ym2612 = self.core_opts.YM2612_CHOICES[new_ym_idx]
                    self.core_opts.save()
                    if self.on_core_option_changed:
                        self.on_core_option_changed("genesis_plus_gx_ym2612", self.core_opts.ym2612)"""

                imgui.end_menu()

            # --- ROMs Dropdown ---
            if imgui.begin_menu("ROMs"):
                if imgui.button("Up (..)"):
                    if self.rom_dir.parent != self.rom_dir:
                        self.rom_dir = self.rom_dir.parent
                        self.refresh_rom_list()
                imgui.same_line()
                if imgui.button("CWD"):
                    if self.start_dir.is_dir():
                        self.rom_dir = self.start_dir
                        self.refresh_rom_list()
                imgui.same_line()
                if imgui.button("Home"):
                    if self.start_dir.is_dir():
                        self.rom_dir = Path.home()
                    self.refresh_rom_list()
                imgui.same_line()
                if imgui.button("Refresh"):
                    self.refresh_rom_list()
                imgui.same_line()
                changed_rh, self.show_hidden_dirs = imgui.checkbox(
                    "Hidden##RomHidden", self.show_hidden_dirs
                )
                if changed_rh:
                    self.refresh_rom_list()

                imgui.text_disabled(f"Folder: {self.rom_dir}")
                imgui.separator()

                if not self.sub_dirs and not self.rom_files:
                    imgui.text(
                        f"No folders or {', '.join(sorted(self.valid_extensions))} ROMs here."
                    )
                else:
                    if imgui.begin_child(
                        "RomMenuScroll", imgui.ImVec2(500.0, 500.0), imgui.ChildFlags_.borders
                    ):
                        for d in self.sub_dirs:
                            clicked, _ = imgui.selectable(
                                "[DIR] " + d.name.encode("utf-8", "replace").decode("utf-8") + "/",
                                False,
                                imgui.SelectableFlags_.no_auto_close_popups.value,
                            )
                            if clicked:
                                self.rom_dir = d
                                self.refresh_rom_list()
                                break
                        for rom_path in self.rom_files:
                            is_selected = self._hovered_rom == rom_path or (
                                self._hovered_rom is None and rom_path.name == current_rom_name
                            )
                            clicked, _ = imgui.selectable(
                                rom_path.name.encode("utf-8", "replace").decode("utf-8"),
                                is_selected,
                                imgui.SelectableFlags_.allow_double_click.value
                                | imgui.SelectableFlags_.no_auto_close_popups.value,
                            )
                            if clicked:
                                self._hovered_rom = rom_path
                            has_core = bool(self.core_name and self.core_name != "default")
                            if has_core and imgui.is_item_hovered() and imgui.is_mouse_double_clicked(0):
                                self.on_load_rom(rom_path)
                                imgui.close_current_popup()
                    imgui.end_child()
                    imgui.same_line()
                    if imgui.begin_child(
                        "RomArtPreview", imgui.ImVec2(500.0, 500.0), imgui.ChildFlags_.borders
                    ):
                        _, cat_dir = self._art_categories[self._art_category_idx]
                        next_label, _ = self._art_categories[
                            (self._art_category_idx + 1) % len(self._art_categories)
                        ]
                        if imgui.button(f"View: {next_label}"):
                            self._art_category_idx = (self._art_category_idx + 1) % len(
                                self._art_categories
                            )

                        preview_rom = self._hovered_rom or (
                            next((r for r in self.rom_files if r.name == current_rom_name), None)
                        )
                        if preview_rom is not None:
                            imgui.text_wrapped(preview_rom.stem)
                            imgui.separator()
                            btn_h = imgui.get_frame_height() + 6.0
                            footer_reserve = btn_h + imgui.get_style().item_spacing.y * 2.0
                            art_path = self.artwork.get_artwork_path(
                                self.core_name, preview_rom, category=cat_dir
                            )
                            tex_info = self.ui.load_image_texture(art_path) if art_path else None
                            if tex_info is not None:
                                tid, tw, th = tex_info
                                avail = imgui.get_content_region_avail()
                                img_avail_h = max(32.0, avail.y - footer_reserve)
                                scale = min(avail.x / max(1, tw), img_avail_h / max(1, th))
                                disp_w, disp_h = max(1.0, tw * scale), max(1.0, th * scale)
                                imgui.set_cursor_pos_x(
                                    imgui.get_cursor_pos_x() + (avail.x - disp_w) * 0.5
                                )
                                imgui.image(imgui.ImTextureRef(tid), imgui.ImVec2(disp_w, disp_h))
                            else:
                                imgui.text_disabled("No local art found.")
                                if imgui.is_item_hovered():
                                    imgui.set_tooltip(f"Place PNGs in {self.artwork.cache_dir}")
                            # Pin the Launch button at the bottom of the preview pane
                            avail_after = imgui.get_content_region_avail()
                            if avail_after.y > btn_h:
                                imgui.set_cursor_pos_y(
                                    imgui.get_cursor_pos_y() + avail_after.y - btn_h
                                )
                            has_core = bool(self.core_name and self.core_name != "default")
                            imgui.begin_disabled(not has_core)
                            if imgui.button("Launch Selected", imgui.ImVec2(-1.0, btn_h)):
                                self.on_load_rom(preview_rom)
                                imgui.close_current_popup()
                            imgui.end_disabled()
                            if not has_core and imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
                                imgui.set_tooltip(f"Load a libretro core first (Core -> Load Core ({(".dll" if sys.platform == "win32" else ".so")}))")
                        else:
                            imgui.text_disabled(
                                "Load a CORE first then click on ROM title to preview..."
                            )
                    imgui.end_child()
                imgui.end_menu()

            # --- Save States Dropdown ---
            if imgui.begin_menu("Save States"):
                imgui.text("Active Save Slot:")
                imgui.same_line()
                imgui.set_next_item_width(145.0)
                changed, new_slot = imgui.combo(
                    "##MenuStateSlot",
                    self.state_slot,
                    [f"Slot {i} (.ss{i})" for i in range(10)],
                )
                if changed:
                    self.state_slot = new_slot
                    self._state_status = ""
                if imgui.is_item_hovered():
                    wheel = imgui.get_io().mouse_wheel
                    if wheel != 0.0:
                        step = -1 if wheel > 0.0 else 1
                        self.state_slot = (self.state_slot + step) % 10
                        self._state_status = ""

                imgui.separator()
                if imgui.menu_item(f"Save State to Slot {self.state_slot}", "F5", False, True)[0]:
                    if self.on_save_state is not None:
                        self.on_save_state(self.state_slot)
                        self._state_status = (
                            f"Saved to Slot {self.state_slot} (.ss{self.state_slot})"
                        )

                if imgui.menu_item(f"Load State from Slot {self.state_slot}", "F8", False, True)[0]:
                    if self.on_load_state is not None:
                        ok = self.on_load_state(self.state_slot)
                        self._state_status = (
                            f"Loaded Slot {self.state_slot} (.ss{self.state_slot})"
                            if ok
                            else f"Slot {self.state_slot} (.ss{self.state_slot}) is empty!"
                        )

                if self._state_status:
                    imgui.separator()
                    imgui.text_colored((0.4, 0.9, 0.5, 1.0), self._state_status)

                tp = self.get_state_thumb_path(self.state_slot) if self.get_state_thumb_path else None
                if tp is not None and tp.is_file():
                    imgui.separator()
                    box_w = max(240.0, imgui.get_content_region_avail().x)
                    imgui.push_style_var(imgui.StyleVar_.window_padding, imgui.ImVec2(0.0, 0.0))
                    if imgui.begin_child("SaveStateThumbBox", imgui.ImVec2(box_w, 200.0), imgui.ChildFlags_.borders):
                        tex_info = self.ui.load_image_texture(tp)
                        if tex_info is not None:
                            tid, tw, th = tex_info
                            avail = imgui.get_content_region_avail()
                            imgui.image(imgui.ImTextureRef(tid), imgui.ImVec2(max(1.0, avail.x), max(1.0, avail.y)))
                            if imgui.is_item_hovered():
                                imgui.set_tooltip(f"Double-click to load Slot {self.state_slot} (.ss{self.state_slot})")
                                if imgui.is_mouse_double_clicked(0) and self.on_load_state is not None:
                                    ok = self.on_load_state(self.state_slot)
                                    self._state_status = (
                                        f"Loaded Slot {self.state_slot} (.ss{self.state_slot})"
                                        if ok
                                        else f"Failed to load Slot {self.state_slot} (.ss{self.state_slot})"
                                    )
                                    if ok:
                                        imgui.close_current_popup()
                    imgui.end_child()
                    imgui.pop_style_var()
                imgui.end_menu()

            # --- Controls Dropdown ---
            if imgui.begin_menu("Controls"):
                if getattr(self.core, "is_native_vyper", False):
                    imgui.text_colored(self._theme_accent(), f"Native SDL2 Profile: {self._display_core_name()}")
                    imgui.text_disabled("Libretro RetroPad layer is disabled for this core.")
                    if imgui.button("Open Native Controller & Visualizer...", imgui.ImVec2(-1.0, 0.0)):
                        self.show_native_controls = True
                        imgui.close_current_popup()
                    imgui.end_menu()
                else:
                    imgui.text("Player Port:")
                    imgui.same_line()
                    if imgui.radio_button("Port 1 (P1)", self.active_port == 0):
                        self.active_port = 0
                        self.listening_for = None
                    imgui.same_line()
                    if imgui.radio_button("Port 2 (P2)", self.active_port == 1):
                        self.active_port = 1
                        self.listening_for = None
                    imgui.separator()

                    rows = self.get_control_mapping_rows()
                    if self.listening_for is not None:
                        mode, target_retro_id = self.listening_for
                        btn_label = self.core_descriptors.get(
                            (self.active_port, target_retro_id),
                            RETROPAD_NAMES.get(target_retro_id, str(target_retro_id)),
                        )
                        dev_label = "Controller button" if mode == "pad" else "Keyboard key"
                        imgui.text_colored(
                            (1.0, 0.85, 0.2, 1.0),
                            f"Press any {dev_label} for [{btn_label}] (Del to unbind, Esc to cancel)...",
                        )
                    else:
                        imgui.text(f"Profile: {self._display_core_name()} — click a cell to rebind:")

                    imgui.separator()
                    table_flags = imgui.TableFlags_.borders_inner_h | imgui.TableFlags_.row_bg
                    if imgui.begin_table("BindMenuTable", 4, table_flags):
                        imgui.table_setup_column("Core Action")
                        imgui.table_setup_column("RetroPad")
                        imgui.table_setup_column("Controller")
                        imgui.table_setup_column("Keyboard")
                        imgui.table_headers_row()

                        for retro_id, action_label, rp_name, key_txt, pad_txt in rows:
                            imgui.table_next_row()

                            imgui.table_next_column()
                            imgui.text_unformatted(action_label)

                            imgui.table_next_column()
                            imgui.text_disabled(rp_name)

                            imgui.table_next_column()
                            wait_pad = self.listening_for == ("pad", retro_id)
                            p_label = "Press button...##p" if wait_pad else f"{pad_txt}##pad_{retro_id}"
                            if imgui.button(p_label, (135.0, 0.0)):
                                self.listening_for = ("pad", retro_id)

                            imgui.table_next_column()
                            wait_key = self.listening_for == ("key", retro_id)
                            k_label = "Press key...##k" if wait_key else f"{key_txt}##key_{retro_id}"
                            if imgui.button(k_label, (115.0, 0.0)):
                                self.listening_for = ("key", retro_id)

                        imgui.end_table()

                    imgui.separator()
                    if imgui.button("Reset to Defaults"):
                        self.bindings = ControlBindings()
                        self.bindings.save(self._bindings_path_for(self.core_name, self.active_port))
                        self.listening_for = None
                    imgui.end_menu()

            # --- Video Dropdown ---
            self.ui.font_mgr.draw_menu()
            if imgui.begin_menu("Video"):
                is_fs = bool(
                    sdl2.SDL_GetWindowFlags(self.ui.window) & sdl2.SDL_WINDOW_FULLSCREEN_DESKTOP
                )
                if imgui.menu_item("Fullscreen", "F11 / Alt+Enter", is_fs, True)[0]:
                    if self.on_toggle_fullscreen is not None:
                        self.on_toggle_fullscreen()
                imgui.separator()
                active_shader = self.video.shader_path.name if self.video.shader_path else "None"
                if imgui.begin_menu(f"Shaders ({active_shader})###ShadersMenu"):
                    if imgui.button("Up (..)##ShaderUp"):
                        if self.video.shader_dir.parent != self.video.shader_dir:
                            self.video.shader_dir = self.video.shader_dir.parent
                            self.video.save()
                            self.refresh_shader_list()
                    imgui.same_line()
                    if imgui.button("Default##ShaderDef"):
                        def_dir = _vd_data_dir() / "shaders"
                        if def_dir.is_dir():
                            self.video.shader_dir = def_dir
                            self.video.save()
                            self.refresh_shader_list()
                    imgui.same_line()
                    if imgui.button("Home##ShaderHome"):
                        self.video.shader_dir = Path.home()
                        self.video.save()
                        self.refresh_shader_list()
                    imgui.same_line()
                    if imgui.button("Refresh##ShaderRefresh"):
                        self.refresh_shader_list()
                    imgui.same_line()
                    changed_sh, self.show_hidden_dirs = imgui.checkbox(
                        "Hidden##ShaderHidden", self.show_hidden_dirs
                    )
                    if changed_sh:
                        self.refresh_shader_list()

                    # Editable directory input so any folder path can be entered
                    imgui.set_next_item_width(310.0)
                    enter_dir, self._shader_dir_input = imgui.input_text(
                        "##ShaderDirInput",
                        self._shader_dir_input,
                        imgui.InputTextFlags_.enter_returns_true,
                    )
                    imgui.same_line()
                    if imgui.button("Go##ShaderGo") or enter_dir:
                        cand = Path(self._shader_dir_input).expanduser()
                        if cand.is_dir():
                            self.video.shader_dir = cand.resolve()
                            self.video.save()
                            self.refresh_shader_list()

                    imgui.separator()

                    clicked_none, _ = imgui.selectable(
                        "None (Disable Shader)",
                        self.video.shader_path is None,
                        imgui.SelectableFlags_.no_auto_close_popups.value,
                    )
                    if clicked_none:
                        self.video.shader_path = None
                        self.video.save()
                        if self.on_shader_changed is not None:
                            self.on_shader_changed(None)

                    imgui.separator()

                    if not self.shader_sub_dirs and not self.shader_files:
                        imgui.text_disabled("No folders or .glsl / .glslp shaders here.")
                    else:
                        if imgui.begin_child(
                            "ShaderMenuScroll",
                            imgui.ImVec2(380.0, 280.0),
                            imgui.ChildFlags_.borders,
                        ):
                            for d in self.shader_sub_dirs:
                                clicked, _ = imgui.selectable(
                                    "[DIR] " + d.name.encode("utf-8", "replace").decode("utf-8") + "/",
                                    False,
                                    imgui.SelectableFlags_.no_auto_close_popups.value,
                                )
                                if clicked:
                                    self.video.shader_dir = d
                                    self.video.save()
                                    self.refresh_shader_list()
                                    break
                            for s_path in self.shader_files:
                                is_active = self.video.shader_path == s_path
                                clicked, _ = imgui.selectable(
                                    s_path.name.encode("utf-8", "replace").decode("utf-8"),
                                    is_active,
                                    imgui.SelectableFlags_.no_auto_close_popups.value,
                                )
                                if clicked:
                                    self.video.shader_path = s_path
                                    self.video.save()
                                    if self.on_shader_changed is not None:
                                        self.on_shader_changed(s_path)
                        imgui.end_child()
                    imgui.end_menu()

                sh_params = (
                    self.get_shader_parameters()
                    if (self.video.shader_path is not None and self.get_shader_parameters is not None)
                    else []
                )
                if imgui.begin_menu(f"Shader Parameters ({len(sh_params)})###ShaderParamsMenu", bool(sh_params)):
                    self._render_shader_params_contents(sh_params, is_popup=True)
                    imgui.end_menu()

                imgui.separator()

                changed, self.video.scanlines = imgui.menu_item(
                    "CRT Scanlines", "", self.video.scanlines, True
                )
                if changed:
                    self.video.save()
                if self.video.scanlines:
                    imgui.set_next_item_width(150.0)
                    changed, self.video.scanline_alpha = imgui.slider_int(
                        "Scanline Alpha", self.video.scanline_alpha, 16, 220
                    )
                    if changed:
                        self.video.save()
                changed, self.video.linear_filter = imgui.menu_item(
                    "Linear Texture Filter", "", self.video.linear_filter, True
                )
                if changed:
                    self.video.save()
                imgui.separator()
                imgui.set_next_item_width(150.0)
                changed, self.video.gamma = imgui.slider_float(
                    "Gamma", self.video.gamma, 0.40, 1.60, "%.2f"
                )
                if changed:
                    self.video.save()
                imgui.set_next_item_width(150.0)
                changed, self.video.brightness = imgui.slider_float(
                    "Brightness", self.video.brightness, -0.25, 0.25, "%.2f"
                )
                if changed:
                    self.video.save()
                if imgui.button("Reset Gamma/Brightness"):
                    self.video.gamma = 1.0
                    self.video.brightness = 0.0
                    self.video.save()
                imgui.separator()
                changed, self.video.radv_gpl = imgui.menu_item(
                    "AMD GPU: Fast Vulkan Shader Link (RADV GPL)", "", self.video.radv_gpl, True
                )
                if imgui.is_item_hovered():
                    imgui.set_tooltip(
                        "AMD GPUs only (Mesa RADV driver). Sets RADV_PERFTEST=gpl\n"
                        "to reduce Vulkan shader compilation stutter (requires restart)."
                    )
                if changed:
                    self.video.save()
                imgui.end_menu()

            # --- Network (Xbox System Link & VyperSync EOS P2P) Dropdown ---
            if imgui.begin_menu("Network"):
                imgui.text_colored(self._theme_accent(), "Xbox System Link (UDP Tunnel)")

                imgui.set_next_item_width(210.0)
                ch_loc, val_loc = imgui.input_text("Local Bind", self.net_settings.udp_local)
                if ch_loc:
                    self.net_settings.udp_local = val_loc
                    self.net_settings.save()
                if imgui.is_item_hovered():
                    imgui.set_tooltip("Writes bind_addr (ip:port) to system/xemu/net.cfg before core boot.")

                imgui.set_next_item_width(210.0)
                ch_rem, val_rem = imgui.input_text("Remote Peer", self.net_settings.udp_remote)
                if ch_rem:
                    self.net_settings.udp_remote = val_rem
                    self.net_settings.save()
                if imgui.is_item_hovered():
                    imgui.set_tooltip("Writes remote_addr (ip:port) to system/xemu/net.cfg before core boot.")

                imgui.set_next_item_width(210.0)
                ch_sys, val_sys = imgui.input_text_with_hint(
                    "System Dir", "Default (~/.local/share/vyperdrive/system)", self.net_settings.system_dir_override
                )
                if ch_sys:
                    self.net_settings.system_dir_override = val_sys
                    self.net_settings.save()
                if imgui.is_item_hovered():
                    imgui.set_tooltip("Sets VYPERDRIVE_SYSTEM_DIR so multiple instances do not share xbox_hdd.qcow2 locks.")

                if imgui.button("Preset: P1 (9999 -> 9998)"):
                    self.net_settings.udp_local = "127.0.0.1:9999"
                    self.net_settings.udp_remote = "127.0.0.1:9998"
                    self.net_settings.save()
                    self._net_status_msg = "Saved P1 local UDP preset (9999 -> 9998)"
                imgui.same_line()
                if imgui.button("Preset: P2 (9998 -> 9999)"):
                    self.net_settings.udp_local = "127.0.0.1:9998"
                    self.net_settings.udp_remote = "127.0.0.1:9999"
                    self.net_settings.save()
                    self._net_status_msg = "Saved P2 local UDP preset (9998 -> 9999)"

                if imgui.button("Preset: xemu US-East Hub (9938)"):
                    self.net_settings.udp_local = "0.0.0.0:9938"
                    self.net_settings.udp_remote = "us-east-1.lan.xemu.app:9938"
                    self.net_settings.save()
                    self._net_status_msg = "Saved xemu US-East preset (auto-resolves IP on boot)"
                imgui.same_line()
                if imgui.button("Preset: XLink Kai (1337)"):
                    self.net_settings.udp_local = "0.0.0.0:9999"
                    self.net_settings.udp_remote = "127.0.0.1:1337"
                    self.net_settings.save()
                    self._net_status_msg = "Saved XLink Kai preset"

                if self.on_launch_p2_instance is not None:
                    if imgui.button("Launch 2nd Instance (Isolated P2 Link)"):
                        self._net_status_msg = self.on_launch_p2_instance()
                    if imgui.is_item_hovered():
                        imgui.set_tooltip(
                            "Clones BIOS/HDD into ~/.local/share/vyperdrive/system_p2 with a unique MAC address\n"
                            "and spawns a second VyperDrive window bound to 127.0.0.1:9998 <-> 127.0.0.1:9999."
                        )

                if self._net_status_msg:
                    imgui.text_colored((0.4, 0.95, 0.55, 1.0), self._net_status_msg)
                imgui.text_disabled("Tip: Set Core -> xemu_network_backend = udp, then reboot ROM.")
                imgui.separator()

                if self.net_host is None:
                    imgui.text_disabled("VyperSync EOS P2P: NetplayHost not attached.")
                else:
                    stats = self.net_host.stats
                    local_puid = stats.get("local_puid", "")

                    imgui.text("Host PUID (Share with Guest):")
                    if local_puid:
                        short_puid = f"{local_puid[:10]}...{local_puid[-8:]}"
                        imgui.text_colored(self._theme_accent(), short_puid)
                        if imgui.is_item_hovered():
                            imgui.set_tooltip(local_puid)

                        imgui.same_line()
                        if imgui.button("Copy PUID"):
                            sdl2.SDL_SetClipboardText(local_puid.encode("utf-8"))
                            self._puid_copied_until = time.monotonic() + 2.0

                        if time.monotonic() < self._puid_copied_until:
                            imgui.same_line()
                            imgui.text_colored((0.4, 0.95, 0.55, 1.0), "Copied!")
                    else:
                        imgui.text_colored(
                            (1.0, 0.8, 0.25, 1.0), "Logging into Epic Online Services..."
                        )

                    imgui.separator()

                    # Live TURN Relay Test Toggle
                    changed, new_force = imgui.checkbox(
                        "Force Epic TURN Relays (Test)", self.net_host.force_relays
                    )
                    if changed:
                        self.net_host.force_relays = new_force
                    if imgui.is_item_hovered():
                        imgui.set_tooltip(
                            "Forces all P2P packets through Epic's TURN relay servers\n"
                            "instead of direct LAN/UDP (for same-machine & NAT testing)."
                        )

                    imgui.separator()

                    # Live Session Telemetry
                    if stats.get("connected"):
                        guest_name = stats.get("client_name") or "Player 2"
                        imgui.text_colored(
                            (0.4, 0.95, 0.55, 1.0), f"Status: Connected ({guest_name})"
                        )
                        imgui.text(
                            f"Stream Out: {stats.get('kbps_out', 0.0):.1f} kbps  |  "
                            f"Codec: {stats.get('codec', 'N/A')}"
                        )
                        imgui.text_disabled(f"Last Frame: {stats.get('last_pkt_bytes', 0)} bytes")
                    else:
                        imgui.text_disabled("Status: Waiting for Guest...")

                imgui.end_menu()

            # --- Debug Dropdown ---
            if imgui.begin_menu("Debug"):
                is_gb_menu = self.core is not None and "pyboy" in getattr(self.core, "core_name", "").lower()
                dbg_ok = self._is_debug_core_supported()
                gb_ok = dbg_ok and is_gb_menu
                dis_tip = "Disabled for 3D / unsupported cores."

                clicked, val = imgui.menu_item(
                    "VyperHost Debugger", "", self.show_debugger_lite if dbg_ok else False, dbg_ok
                )
                if clicked and dbg_ok:
                    self.show_debugger_lite = val
                elif not dbg_ok and imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
                    imgui.set_tooltip(dis_tip)

                clicked, val = imgui.menu_item(
                    "RAM Watch & Scanner", "", self.show_ram_tools if dbg_ok else False, dbg_ok
                )
                if clicked and dbg_ok:
                    self.show_ram_tools = val
                elif not dbg_ok and imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
                    imgui.set_tooltip(dis_tip)

                clicked, val = imgui.menu_item(
                    "CPU / PPU & Palette Inspector" if is_gb_menu else "CPU / VDP & CRAM Inspector",
                    "",
                    self.show_cpu_vdp if dbg_ok else False,
                    dbg_ok,
                )
                if clicked and dbg_ok:
                    self.show_cpu_vdp = val
                elif not dbg_ok and imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
                    imgui.set_tooltip(dis_tip)

                clicked, val = imgui.menu_item(
                    "Memory Hex Viewer", "", self.show_mem_viewer if dbg_ok else False, dbg_ok
                )
                if clicked and dbg_ok:
                    self.show_mem_viewer = val
                elif not dbg_ok and imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
                    imgui.set_tooltip(dis_tip)

                clicked, val = imgui.menu_item(
                    "Game Boy PPU / OAM & Tilemap Viewer",
                    "",
                    self.show_gb_ppu_viewer if gb_ok else False,
                    gb_ok,
                )
                if clicked and gb_ok:
                    self.show_gb_ppu_viewer = val
                elif not gb_ok and imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
                    imgui.set_tooltip("Requires a PyBoy (Game Boy / GBC) core." if dbg_ok else dis_tip)

                _, self.show_py_console = imgui.menu_item(
                    "IPython Environment Console", "", self.show_py_console, True
                )

                clicked, val = imgui.menu_item(
                    "Co-Op / Live Script Injector", "", self.show_coop_script if dbg_ok else False, dbg_ok
                )
                if clicked and dbg_ok:
                    self.show_coop_script = val
                elif not dbg_ok and imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
                    imgui.set_tooltip(dis_tip)

                clicked, val = imgui.menu_item(
                    "Time-Travel Replay (.vxor)",
                    "",
                    self.show_vxor_window if dbg_ok else False,
                    dbg_ok,
                )
                if clicked and dbg_ok:
                    self.show_vxor_window = val
                elif not dbg_ok and imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
                    imgui.set_tooltip(dis_tip)
                _, self.show_code_editor = imgui.menu_item(
                    "Code / Shader Editor", "", self.show_code_editor, True
                )
                _, self.show_frametime_graph = imgui.menu_item(
                    "Frametime Graph", "", self.show_frametime_graph, True
                )
                _, self.show_voxel3d = imgui.menu_item(
                    "3D Voxel Engine", "", self.show_voxel3d, True
                )
                if imgui.menu_item("Voxelize Image...", "", False, not self._voxel_dialog_open)[0]:
                    self._open_voxel_image_dialog()
                if self.voxel_image_path:
                    if imgui.menu_item("Clear Voxel Image", "", False, True)[0]:
                        self._pending_voxel_image = ""
                _, self.wram_rumble = imgui.menu_item(
                    "WRAM Damage Rumble (2D Cores)", "", self.wram_rumble, True
                )
                imgui.separator()
                if imgui.begin_menu("Living Attract / Scout"):
                    _, self.scout_hud_enabled = imgui.checkbox("Enable Live Mini-Map / Sit", self.scout_hud_enabled)
                    if self.scout_hud_enabled:
                        _, self.scout_visual_tiles = imgui.checkbox("Stitched Stage Sprites & BG", self.scout_visual_tiles)
                        _, self.scout_sotn_blocks = imgui.checkbox("SotN-Style Grid Blocks", self.scout_sotn_blocks)
                        _, self.scout_active_room_only = imgui.checkbox("Active-Room Focus Only", self.scout_active_room_only)
                    _, self.scout_idle_sec = imgui.slider_float("Idle Trigger (sec)", self.scout_idle_sec, 3.0, 45.0, "%.0fs")
                    sc = getattr(self, "scout_engine", None)
                    if sc is not None:
                        imgui.text_disabled(f"State: {sc.mode_label or 'STANDBY'} | Nodes: {len(sc.nodes)} | Edges: {len(sc.edges)}")
                        imgui.text_disabled(f"Diag: {getattr(sc, '_dbg', 'no-tick')}")
                        if imgui.menu_item("Clear Explored Graph", "", False, True)[0]:
                            sc.clear_all()
                    imgui.end_menu()
                if imgui.begin_menu("Ghost Replay (Shadow Core)"):
                    is_rec = self.ghost_status_txt == "REC GHOST"
                    is_play = self.ghost_status_txt.startswith("GHOST ")
                    if not is_rec:
                        if imgui.menu_item("Record Ghost Run", "", False, True)[0]:
                            cb = getattr(self, "on_ghost_record_start", None)
                            if callable(cb):
                                cb()
                    else:
                        if imgui.menu_item("Stop & Save Ghost", "", False, True)[0]:
                            cb = getattr(self, "on_ghost_record_stop", None)
                            if callable(cb):
                                cb()
                    if imgui.menu_item("Play Ghost Overlay", "", False, not is_rec)[0]:
                        cb = getattr(self, "on_ghost_play", None)
                        if callable(cb):
                            cb()
                    if is_play:
                        if imgui.menu_item("Stop Ghost Overlay", "", False, True)[0]:
                            cb = getattr(self, "on_ghost_stop", None)
                            if callable(cb):
                                cb()
                    imgui.separator()
                    imgui.text_colored(self._theme_accent(), "CV Detection Tuning:")
                    gt = self.ghost_tune
                    changed_any = False

                    imgui.set_next_item_width(170.0)
                    ch, gt.opacity = imgui.slider_float("Ghost Opacity", gt.opacity, 0.15, 1.0, "%.2f")
                    if ch:
                        self.ghost_opacity = gt.opacity
                        changed_any = True

                    imgui.set_next_item_width(170.0)
                    ch, gt.bubble_radius_px = imgui.slider_int("Visibility Bubble (px)", gt.bubble_radius_px, 24, 180)
                    if imgui.is_item_hovered():
                        imgui.set_tooltip("Radius around ghost player (28-44px = player only; 100+ = whip/enemies).")
                    changed_any |= ch

                    imgui.set_next_item_width(170.0)
                    ch, gt.min_match_score = imgui.slider_float("Room Match Conf.", gt.min_match_score, 0.40, 0.95, "%.2f")
                    if imgui.is_item_hovered():
                        imgui.set_tooltip("Lower = show ghost through rain/parallax; Higher = stricter room overlap.")
                    changed_any |= ch

                    imgui.set_next_item_width(170.0)
                    ch, gt.diff_thresh = imgui.slider_int("Sprite Sensitivity", gt.diff_thresh, 15, 150)
                    if imgui.is_item_hovered():
                        imgui.set_tooltip("Lower = detect faint sprites on bright backgrounds; Higher = ignore background shimmer.")
                    changed_any |= ch

                    imgui.set_next_item_width(170.0)
                    hud_pct_100 = int(round(gt.hud_top_pct * 100.0))
                    ch, new_hud = imgui.slider_int("Top HUD Mask (%)", hud_pct_100, 0, 30, "%d%%")
                    if ch:
                        gt.hud_top_pct = new_hud / 100.0
                        changed_any = True

                    imgui.set_next_item_width(170.0)
                    ch, gt.max_sprite_area = imgui.slider_int("Max Sprite Size (px)", gt.max_sprite_area, 500, 12000)
                    changed_any |= ch

                    ch, gt.median_denoise = imgui.checkbox("Rain / Dither Denoise", gt.median_denoise)
                    changed_any |= ch
                    if imgui.button("Reset CV Defaults"):
                        self.ghost_tune = GhostTuneSettings()
                        self.ghost_opacity = self.ghost_tune.opacity
                        changed_any = True
                    imgui.separator()
                    ch, gt.sprite_lock_mode = imgui.checkbox("Absolute Sprite Lock (Sprite-Only Mode)", gt.sprite_lock_mode)
                    if imgui.is_item_hovered():
                        imgui.set_tooltip("Disables background/window layers on supported 2D cores so only sprites render (eliminates CV alignment noise).")
                    changed_any |= ch


                    if changed_any:
                        self.ghost_tune.save()

                    imgui.separator()
                    imgui.text_disabled("Saved Ghosts (Core Directory):")
                    if imgui.is_window_appearing() or imgui.small_button("Refresh Ghosts"):
                        self._ghost_files_cache = None
                    if getattr(self, "_ghost_files_cache", None) is None:
                        g_dir = getattr(self, "ghost_recordings_dir", None)
                        if g_dir is not None and Path(g_dir).is_dir():
                            self._ghost_files_cache = sorted(Path(g_dir).glob("*.ghost"), key=lambda p: p.name.lower())
                        else:
                            self._ghost_files_cache = []
                    g_files = getattr(self, "_ghost_files_cache", [])
                    loaded_g = getattr(self, "ghost_loaded_name", "")
                    if not g_files:
                        imgui.text_disabled("  (No .ghost files found)")
                    else:
                        for gf in g_files:
                            is_sel = (gf.name == loaded_g)
                            lbl = f"{gf.name} [Loaded]" if is_sel else gf.name
                            if imgui.menu_item(lbl, "", is_sel)[0]:
                                self.ghost_loaded_name = gf.name
                                cb_load = getattr(self, "on_ghost_load_file", None)
                                if cb_load:
                                    cb_load(gf)

                    if self.ghost_status_txt:
                        imgui.separator()
                        imgui.text_colored(self._theme_accent(), f"Status: {self.ghost_status_txt}")
                    imgui.end_menu()
                imgui.end_menu()

            # --- Theme & Sprites Dropdown ---
            if imgui.begin_menu("Theme"):
                for preset_name in THEME_PRESETS:
                    is_sel = self.theme.preset == preset_name
                    clicked, _ = imgui.menu_item(preset_name, "", is_sel, True)
                    if clicked:
                        self.theme.preset = preset_name
                        self.theme.save()
                        self.apply_theme()

                imgui.separator()
                imgui.set_next_item_width(160.0)
                ch_r, new_r = imgui.slider_float("Corner Rounding", self.theme.rounding, 0.0, 10.0, "%.0f px")
                if ch_r:
                    self.theme.rounding = new_r
                    self.theme.save()
                    self.apply_theme()

                ch_b, new_b = imgui.checkbox("Widget Borders", self.theme.border_size > 0.0)
                if ch_b:
                    self.theme.border_size = 1.0 if new_b else 0.0
                    self.theme.save()
                    self.apply_theme()

                ch_f, new_f = imgui.checkbox("PSX Doom Fire", self.theme.doom_fire)
                if ch_f:
                    self.theme.doom_fire = new_f
                    self.theme.save()

                imgui.separator()
                imgui.text_colored(self._theme_accent(), "Button Sprite Sheet")
                cur_sp = self.theme.button_sprite_path.name if self.theme.button_sprite_path else "None (Styled ImGui)"
                imgui.text_disabled(f"Active: {cur_sp}")

                sprites_dir = _vd_data_dir() / "themes"
                sprites_dir.mkdir(parents=True, exist_ok=True)
                pngs = sorted(sprites_dir.glob("*.png"))
                if pngs:
                    for png in pngs:
                        clicked, _ = imgui.selectable(
                            png.name,
                            self.theme.button_sprite_path == png,
                            imgui.SelectableFlags_.no_auto_close_popups.value,
                        )
                        if clicked:
                            self.theme.button_sprite_path = png
                            self.theme.save()
                else:
                    imgui.text_disabled(f"Drop 3-row button PNGs in:\n{sprites_dir}")

                if self.theme.button_sprite_path is not None:
                    imgui.set_next_item_width(140.0)
                    ch_s, new_s = imgui.slider_int("9-Slice Corner (px)", self.theme.sprite_slice_px, 2, 24)
                    if ch_s:
                        self.theme.sprite_slice_px = new_s
                        self.theme.save()
                    ch_px, new_px = imgui.checkbox("Crisp Pixel Art (Nearest)", self.theme.pixel_art_sprites)
                    if ch_px:
                        self.theme.pixel_art_sprites = new_px
                        self.theme.save()
                    if imgui.button("Clear Sprite Sheet"):
                        self.theme.button_sprite_path = None
                        self.theme.save()

                imgui.end_menu()

            # --- Right-aligned ROM Name & Live FPS ---
            ms_top = f"{(1000.0 / fps):.1f} ms" if fps > 0.1 else "-- ms"
            status_txt = f"{current_rom_name}  |  {fps:.0f} FPS ({ms_top})"
            text_w = imgui.calc_text_size(status_txt).x
            avail_x = imgui.get_content_region_avail().x
            if avail_x > text_w + 12.0:
                imgui.set_cursor_pos_x(imgui.get_cursor_pos_x() + avail_x - text_w - 8.0)
            imgui.text_colored(self._theme_accent(), status_txt)
            imgui.end_main_menu_bar()

    # -------------------------------------------------------------------------
    # Floating Window 1: CPU / VDP & CRAM Inspector
    # -------------------------------------------------------------------------
    def _read_m68k_regs(self) -> dict[str, int] | None:
        cpu = self.hw.get("cpu")
        if cpu is None:
            return None
        regs: dict[str, int] = {}
        try:
            # machine68k.CPU (Musashi binding used by VyperDrive)
            if hasattr(cpu, "r_pc") and callable(cpu.r_pc):
                import machine68k

                d_regs = [
                    machine68k.Register.D0,
                    machine68k.Register.D1,
                    machine68k.Register.D2,
                    machine68k.Register.D3,
                    machine68k.Register.D4,
                    machine68k.Register.D5,
                    machine68k.Register.D6,
                    machine68k.Register.D7,
                ]
                a_regs = [
                    machine68k.Register.A0,
                    machine68k.Register.A1,
                    machine68k.Register.A2,
                    machine68k.Register.A3,
                    machine68k.Register.A4,
                    machine68k.Register.A5,
                    machine68k.Register.A6,
                    machine68k.Register.A7,
                ]
                for i in range(8):
                    regs[f"D{i}"] = int(cpu.r_reg(d_regs[i])) & 0xFFFFFFFF
                    regs[f"A{i}"] = int(cpu.r_reg(a_regs[i])) & 0xFFFFFFFF
                regs["PC"] = int(cpu.r_pc()) & 0xFFFFFF
                regs["SR"] = int(cpu.r_sr()) & 0xFFFF
                regs["USP"] = int(cpu.r_usp()) & 0xFFFFFFFF
                regs["ISP"] = int(cpu.r_isp()) & 0xFFFFFFFF
                return regs

            # Fallback for SMS Z80 CPU when running in SMS mode
            if hasattr(cpu, "pc") and hasattr(cpu, "af"):
                for attr in ("pc", "sp", "af", "bc", "de", "hl"):
                    if hasattr(cpu, attr):
                        regs[attr.upper()] = int(getattr(cpu, attr)) & 0xFFFF
                return regs
        except Exception:
            pass
        return regs if regs else None

    def _read_z80_regs(self) -> dict[str, int] | None:
        z80 = self.hw.get("z80")
        bus = self.hw.get("bus")
        if z80 is None and bus is None:
            return None
        regs: dict[str, int] = {}
        # GenesisSoundSystem wraps the Z80 core at z80.cpu
        zcpu = getattr(z80, "cpu", z80)
        if zcpu is not None:
            for attr in ("pc", "sp", "af", "bc", "de", "hl", "ix", "iy"):
                if hasattr(zcpu, attr):
                    regs[attr.upper()] = int(getattr(zcpu, attr)) & 0xFFFF
                elif hasattr(zcpu, attr.upper()):
                    regs[attr.upper()] = int(getattr(zcpu, attr.upper())) & 0xFFFF
        for src in (z80, zcpu, bus):
            if src is None:
                continue
            for bank_attr in ("bank_reg", "bank", "z80_bank", "bank_addr", "rom_bank"):
                if hasattr(src, bank_attr):
                    regs["BANK"] = int(getattr(src, bank_attr)) & 0xFFFFFF
                    break
            for req_attr in ("bus_req", "z80_bus_req", "busreq", "bus_requested"):
                if hasattr(src, req_attr):
                    regs["BUSREQ"] = int(bool(getattr(src, req_attr)))
                    break
        return regs if regs else None

    def _read_vdp_regs(self) -> list[int] | None:
        vdp = self.hw.get("vdp")
        if vdp is None:
            return None
        regs_obj = getattr(vdp, "regs", None)
        if regs_obj is not None:
            raw = getattr(regs_obj, "_regs", regs_obj)
            try:
                return [int(x) & 0xFF for x in list(raw)[:24]]
            except Exception:
                pass
        return None

    def _read_cram_words(self) -> list[int] | None:
        vdp = self.hw.get("vdp")
        if vdp is None:
            return None
        cram_obj = getattr(vdp, "cram", None)
        if cram_obj is None:
            return None
        raw = getattr(cram_obj, "buf", cram_obj)
        try:
            if isinstance(raw, (bytes, bytearray, memoryview)):
                b = bytes(raw)
                count = min(64, len(b) // 2)
                return [(b[i * 2] << 8) | b[i * 2 + 1] for i in range(count)]
            if hasattr(raw, "dtype") and raw.dtype == np.uint16:
                return [int(x) & 0x0EEE for x in raw.flatten()[:64]]
            if hasattr(raw, "tobytes"):
                b = raw.tobytes()
                count = min(64, len(b) // 2)
                return [(b[i * 2] << 8) | b[i * 2 + 1] for i in range(count)]
            items = list(raw)
            if len(items) >= 128:
                return [
                    ((int(items[i * 2]) & 0xFF) << 8) | (int(items[i * 2 + 1]) & 0xFF)
                    for i in range(64)
                ]
            return [int(x) & 0x0EEE for x in items[:64]]
        except Exception:
            return None

    def _dbg_sync_rom_and_profile(self) -> None:
        rp = self.hw.get("rom_path")
        rom_str = str(rp) if rp is not None else ""
        if rom_str != self._dbg_loaded_rom:
            self._dbg_loaded_rom = rom_str
            self._dbg_rom_bytes = b""
            self._dbg_load_symbols(Path(rp) if rp is not None else None)
            if rp is not None and Path(rp).is_file():
                p_rom = Path(rp)
                try:
                    if p_rom.suffix.lower() == ".zip":
                        import zipfile
                        with zipfile.ZipFile(p_rom, "r") as zf:
                            for name in zf.namelist():
                                if name.lower().endswith((".gb", ".gbc", ".sgb", ".md", ".gen", ".bin", ".sms")):
                                    self._dbg_rom_bytes = zf.read(name)
                                    break
                    else:
                        self._dbg_rom_bytes = p_rom.read_bytes()
                except Exception:
                    self._dbg_rom_bytes = b""
        if rom_str and rom_str != self._dbg_profile_rom:
            self._dbg_profile_rom = rom_str
            self._dbg_load_profile()

    def _dbg_profile_path(self) -> Path | None:
        rp = self.hw.get("rom_path")
        if rp is None:
            return None
        stem = "".join(c.lower() if c.isalnum() else "_" for c in Path(rp).stem).strip("_") or "default"
        return _vd_cfg_dir() / "debugger" / f"{stem}.json"

    def _dbg_save_profile(self) -> None:
        pp = self._dbg_profile_path()
        if pp is None:
            return
        try:
            pp.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "breakpoints": {f"{k:X}": bool(v) for k, v in self.dbg_breakpoints.items()},
                "watches": [
                    {
                        "name": w["name"],
                        "addr": int(w["addr"]),
                        "size": int(w["size"]),
                        "break_change": bool(w.get("break_change", False)),
                        "wp_mode": int(w.get("wp_mode", 0)),
                    }
                    for w in self.dbg_watches
                ],
            }
            pp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _dbg_load_profile(self) -> None:
        pp = self._dbg_profile_path()
        if pp is None or not pp.is_file():
            return
        try:
            data = json.loads(pp.read_text(encoding="utf-8"))
            self.dbg_breakpoints = {int(k, 16): bool(v) for k, v in data.get("breakpoints", {}).items()}
            self.dbg_watches = []
            for w in data.get("watches", []):
                addr = int(w["addr"])
                sz = int(w.get("size", 0))
                self.dbg_watches.append({
                    "name": str(w.get("name", f"${addr:X}")),
                    "addr": addr,
                    "size": sz,
                    "break_change": bool(w.get("break_change", False)),
                    "wp_mode": int(w.get("wp_mode", 0)),
                    "last_val": self._dbg_read_val(addr, sz),
                })
        except Exception:
            pass

    def _dbg_load_symbols(self, rom_path: Path | None) -> None:
        syms: dict[tuple[int, int], str] = {}
        by_addr: dict[int, list[tuple[int, str]]] = {}
        if rom_path is not None:
            sym_path = rom_path.with_suffix(".sym")
            if not sym_path.is_file():
                alt = rom_path.with_suffix(".SYM")
                sym_path = alt if alt.is_file() else sym_path
            if sym_path.is_file():
                try:
                    for raw in sym_path.read_text(encoding="utf-8", errors="replace").splitlines():
                        line = raw.split(";", 1)[0].strip()
                        if not line:
                            continue
                        parts = line.split(None, 1)
                        if len(parts) != 2 or ":" not in parts[0]:
                            continue
                        bs, as_ = parts[0].split(":", 1)
                        name = parts[1].strip()
                        if not name:
                            continue
                        try:
                            bank = int(bs, 16)
                            addr = int(as_, 16)
                        except ValueError:
                            continue
                        if not (0 <= bank <= 0xFF and 0 <= addr <= 0xFFFF):
                            continue
                        prev = syms.get((bank, addr))
                        if prev is None or (prev.startswith(".") and not name.startswith(".")):
                            syms[(bank, addr)] = name
                except Exception:
                    syms.clear()
        for (bank, addr), name in sorted(syms.items()):
            by_addr.setdefault(addr, []).append((bank, name))
        self._dbg_symbols = syms
        self._dbg_sym_by_addr = by_addr

    def _gb_rom_bank(self) -> int:
        telem = self.hw.get("gb_telemetry")
        if telem is not None and len(telem) >= 35:
            raw = bytes(telem[33:35])
            return raw[0] | (raw[1] << 8)
        return 1

    def _dbg_sym_matches(self, addr: int) -> list[tuple[int, str]]:
        a = addr & 0xFFFF
        by_addr = getattr(self, "_dbg_sym_by_addr", None)
        if not by_addr:
            return []
        hits = by_addr.get(a, [])
        if a < 0x4000:
            b0 = [h for h in hits if h[0] == 0]
            return b0 or hits
        if a < 0x8000:
            rb = self._gb_rom_bank()
            bx = [h for h in hits if h[0] == rb]
            return bx or hits
        return hits

    def _dbg_sym_label(self, addr: int) -> str:
        hits = self._dbg_sym_matches(addr)
        if not hits:
            return ""
        if len(hits) == 1:
            return hits[0][1]
        return f"{hits[0][1]}(+{len(hits)-1})"

    @staticmethod
    def _gb_hw_label(addr: int) -> str:
        return gb_hw_label(addr)

    def build_script_debugger_api(self) -> dict[str, Any]:
        def _regs() -> dict[str, Any]:
            is_gb = self.core is not None and "pyboy" in getattr(self.core, "core_name", "").lower()
            if is_gb:
                telem = self.hw.get("gb_telemetry")
                if telem is not None and len(telem) >= 12:
                    raw = bytes(telem[:12])
                    pc = int.from_bytes(raw[0:2], "little")
                    sp = int.from_bytes(raw[2:4], "little")
                    af = int.from_bytes(raw[4:6], "little")
                    bc = int.from_bytes(raw[6:8], "little")
                    de = int.from_bytes(raw[8:10], "little")
                    hl = int.from_bytes(raw[10:12], "little")
                    f = af & 0xFF
                    return {
                        "pc": pc, "sp": sp, "af": af, "bc": bc, "de": de, "hl": hl,
                        "a": (af >> 8) & 0xFF, "f": f,
                        "b": (bc >> 8) & 0xFF, "c": bc & 0xFF,
                        "d": (de >> 8) & 0xFF, "e": de & 0xFF,
                        "h": (hl >> 8) & 0xFF, "l": hl & 0xFF,
                        "z": bool(f & 0x80), "n": bool(f & 0x40),
                        "h_flag": bool(f & 0x20), "c_flag": bool(f & 0x10),
                        "rom_bank": self._gb_rom_bank(),
                    }
            m68k = self._read_m68k_regs()
            return dict(m68k) if m68k else {}

        def _ppu() -> dict[str, Any]:
            telem = self.hw.get("gb_telemetry")
            if telem is not None and len(telem) >= 32:
                raw = bytes(telem[:32])
                return {
                    "lcdc": raw[16], "stat": raw[17],
                    "scy": raw[18], "scx": raw[19],
                    "ly": raw[20], "lyc": raw[21],
                    "dma": raw[22], "bgp": raw[23],
                    "obp0": raw[24], "obp1": raw[25],
                    "wy": raw[26], "wx": raw[27],
                    "if": raw[28], "ie": raw[29],
                    "cgb_2x": bool(self._gb_is_cgb(bytes(telem)) and (raw[30] & 0x80)),
                }
            return {}

        def _oam(idx: int) -> dict[str, Any]:
            telem = self.hw.get("gb_telemetry")
            if telem is not None and len(telem) >= 224 and 0 <= idx < 40:
                raw = bytes(telem[64:224])
                lcdc = bytes(telem[:17])[16]
                obj_h = 16 if (lcdc & 0x04) else 8
                sy = raw[idx * 4 + 0] - 16
                sx = raw[idx * 4 + 1] - 8
                tid = raw[idx * 4 + 2]
                attr = raw[idx * 4 + 3]
                return {
                    "index": idx, "x": sx, "y": sy, "tile": tid, "attr": attr,
                    "pal": attr & 7, "bank": (attr >> 3) & 1,
                    "x_flip": bool(attr & 0x20), "y_flip": bool(attr & 0x40),
                    "priority": bool(attr & 0x80),
                    "visible": (-8 < sx < 160) and (-obj_h < sy < 144),
                }
            return {}

        def _gb_read(addr: int) -> int:
            self._dbg_sync_rom_and_profile()
            return self._dbg_read_byte(addr)

        def _gb_read16(addr: int) -> int:
            self._dbg_sync_rom_and_profile()
            lo = self._dbg_read_byte(addr)
            hi = self._dbg_read_byte((addr + 1) & 0xFFFF)
            return lo | (hi << 8)

        def _mem_read(addr: int, bank: int | None = None) -> int | None:
            fn = getattr(self.core, "mem_read", None)
            if fn is not None and getattr(self.core, "game_loaded", False):
                return fn(int(addr) & 0xFFFF, bank)
            return None

        def _mem_write(addr: int, val: int, bank: int | None = None) -> bool:
            fn = getattr(self.core, "mem_write", None)
            if fn is not None and getattr(self.core, "game_loaded", False):
                return bool(fn(int(addr) & 0xFFFF, int(val) & 0xFF, bank))
            return False

        def _gb_write(addr: int, val: int, bank: int | None = None) -> bool:
            return _mem_write(addr, val, bank)

        def _pause(msg: str = "Script Break") -> None:
            self.paused = True
            self.dbg_step_frames_pending = 0
            self.dbg_status_msg = str(msg)

        def _resume() -> None:
            self.paused = False
            self.dbg_step_frames_pending = 0
            self.dbg_status_msg = "Running"

        def _step_dbg(frames: int = 1) -> None:
            self.paused = True
            self.dbg_step_frames_pending = max(1, int(frames))
            self.dbg_status_msg = f"Script step +{self.dbg_step_frames_pending}f"

        def _set_bp(addr: int, enabled: bool = True) -> None:
            self.dbg_breakpoints[int(addr)] = bool(enabled)
            self._dbg_save_profile()

        def _clear_bps() -> None:
            self.dbg_breakpoints.clear()
            self._dbg_save_profile()

        def _watch(name: str, addr: int, size_bits: int = 8, break_change: bool = False) -> None:
            sz_idx = 2 if size_bits >= 32 else (1 if size_bits >= 16 else 0)
            a_int = int(addr)
            for w in self.dbg_watches:
                if w["addr"] == a_int and w["name"] == name:
                    w["size"] = sz_idx
                    w["break_change"] = bool(break_change)
                    return
            self.dbg_watches.append({
                "name": str(name),
                "addr": a_int,
                "size": sz_idx,
                "break_change": bool(break_change),
                "last_val": self._dbg_read_val(a_int, sz_idx),
            })
            self._dbg_save_profile()

        def _reg_read(name: str) -> int | None:
            fn = getattr(self.core, "reg_read", None)
            return fn(str(name)) if (fn is not None and getattr(self.core, "game_loaded", False)) else None

        def _reg_write(name: str, val: int) -> bool:
            fn = getattr(self.core, "reg_write", None)
            return bool(fn(str(name), int(val))) if (fn is not None and getattr(self.core, "game_loaded", False)) else False

        return {
            "regs": _regs,
            "reg_read": _reg_read,
            "reg_write": _reg_write,
            "step_into": lambda: bool(getattr(self.core, "step_instruction", lambda *_: False)(0)),
            "step_over": lambda: bool(getattr(self.core, "step_instruction", lambda *_: False)(1)),
            "step_out": lambda: bool(getattr(self.core, "step_instruction", lambda *_: False)(2)),
            "register_file": getattr(self.core, "register_file", None),
            "ppu": _ppu,
            "oam": _oam,
            "gb_read": _gb_read,
            "gb_read16": _gb_read16,
            "gb_write": _gb_write,
            "mem_read": _mem_read,
            "mem_write": _mem_write,
            "pause": _pause,
            "resume": _resume,
            "step_dbg": _step_dbg,
            "set_bp": _set_bp,
            "clear_bps": _clear_bps,
            "watch": _watch,
        }

    def _dbg_read_byte(self, addr: int) -> int:
        self._dbg_sync_rom_and_profile()
        is_gb = self.core is not None and "pyboy" in getattr(self.core, "core_name", "").lower()
        if is_gb:
            a = addr & 0xFFFF
            fn = getattr(self.core, "mem_read", None)
            if fn is not None and getattr(self.core, "game_loaded", False):
                val = fn(a)
                if val is not None:
                    return int(val) & 0xFF
            if a < 0x8000 and self._dbg_rom_bytes:
                rom_off = a if a < 0x4000 else (self._gb_rom_bank() * 0x4000 + (a - 0x4000))
                if rom_off < len(self._dbg_rom_bytes):
                    return self._dbg_rom_bytes[rom_off]
            wram_mv = self.hw.get("wram")
            vram_mv = self.hw.get("vram")
            sram_mv = self.hw.get("sram")
            telem_mv = self.hw.get("gb_telemetry")
            wram = bytes(wram_mv) if wram_mv is not None else None
            vram = bytes(vram_mv) if vram_mv is not None else None
            sram = bytes(sram_mv) if sram_mv is not None else None
            telem = bytes(telem_mv) if telem_mv is not None else None
            if 0xC000 <= a <= 0xDFFF and wram is not None and (a - 0xC000) < len(wram):
                return int(wram[a - 0xC000]) & 0xFF
            if 0xE000 <= a <= 0xFDFF and wram is not None and (a - 0xE000) < len(wram):
                return int(wram[a - 0xE000]) & 0xFF
            if 0x8000 <= a <= 0x9FFF and vram is not None and (a - 0x8000) < len(vram):
                return int(vram[a - 0x8000]) & 0xFF
            if 0xA000 <= a <= 0xBFFF and sram is not None and (a - 0xA000) < len(sram):
                return int(sram[a - 0xA000]) & 0xFF
            if 0xFE00 <= a <= 0xFE9F and telem is not None and len(telem) >= 224:
                return int(telem[64 + (a - 0xFE00)]) & 0xFF
            if telem is not None and len(telem) >= 32:
                if 0xFF40 <= a <= 0xFF4B:
                    return int(telem[16 + (a - 0xFF40)]) & 0xFF
                if a == 0xFF0F:
                    return int(telem[28]) & 0xFF
                if a == 0xFFFF:
                    return int(telem[29]) & 0xFF
                if a == 0xFF4D:
                    return int(telem[30]) & 0xFF
                if a == 0xFF25:
                    return int(telem[31]) & 0xFF
            return 0xFF
        return self._peek8(addr)

    def _dbg_read_val(self, addr: int, size_idx: int) -> int:
        is_gb = self.core is not None and "pyboy" in getattr(self.core, "core_name", "").lower()
        is_le = is_gb or any(
            k in getattr(self.core, "core_name", "").lower()
            for k in ("snes", "mgba", "gba", "nes", "fceumm", "mesen", "pcsx", "mednafen_psx")
        )
        n = (1, 2, 4)[min(2, max(0, size_idx))]
        bs = [self._dbg_read_byte(addr + i) for i in range(n)]
        if is_le:
            val = 0
            for i, b in enumerate(bs):
                val |= b << (8 * i)
            return val
        val = 0
        for b in bs:
            val = (val << 8) | b
        return val

    def _sync_pyboy_hooks(self) -> None:
        core = self.core
        is_gb = (
            core is not None
            and "pyboy" in getattr(core, "core_name", "").lower()
            and getattr(core, "game_loaded", False)
            and hasattr(core, "hook_register")
            and hasattr(core, "hook_deregister")
        )
        if core is not self._pyboy_hook_core:
            self._pyboy_hooked_addrs.clear()
            self._pyboy_hook_hit = None
            self._pyboy_last_hook_regs = None
            self._pyboy_hook_core = core

        if not is_gb or not self.show_debugger_lite:
            if is_gb and self._pyboy_hooked_addrs:
                for bank, addr in list(self._pyboy_hooked_addrs):
                    core.hook_deregister(bank, addr)
                self._pyboy_hooked_addrs.clear()
            return

        cur_rb = self._gb_rom_bank()
        desired = {
            (0 if (int(a) & 0xFFFF) < 0x4000 else cur_rb, int(a) & 0xFFFF)
            for a, en in self.dbg_breakpoints.items()
            if en and (int(a) & 0xFFFF) < 0x8000
        }
        for bank, addr in list(self._pyboy_hooked_addrs - desired):
            core.hook_deregister(bank, addr)
            self._pyboy_hooked_addrs.discard((bank, addr))

        for bank, addr in desired - self._pyboy_hooked_addrs:
            def _on_hit(pc, sp, af, bc, de, hl):
                self._pyboy_hook_hit = (pc, sp, af, bc, de, hl)
            if core.hook_register(bank, addr, _on_hit):
                self._pyboy_hooked_addrs.add((bank, addr))

    def _sync_pyboy_watchpoints(self) -> None:
        core = self.core
        if core is None or not getattr(core, "game_loaded", False) or not hasattr(core, "watchpoint_set"):
            return
        desired: dict[int, int] = {}
        if self.show_debugger_lite or self.show_ram_tools:
            for w in self.dbg_watches:
                m = int(w.get("wp_mode", 0)) & 3
                if not m:
                    continue
                n = (1, 2, 4)[min(2, max(0, int(w.get("size", 0))))]
                for off in range(n):
                    a = (int(w["addr"]) + off) & 0xFFFF
                    desired[a] = desired.get(a, 0) | m
        prev = getattr(self, "_pyboy_wp_map", None)
        if prev is None or getattr(self, "_pyboy_wp_core", None) is not core:
            prev = {}
            self._pyboy_wp_core = core
        if desired != prev:
            for a in set(prev) - set(desired):
                core.watchpoint_set(a, 0)
            for a, m in desired.items():
                if prev.get(a) != m:
                    core.watchpoint_set(a, m)
            self._pyboy_wp_map = desired

    def check_debugger_breaks(self) -> bool:
        self._sync_pyboy_hooks()
        self._sync_pyboy_watchpoints()
        if hasattr(self.core, "watchpoint_poll") and getattr(self.core, "game_loaded", False):
            wp_hit = self.core.watchpoint_poll()
            if wp_hit is not None:
                wa, wv, wt, pc, sp, af, bc, de, hl = wp_hit
                self._pyboy_last_hook_regs = {"PC": pc, "SP": sp, "AF": af, "BC": bc, "DE": de, "HL": hl}
                self.paused = True
                self.dbg_step_frames_pending = 0
                rw_lbl = "WRITE" if wt == 2 else "READ"
                self.dbg_status_msg = f"WP {rw_lbl} ${wa:04X}=${wv:02X} @ PC:${pc:04X}"
                return True
        if self.show_debugger_lite and self._pyboy_hook_hit is not None:
            pc, sp, af, bc, de, hl = self._pyboy_hook_hit
            self._pyboy_hook_hit = None
            self._pyboy_last_hook_regs = {
                "PC": pc, "SP": sp, "AF": af, "BC": bc, "DE": de, "HL": hl
            }
            self.paused = True
            self.dbg_step_frames_pending = 0
            self.dbg_status_msg = f"Hook Break: PC=${pc:04X} AF=${af:04X} BC=${bc:04X} DE=${de:04X} HL=${hl:04X}"
            return True
        if not self.show_debugger_lite or not self._is_debug_core_supported():
            return False
        pc: int | None = None
        is_gb = self.core is not None and "pyboy" in getattr(self.core, "core_name", "").lower()
        if is_gb:
            telem = self.hw.get("gb_telemetry")
            if telem is not None and len(telem) >= 2:
                raw_t = bytes(telem[:2])
                pc = raw_t[0] | (raw_t[1] << 8)
        else:
            m68k = self._read_m68k_regs()
            if m68k and "PC" in m68k:
                pc = m68k["PC"]

        if pc is not None and self.dbg_breakpoints.get(pc, False):
            self.paused = True
            self.dbg_step_frames_pending = 0
            self.dbg_status_msg = f"Break: PC hit ${pc:04X}"
            return True

        for w in self.dbg_watches:
            cur = self._dbg_read_val(w["addr"], w["size"])
            prev = w.get("last_val")
            w["last_val"] = cur
            if w.get("break_change") and prev is not None and cur != prev:
                self.paused = True
                self.dbg_step_frames_pending = 0
                w_name = w["name"]
                w_addr = w["addr"]
                self.dbg_status_msg = f"Watch Break: {w_name} (${w_addr:X}) {prev:X} -> {cur:X}"
                return True
        return False

    def _disasm_sm83_one(self, addr: int) -> tuple[str, list[int], str]:
        op = self._dbg_read_byte(addr)
        d8 = self._dbg_read_byte((addr + 1) & 0xFFFF)
        d16 = d8 | (self._dbg_read_byte((addr + 2) & 0xFFFF) << 8)
        rel = (addr + 2 + (d8 - 256 if d8 & 0x80 else d8)) & 0xFFFF
        r8 = ["B", "C", "D", "E", "H", "L", "(HL)", "A"]
        r16 = ["BC", "DE", "HL", "SP"]
        r16p = ["BC", "DE", "HL+", "HL-"]
        r16s = ["BC", "DE", "HL", "AF"]
        cc = ["NZ", "Z", "NC", "C"]
        alu = ["ADD A,", "ADC A,", "SUB", "SBC A,", "AND", "XOR", "OR", "CP"]

        if op == 0x00:
            return "NOP", [op], "misc"
        if op == 0x10:
            return "STOP", [op, d8], "misc"
        if op == 0x76:
            return "HALT", [op], "misc"
        if op == 0xF3:
            return "DI", [op], "misc"
        if op == 0xFB:
            return "EI", [op], "misc"
        if op == 0x18:
            return f"JR ${rel:04X}", [op, d8], "flow"
        if (op & 0xE7) == 0x20:
            return f"JR {cc[(op >> 3) & 3]}, ${rel:04X}", [op, d8], "flow"
        if (op & 0xCF) == 0x01:
            return f"LD {r16[(op >> 4) & 3]}, ${d16:04X}", [op, d8, d16 >> 8], "mem"
        if (op & 0xCF) == 0x02:
            return f"LD ({r16p[(op >> 4) & 3]}), A", [op], "mem"
        if (op & 0xCF) == 0x0A:
            return f"LD A, ({r16p[(op >> 4) & 3]})", [op], "mem"
        if (op & 0xCF) == 0x03:
            return f"INC {r16[(op >> 4) & 3]}", [op], "alu"
        if (op & 0xCF) == 0x0B:
            return f"DEC {r16[(op >> 4) & 3]}", [op], "alu"
        if (op & 0xCF) == 0x09:
            return f"ADD HL, {r16[(op >> 4) & 3]}", [op], "alu"
        if (op & 0xC7) == 0x04:
            return f"INC {r8[(op >> 3) & 7]}", [op], "alu"
        if (op & 0xC7) == 0x05:
            return f"DEC {r8[(op >> 3) & 7]}", [op], "alu"
        if (op & 0xC7) == 0x06:
            return f"LD {r8[(op >> 3) & 7]}, ${d8:02X}", [op, d8], "mem"
        if op == 0x08:
            return f"LD (${d16:04X}), SP", [op, d8, d16 >> 8], "mem"
        if 0x40 <= op <= 0x7F:
            return f"LD {r8[(op >> 3) & 7]}, {r8[op & 7]}", [op], "mem"
        if 0x80 <= op <= 0xBF:
            return f"{alu[(op >> 3) & 7]} {r8[op & 7]}", [op], "alu"
        if (op & 0xC7) == 0xC6:
            return f"{alu[(op >> 3) & 7]} ${d8:02X}", [op, d8], "alu"
        if (op & 0xCF) == 0xC1:
            return f"POP {r16s[(op >> 4) & 3]}", [op], "mem"
        if (op & 0xCF) == 0xC5:
            return f"PUSH {r16s[(op >> 4) & 3]}", [op], "mem"
        if op == 0xC3:
            return f"JP ${d16:04X}", [op, d8, d16 >> 8], "flow"
        if (op & 0xE7) == 0xC2:
            return f"JP {cc[(op >> 3) & 3]}, ${d16:04X}", [op, d8, d16 >> 8], "flow"
        if op == 0xE9:
            return "JP (HL)", [op], "flow"
        if op == 0xCD:
            return f"CALL ${d16:04X}", [op, d8, d16 >> 8], "flow"
        if (op & 0xE7) == 0xC4:
            return f"CALL {cc[(op >> 3) & 3]}, ${d16:04X}", [op, d8, d16 >> 8], "flow"
        if op == 0xC9:
            return "RET", [op], "flow"
        if op == 0xD9:
            return "RETI", [op], "flow"
        if (op & 0xE7) == 0xC0:
            return f"RET {cc[(op >> 3) & 3]}", [op], "flow"
        if (op & 0xC7) == 0xC7:
            return f"RST ${op & 0x38:02X}", [op], "flow"
        if op == 0xE0:
            return f"LDH ($FF{d8:02X}), A", [op, d8], "mem"
        if op == 0xF0:
            return f"LDH A, ($FF{d8:02X})", [op, d8], "mem"
        if op == 0xE2:
            return "LD ($FF00+C), A", [op], "mem"
        if op == 0xF2:
            return "LD A, ($FF00+C)", [op], "mem"
        if op == 0xE8:
            e8 = d8 - 256 if d8 & 0x80 else d8
            return f"ADD SP, {e8:+d}", [op, d8], "alu"
        if op == 0xF8:
            e8 = d8 - 256 if d8 & 0x80 else d8
            return f"LD HL, SP{e8:+d}", [op, d8], "mem"
        if op == 0xEA:
            return f"LD (${d16:04X}), A", [op, d8, d16 >> 8], "mem"
        if op == 0xFA:
            return f"LD A, (${d16:04X})", [op, d8, d16 >> 8], "mem"
        if op == 0xCB:
            cb_ops = ["RLC", "RRC", "RL", "RR", "SLA", "SRA", "SWAP", "SRL"]
            reg = r8[d8 & 7]
            bit = (d8 >> 3) & 7
            if d8 < 0x40:
                return f"{cb_ops[bit]} {reg}", [op, d8], "alu"
            if d8 < 0x80:
                return f"BIT {bit}, {reg}", [op, d8], "alu"
            if d8 < 0xC0:
                return f"RES {bit}, {reg}", [op, d8], "alu"
            return f"SET {bit}, {reg}", [op, d8], "alu"
        misc_map = {
            0x07: "RLCA", 0x0F: "RRCA", 0x17: "RLA", 0x1F: "RRA",
            0x27: "DAA", 0x2F: "CPL", 0x37: "SCF", 0x3F: "CCF", 0xF9: "LD SP, HL",
        }
        if op in misc_map:
            return misc_map[op], [op], "alu"
        return f"DB ${op:02X}", [op], "misc"

    def _render_dbg_row_tooltip(
        self, addr: int, mnem: str, raw_b: list[int], kind: str, regs: dict[str, int] | None
    ) -> None:
        import re

        imgui.begin_tooltip()
        imgui.push_text_wrap_pos(420.0)

        bytes_hex = " ".join(f"{b:02X}" for b in raw_b)
        region = (
            "ROM0" if addr < 0x4000 else
            "ROMX" if addr < 0x8000 else
            "VRAM" if addr < 0xA000 else
            "SRAM" if addr < 0xC000 else
            "WRAM" if addr < 0xE000 else
            "ECHO" if addr < 0xFE00 else
            "OAM" if 0xFE00 <= addr <= 0xFE9F else
            "UNUSED" if 0xFEA0 <= addr <= 0xFEFF else
            "I/O" if 0xFF00 <= addr <= 0xFF7F else
            "HRAM" if 0xFF80 <= addr <= 0xFFFE else "IE"
        )
        imgui.text_colored(self._theme_accent(), f"${addr:04X} [{region}]  {mnem}  ({bytes_hex})")
        row_syms = self._dbg_sym_matches(addr)
        if row_syms:
            imgui.text_colored((0.65, 0.95, 0.65, 1.0), "Symbol: " + ", ".join(f"{b:02X}:{n}" for b, n in row_syms[:6]))
        imgui.separator()

        head = mnem.split()[0]
        summaries = {
            "NOP": "No operation (4 T-cycles).",
            "HALT": "Halts CPU until an enabled interrupt occurs.",
            "STOP": "Enters low-power stop mode / CGB speed switch.",
            "DI": "Disables master interrupts (IME = 0).",
            "EI": "Enables master interrupts after next instruction (IME = 1).",
            "LD": "Loads/copies data between registers or memory.",
            "LDH": "High-RAM / I/O load ($FF00 + offset).",
            "PUSH": "Decrements SP by 2 and pushes 16-bit register onto stack.",
            "POP": "Pops 16-bit value from stack at SP and increments SP by 2.",
            "JP": "Jumps program counter (PC) to target address.",
            "JR": "Relative jump by signed 8-bit offset from next instruction.",
            "CALL": "Pushes return address onto stack and jumps to subroutine.",
            "RET": "Pops return address from stack into PC.",
            "RETI": "Returns from interrupt and re-enables IME.",
            "RST": "Fast 1-byte call to fixed interrupt/vector address.",
            "INC": "Increments operand by 1.",
            "DEC": "Decrements operand by 1.",
            "ADD": "Adds source value into destination.",
            "ADC": "Adds source value + Carry flag (C) into A.",
            "SUB": "Subtracts source value from A.",
            "SBC": "Subtracts source value + Carry flag (C) from A.",
            "AND": "Bitwise AND with A (sets Z, clears N, sets H, clears C).",
            "OR": "Bitwise OR with A (sets Z, clears N/H/C).",
            "XOR": "Bitwise XOR with A (XOR A zeroes A and sets Z).",
            "CP": "Compares A with operand (A - op) without modifying A.",
            "BIT": "Tests bit N of operand; sets Z if bit is 0.",
            "RES": "Resets (clears) bit N of operand to 0.",
            "SET": "Sets bit N of operand to 1.",
            "RLCA": "Rotates A left; bit 7 -> Carry (C) and bit 0.",
            "RRCA": "Rotates A right; bit 0 -> Carry (C) and bit 7.",
            "RLA": "Rotates A left through Carry flag (C).",
            "RRA": "Rotates A right through Carry flag (C).",
            "DAA": "Decimal Adjust Accumulator for BCD arithmetic.",
            "CPL": "Bitwise NOT of A (flips all bits).",
            "SCF": "Sets Carry flag (C = 1).",
            "CCF": "Complements (flips) Carry flag (C).",
        }
        if head in summaries:
            imgui.text_wrapped(summaries[head])

        # Exact SM83 (Sharp LR35902) Z/N/H/C flag effects & T-cycle timing
        op0 = raw_b[0] if raw_b else 0
        op1 = raw_b[1] if len(raw_b) > 1 else 0
        flags_str = "Z:-  N:-  H:-  C:-"
        if head in ("AND",):
            flags_str = "Z:Z  N:0  H:1  C:0"
        elif head in ("OR", "XOR"):
            flags_str = "Z:Z  N:0  H:0  C:0"
        elif head in ("SUB", "SBC", "CP"):
            flags_str = "Z:Z  N:1  H:H  C:C"
        elif head in ("ADC",):
            flags_str = "Z:Z  N:0  H:H  C:C"
        elif op0 in (0xE8, 0xF8):
            flags_str = "Z:0  N:0  H:H  C:C"
        elif head == "ADD":
            flags_str = "Z:-  N:0  H:H  C:C" if "HL" in mnem else "Z:Z  N:0  H:H  C:C"
        elif head == "INC":
            flags_str = "Z:-  N:-  H:-  C:-" if op0 in (0x03, 0x13, 0x23, 0x33) else "Z:Z  N:0  H:H  C:-"
        elif head == "DEC":
            flags_str = "Z:-  N:-  H:-  C:-" if op0 in (0x0B, 0x1B, 0x2B, 0x3B) else "Z:Z  N:1  H:H  C:-"
        elif head == "BIT":
            flags_str = "Z:Z  N:0  H:1  C:-"
        elif head in ("RLCA", "RRCA", "RLA", "RRA"):
            flags_str = "Z:0  N:0  H:0  C:C"
        elif head in ("RLC", "RRC", "RL", "RR", "SLA", "SRA", "SWAP", "SRL"):
            flags_str = "Z:Z  N:0  H:0  C:C"
        elif head == "DAA":
            flags_str = "Z:Z  N:-  H:0  C:C"
        elif head == "CPL":
            flags_str = "Z:-  N:1  H:1  C:-"
        elif head == "SCF":
            flags_str = "Z:-  N:0  H:0  C:1"
        elif head == "CCF":
            flags_str = "Z:-  N:0  H:0  C:~C"
        elif op0 == 0xF1:
            flags_str = "Z:Z  N:N  H:H  C:C (from stack)"

        if op0 == 0xCB:
            t_cyc = "16T (4M)" if (op1 & 7) == 6 and not (0x40 <= op1 <= 0x7F) else ("12T (3M)" if (op1 & 7) == 6 else "8T (2M)")
        elif op0 in (0x20, 0x28, 0x30, 0x38):
            t_cyc = "12T taken / 8T not taken"
        elif op0 in (0xC2, 0xCA, 0xD2, 0xDA):
            t_cyc = "16T taken / 12T not taken"
        elif op0 in (0xC4, 0xCC, 0xD4, 0xDC):
            t_cyc = "24T taken / 12T not taken"
        elif op0 in (0xC0, 0xC8, 0xD0, 0xD8):
            t_cyc = "20T taken / 8T not taken"
        elif op0 == 0xCD:
            t_cyc = "24T (6M)"
        elif op0 == 0x08:
            t_cyc = "20T (5M)"
        elif op0 == 0xE8:
            t_cyc = "16T (4M)"
        elif op0 == 0xF8:
            t_cyc = "12T (3M)"
        elif op0 == 0xE9:
            t_cyc = "4T (1M)"
        elif op0 in (0xC3, 0xC9, 0xD9, 0xC5, 0xD5, 0xE5, 0xF5, 0xEA, 0xFA) or (op0 & 0xC7) == 0xC7:
            t_cyc = "16T (4M)"
        elif op0 in (0x18, 0xC1, 0xD1, 0xE1, 0xF1, 0xE0, 0xF0, 0xE8, 0xF8) or (op0 & 0xCF) == 0x01 or op0 in (0x34, 0x35, 0x36):
            t_cyc = "12T (3M)"
        elif len(raw_b) == 2 or "(HL" in mnem or "(BC)" in mnem or "(DE)" in mnem or op0 in (0x03, 0x13, 0x23, 0x33, 0x0B, 0x1B, 0x2B, 0x3B, 0x09, 0x19, 0x29, 0x39, 0xE2, 0xF2, 0xF9):
            t_cyc = "8T (2M)"
        else:
            t_cyc = "4T (1M)"

        imgui.text_colored((0.68, 0.88, 1.0, 1.0), f"Flags:  {flags_str}")
        imgui.text_colored((0.68, 0.88, 1.0, 1.0), f"Timing: {t_cyc}")

        # Live condition evaluation for conditional JP / JR / CALL / RET
        if regs and head in ("JP", "JR", "CALL", "RET"):
            m_cc = re.match(r"^(?:JP|JR|CALL|RET)\s+(NZ|Z|NC|C)(?:,|$)", mnem)
            if m_cc:
                cc = m_cc.group(1)
                f_reg = regs.get("F", 0)
                z_flag = bool(f_reg & 0x80)
                c_flag = bool(f_reg & 0x10)
                taken = {
                    "Z": z_flag,
                    "NZ": not z_flag,
                    "C": c_flag,
                    "NC": not c_flag,
                }[cc]
                status_col = (0.45, 0.95, 0.6, 1.0) if taken else (1.0, 0.6, 0.45, 1.0)
                imgui.text_colored(
                    status_col,
                    f"Condition {cc}: {'WILL TAKE' if taken else 'NOT TAKEN'} (Z={int(z_flag)}, C={int(c_flag)})",
                )

        # Resolve target address or memory operand
        target_addr: int | None = None
        if regs and "($FF00+C)" in mnem:
            target_addr = 0xFF00 | (regs.get("C", 0) & 0xFF)
        else:
            m_addr = re.search(r"\$([0-9A-Fa-f]{4})", mnem)
            if m_addr:
                target_addr = int(m_addr.group(1), 16)
            elif regs:
                if "(HL" in mnem:
                    target_addr = regs.get("HL")
                elif "(BC)" in mnem:
                    target_addr = regs.get("BC")
                elif "(DE)" in mnem:
                    target_addr = regs.get("DE")

        if target_addr is not None:
            imgui.separator()
            lbl = self._gb_hw_label(target_addr)
            tgt_sym = self._dbg_sym_label(target_addr)
            lbl_parts = [x for x in (tgt_sym, lbl) if x]
            lbl_str = f" ({", ".join(lbl_parts)})" if lbl_parts else ""
            if kind == "flow" and head in ("JP", "JR", "CALL", "RST"):
                imgui.text_colored(self._theme_accent(), f"Target Preview @ ${target_addr:04X}{lbl_str}:")
                p_addr = target_addr & 0xFFFF
                for _ in range(3):
                    t_mnem, t_bytes, _ = self._disasm_sm83_one(p_addr)
                    imgui.text(f"  ${p_addr:04X}: {t_mnem}")
                    p_addr = (p_addr + len(t_bytes)) & 0xFFFF
            else:
                b0 = self._dbg_read_byte(target_addr)
                b1 = self._dbg_read_byte((target_addr + 1) & 0xFFFF)
                w16 = b0 | (b1 << 8)
                imgui.text(f"Target ${target_addr:04X}{lbl_str}:")
                imgui.text(f"  Byte: ${b0:02X} ({b0})   Word16: ${w16:04X} ({w16})")
                hw_info = get_gb_hw_reg(target_addr)
                if hw_info is not None:
                    h_name, h_acc, h_mod, h_desc, h_bits = hw_info
                    imgui.separator()
                    imgui.text_colored((0.45, 0.95, 0.65, 1.0), f"{h_name}  [{h_acc} | {h_mod}]  bits={b0:08b}")
                    imgui.text_wrapped(h_desc)
                    for d_line in decode_gb_hw_live(target_addr, b0):
                        imgui.text_colored((1.0, 0.88, 0.42, 1.0), f"  {d_line}")
                    for b_line in h_bits:
                        imgui.text_disabled(f"  {b_line}")

        # Show referenced live register values
        if regs:
            found_regs = []
            operands_txt = re.sub(r"\$[0-9A-Fa-f]+", "", " ".join(mnem.split()[1:]))
            for rname in ("AF", "BC", "DE", "HL", "SP", "A", "B", "C", "D", "E", "H", "L"):
                if re.search(rf"\b{rname}\b", operands_txt) and rname in regs:
                    w_fmt = 4 if len(rname) == 2 else 2
                    found_regs.append(f"{rname}=${regs[rname]:0{w_fmt}X}")
            if found_regs:
                imgui.separator()
                imgui.text_disabled("Live Regs: " + "  ".join(found_regs))

        imgui.pop_text_wrap_pos()
        imgui.end_tooltip()

    def _render_debugger_lite_window(self) -> None:
        imgui.set_next_window_size((860.0, 580.0), imgui.Cond_.first_use_ever)
        opened, self.show_debugger_lite = imgui.begin(
            "VyperHost Debugger###VyperHostDebuggerWin", self.show_debugger_lite
        )
        if not opened:
            imgui.end()
            return

        is_gb = self.core is not None and "pyboy" in getattr(self.core, "core_name", "").lower()
        telem = self.hw.get("gb_telemetry")
        has_gb_telem = is_gb and telem is not None and len(telem) >= 32
        m68k = None if is_gb else self._read_m68k_regs()

        cur_pc = 0
        if has_gb_telem:
            raw = bytes(telem[:32])
            cur_pc = int.from_bytes(raw[0:2], "little")
        elif m68k and "PC" in m68k:
            cur_pc = m68k["PC"]

        if self.paused:
            if imgui.button("Resume"):
                self.paused = False
                self.dbg_step_frames_pending = 0
                self.dbg_status_msg = "Running"
                self._pyboy_last_hook_regs = None
        else:
            if imgui.button("Pause"):
                self.paused = True
                self.dbg_step_frames_pending = 0
                self.dbg_status_msg = f"Paused @ ${cur_pc:04X}"

        imgui.same_line()
        if imgui.button("Step Frame (+1f)"):
            self.paused = True
            self.dbg_step_frames_pending = 1
            self.dbg_status_msg = "Stepped 1 frame"
            self._pyboy_last_hook_regs = None
        if hasattr(self.core, "step_instruction") and getattr(self.core, "game_loaded", False):
            for _lbl, _mode in (("Into", 0), ("Over", 1), ("Out", 2)):
                imgui.same_line()
                if imgui.button(_lbl):
                    self.paused = True
                    self.dbg_step_frames_pending = 0
                    self._pyboy_last_hook_regs = None
                    if self.core.step_instruction(_mode):
                        _npc = self.core.reg_read("PC") if hasattr(self.core, "reg_read") else None
                        self.dbg_status_msg = f"{_lbl} -> ${_npc:04X}" if _npc is not None else f"Step {_lbl}"

        imgui.same_line()
        if imgui.button("Break in"):
            self.paused = True
            self.dbg_step_frames_pending = max(1, int(self.dbg_break_in_input))
            self.dbg_status_msg = f"Running {self.dbg_step_frames_pending} frame(s)..."
            self._pyboy_last_hook_regs = None
        imgui.same_line()
        imgui.set_next_item_width(115.0)
        _, self.dbg_break_in_input = imgui.input_int("##DbgBreakFrames", self.dbg_break_in_input)
        imgui.same_line()
        imgui.text("frames")

        imgui.same_line()
        _, self.dbg_follow_pc = imgui.checkbox("Follow PC", self.dbg_follow_pc)
        imgui.same_line()
        imgui.set_next_item_width(84.0)
        enter_go, self.dbg_goto_addr = imgui.input_text(
            "##DbgGoAddr",
            self.dbg_goto_addr,
            imgui.InputTextFlags_.chars_hexadecimal | imgui.InputTextFlags_.enter_returns_true,
        )
        imgui.same_line()
        if imgui.button("Go") or enter_go:
            try:
                self.dbg_view_addr = int(self.dbg_goto_addr.strip() or "0", 16)
                self.dbg_follow_pc = False
            except ValueError:
                pass
        if not self.dbg_follow_pc:
            imgui.same_line()
            if imgui.button("To PC"):
                self.dbg_follow_pc = True

        imgui.same_line()
        imgui.text_colored(
            (1.0, 0.82, 0.3, 1.0) if self.paused else (0.45, 0.95, 0.6, 1.0),
            f"  [{self.dbg_status_msg}]",
        )
        imgui.separator()

        total_h = imgui.get_content_region_avail().y
        mid_h = max(180.0, total_h)
        avail_w = imgui.get_content_region_avail().x
        splitter_w = 6.0
        bp_w = 195.0
        bp_gap = 6.0
        self.dbg_right_w = max(210.0, min(avail_w - bp_w - bp_gap - 220.0 - splitter_w, self.dbg_right_w))
        right_w = self.dbg_right_w
        left_w = max(220.0, avail_w - bp_w - bp_gap - right_w - splitter_w)

        if imgui.begin_child("DbgBpPane", imgui.ImVec2(bp_w, mid_h), imgui.ChildFlags_.borders):
            imgui.text_colored(self._theme_accent(), "Breakpoints")
            imgui.set_next_item_width(74.0)
            enter_bp, self.dbg_bp_input = imgui.input_text_with_hint(
                "##BpAddrIn", "PC Hex$", self.dbg_bp_input,
                imgui.InputTextFlags_.chars_hexadecimal.value | imgui.InputTextFlags_.enter_returns_true.value
            )
            imgui.same_line()
            if (imgui.button("+##BpAdd") or enter_bp) and self.dbg_bp_input.strip():
                try:
                    bp_a = int(self.dbg_bp_input.strip(), 16)
                    self.dbg_breakpoints[bp_a] = True
                    self.dbg_bp_input = ""
                    self._dbg_save_profile()
                except ValueError:
                    pass
            imgui.same_line()
            if imgui.button("Clear##BpClr"):
                self.dbg_breakpoints.clear()
                self._dbg_save_profile()

            if imgui.begin_table("DbgBpTbl", 3, imgui.TableFlags_.borders_inner_h | imgui.TableFlags_.row_bg | imgui.TableFlags_.scroll_y):
                imgui.table_setup_column("On", imgui.TableColumnFlags_.width_fixed, 30.0)
                imgui.table_setup_column("PC Addr")
                imgui.table_setup_column("##DelBp", imgui.TableColumnFlags_.width_fixed, 22.0)
                imgui.table_headers_row()
                del_bp = None
                for bp_addr in sorted(self.dbg_breakpoints):
                    imgui.table_next_row()
                    imgui.table_next_column()
                    _, self.dbg_breakpoints[bp_addr] = imgui.checkbox(
                        f"##bpen_{bp_addr}", self.dbg_breakpoints[bp_addr]
                    )
                    imgui.table_next_column()
                    imgui.text_colored((1.0, 0.55, 0.55, 1.0), f"${bp_addr:04X}")
                    bp_sym = self._dbg_sym_label(bp_addr)
                    if bp_sym:
                        imgui.same_line(0.0, 4.0)
                        imgui.text_disabled(bp_sym)
                        if imgui.is_item_hovered():
                            imgui.set_tooltip("\n".join(f"{b:02X}:{n}" for b, n in self._dbg_sym_matches(bp_addr)))
                    imgui.table_next_column()
                    if imgui.small_button(f"x##bpdel_{bp_addr}"):
                        del_bp = bp_addr
                if del_bp is not None:
                    self.dbg_breakpoints.pop(del_bp, None)
                    self._dbg_save_profile()
                imgui.end_table()
        imgui.end_child()
        imgui.same_line(0.0, bp_gap)

        if imgui.begin_child("DbgDisasmPane", imgui.ImVec2(left_w, mid_h), imgui.ChildFlags_.borders):
            imgui.text_colored(self._theme_accent(), "Disassembly (click row to toggle Breakpoint)")
            imgui.separator()
            if self.dbg_follow_pc:
                self.dbg_view_addr = cur_pc

            if has_gb_telem:
                raw_r = bytes(telem[:32])
                af_v = int.from_bytes(raw_r[4:6], "little")
                bc_v = int.from_bytes(raw_r[6:8], "little")
                de_v = int.from_bytes(raw_r[8:10], "little")
                hl_v = int.from_bytes(raw_r[10:12], "little")
                gb_regs = {
                    "AF": af_v, "A": (af_v >> 8) & 0xFF, "F": af_v & 0xFF,
                    "BC": bc_v, "B": (bc_v >> 8) & 0xFF, "C": bc_v & 0xFF,
                    "DE": de_v, "D": (de_v >> 8) & 0xFF, "E": de_v & 0xFF,
                    "HL": hl_v, "H": (hl_v >> 8) & 0xFF, "L": hl_v & 0xFF,
                    "SP": int.from_bytes(raw_r[2:4], "little"),
                    "PC": int.from_bytes(raw_r[0:2], "little"),
                }
                addr = self.dbg_view_addr & 0xFFFF
                if addr < 0x8000 and not self._dbg_rom_bytes:
                    imgui.text_disabled(f"PC=${addr:04X} (ROM file not loaded)")
                for row_i in range(24):
                    mnem, raw_b, kind = self._disasm_sm83_one(addr)
                    io_tag = ""
                    tags: list[str] = []
                    row_sym = self._dbg_sym_label(addr)
                    if row_sym:
                        tags.append(f"<{row_sym}>")
                    if "($FF00+C)" in mnem:
                        eff_io = 0xFF00 | gb_regs["C"]
                        lbl = self._gb_hw_label(eff_io)
                        tags.append(f"${eff_io:04X} {lbl}" if lbl else f"${eff_io:04X}")
                    elif "$" in mnem:
                        try:
                            hx = mnem.split("$", 1)[1][:4].rstrip("), ")
                            if len(hx) == 4:
                                tgt_a = int(hx, 16)
                                t_sym = self._dbg_sym_label(tgt_a)
                                lbl = self._gb_hw_label(tgt_a)
                                if t_sym:
                                    tags.append(t_sym)
                                if lbl:
                                    tags.append(lbl)
                        except ValueError:
                            pass
                    io_tag = ("  ; " + "  ".join(tags)) if tags else ""
                    is_pc = (addr == cur_pc)
                    has_bp = self.dbg_breakpoints.get(addr, False)
                    prefix = ("*" if has_bp else " ") + ("->" if is_pc else "  ")
                    bytes_str = " ".join(f"{b:02X}" for b in raw_b)
                    line_txt = f"{prefix} {addr:04X}  {bytes_str:<9} {mnem}{io_tag}"
                    if is_pc:
                        col = (1.0, 0.92, 0.35, 1.0)
                    elif has_bp:
                        col = (1.0, 0.42, 0.42, 1.0)
                    elif kind == "flow":
                        col = (0.95, 0.72, 0.35, 1.0)
                    elif kind == "mem":
                        col = (0.45, 0.90, 1.0, 1.0)
                    else:
                        col = (0.88, 0.92, 0.95, 1.0)
                    imgui.push_style_color(imgui.Col_.text, imgui.ImVec4(*col))
                    clicked, _ = imgui.selectable(f"{line_txt}##dasm_{row_i}_{addr}", is_pc)
                    imgui.pop_style_color()
                    if imgui.is_item_hovered():
                        self._render_dbg_row_tooltip(addr, mnem, raw_b, kind, gb_regs)
                    if clicked:
                        if has_bp:
                            self.dbg_breakpoints.pop(addr, None)
                        else:
                            self.dbg_breakpoints[addr] = True
                        self._dbg_save_profile()
                    addr = (addr + len(raw_b)) & 0xFFFF
            else:
                addr = self.dbg_view_addr if self.dbg_view_addr else (cur_pc or 0xFF0000)
                for row_i in range(24):
                    w0 = (self._dbg_read_byte(addr) << 8) | self._dbg_read_byte(addr + 1)
                    is_pc = (addr == cur_pc)
                    has_bp = self.dbg_breakpoints.get(addr, False)
                    prefix = ("*" if has_bp else " ") + ("->" if is_pc else "  ")
                    line_txt = f"{prefix} {addr:06X}  {w0:04X}      DC.W ${w0:04X}"
                    col = (1.0, 0.92, 0.35, 1.0) if is_pc else ((1.0, 0.42, 0.42, 1.0) if has_bp else (0.85, 0.9, 0.95, 1.0))
                    imgui.push_style_color(imgui.Col_.text, imgui.ImVec4(*col))
                    clicked, _ = imgui.selectable(f"{line_txt}##dasm68k_{row_i}_{addr}", is_pc)
                    imgui.pop_style_color()
                    if clicked:
                        if has_bp:
                            self.dbg_breakpoints.pop(addr, None)
                        else:
                            self.dbg_breakpoints[addr] = True
                    addr = (addr + 2) & 0xFFFFFF
        imgui.end_child()

        imgui.same_line(0.0, 0.0)
        imgui.invisible_button("##DbgVertSplitter", imgui.ImVec2(splitter_w, mid_h))
        if imgui.is_item_active():
            self.dbg_right_w -= imgui.get_io().mouse_delta.x
            self.dbg_right_w = max(210.0, min(avail_w - bp_w - bp_gap - 220.0 - splitter_w, self.dbg_right_w))
        if imgui.is_item_hovered() or imgui.is_item_active():
            imgui.set_mouse_cursor(imgui.MouseCursor_.resize_ew)
            sp_min = imgui.get_item_rect_min()
            sp_max = imgui.get_item_rect_max()
            imgui.get_window_draw_list().add_line(
                imgui.ImVec2((sp_min.x + sp_max.x) * 0.5, sp_min.y + 4.0),
                imgui.ImVec2((sp_min.x + sp_max.x) * 0.5, sp_max.y - 4.0),
                imgui.get_color_u32(self._theme_accent()),
                2.0,
            )
        imgui.same_line(0.0, 0.0)

        if imgui.begin_child("DbgStatusPane", imgui.ImVec2(right_w, mid_h), imgui.ChildFlags_.borders):
            if has_gb_telem and imgui.begin_tab_bar("DbgRightTabs"):
                show_status_tab = imgui.begin_tab_item("Status")[0]
                if show_status_tab:
                    imgui.end_tab_item()
                show_io_tab = imgui.begin_tab_item("I/O Regs")[0]
                if show_io_tab:
                    imgui.end_tab_item()
                imgui.end_tab_bar()
            else:
                imgui.text_colored(self._theme_accent(), "Status")
                imgui.separator()
                show_io_tab = False
            if has_gb_telem and show_io_tab:
                io_filt = getattr(self, "_dbg_io_filter", "")
                imgui.set_next_item_width(max(80.0, imgui.get_content_region_avail().x - 68.0))
                _, io_filt = imgui.input_text_with_hint("##DbgIoFilt", "Filter (LCD, NR, JOY)", io_filt)
                self._dbg_io_filter = io_filt
                imgui.same_line()
                io_wave = getattr(self, "_dbg_io_show_wave", False)
                _, io_wave = imgui.checkbox("WAV", io_wave)
                self._dbg_io_show_wave = io_wave
                io_buf = None
                sl_fn = getattr(self.core, "mem_read_slice", None)
                if sl_fn is not None and getattr(self.core, "game_loaded", False):
                    got_io = sl_fn(0xFF00, 0x100)
                    if got_io is not None and len(got_io) == 0x100:
                        io_buf = bytes(got_io)
                fq = io_filt.strip().lower()
                tflags_io = imgui.TableFlags_.borders_inner_h | imgui.TableFlags_.row_bg | imgui.TableFlags_.scroll_y | imgui.TableFlags_.sizing_fixed_fit
                if imgui.begin_table("DbgIoRegsTbl", 4, tflags_io):
                    imgui.table_setup_scroll_freeze(0, 1)
                    imgui.table_setup_column("Addr")
                    imgui.table_setup_column("Name")
                    imgui.table_setup_column("Hex")
                    imgui.table_setup_column("Bits", imgui.TableColumnFlags_.width_stretch)
                    imgui.table_headers_row()
                    for ra in sorted(GB_HW_REGS):
                        if not io_wave and 0xFF30 <= ra <= 0xFF3F:
                            continue
                        hn, ha, hm, hd, hb = GB_HW_REGS[ra]
                        if fq and fq not in f"{ra:04x}" and fq not in hn.lower() and fq not in hd.lower():
                            continue
                        rv = io_buf[ra - 0xFF00] if io_buf is not None else self._dbg_read_byte(ra)
                        imgui.table_next_row()
                        imgui.table_next_column()
                        imgui.selectable(f"${ra:04X}##io_{ra}", False, imgui.SelectableFlags_.span_all_columns.value)
                        if imgui.is_item_hovered():
                            imgui.begin_tooltip()
                            imgui.push_text_wrap_pos(420.0)
                            imgui.text_colored((0.45, 0.95, 0.65, 1.0), f"${ra:04X} {hn}  [{ha} | {hm}]  val=${rv:02X} ({rv:08b})")
                            imgui.text_wrapped(hd)
                            for dl in decode_gb_hw_live(ra, rv):
                                imgui.text_colored((1.0, 0.88, 0.42, 1.0), f"  {dl}")
                            for bl in hb:
                                imgui.text_disabled(f"  {bl}")
                            imgui.pop_text_wrap_pos()
                            imgui.end_tooltip()
                        imgui.table_next_column()
                        imgui.text_colored(self._theme_accent(), hn)
                        imgui.table_next_column()
                        imgui.text(f"${rv:02X}")
                        imgui.table_next_column()
                        imgui.text_disabled(f"{rv:08b}")
                    imgui.end_table()
            elif has_gb_telem:
                raw = bytes(telem[:32])
                _hr = self._pyboy_last_hook_regs
                if _hr:
                    _hp = _hr.get("PC", 0); _ha = _hr.get("AF", 0); _hb = _hr.get("BC", 0)
                    _hd = _hr.get("DE", 0); _hh = _hr.get("HL", 0); _hs = _hr.get("SP", 0)
                    imgui.text_colored((1.0, 0.78, 0.28, 1.0), f"Hook Hit @ PC:{_hp:04X}")
                    imgui.same_line()
                    if imgui.small_button("x##clrhook"):
                        self._pyboy_last_hook_regs = None
                    imgui.text_disabled(f"AF:{_ha:04X} BC:{_hb:04X} DE:{_hd:04X}")
                    imgui.text_disabled(f"HL:{_hh:04X} SP:{_hs:04X}")
                    imgui.separator()
                pc = int.from_bytes(raw[0:2], "little")
                sp = int.from_bytes(raw[2:4], "little")
                af = int.from_bytes(raw[4:6], "little")
                bc = int.from_bytes(raw[6:8], "little")
                de = int.from_bytes(raw[8:10], "little")
                hl = int.from_bytes(raw[10:12], "little")
                lcdc, stat, scy, scx, ly, lyc = raw[16:22]
                can_edit_reg = hasattr(self.core, "reg_write") and getattr(self.core, "game_loaded", False)
                if can_edit_reg:
                    drafts = getattr(self, "_dbg_reg_draft", None)
                    if drafts is None:
                        drafts = {}
                        self._dbg_reg_draft = drafts
                    def _reg_field(rname: str, cur_val: int, width: int, mask: int) -> None:
                        fmt_v = f"{cur_val & mask:0{width}X}"
                        buf = drafts.get(rname, fmt_v)
                        imgui.text(f"{rname}:")
                        imgui.same_line(0.0, 3.0)
                        imgui.set_next_item_width(30.0 if width == 2 else 46.0)
                        ch, new_s = imgui.input_text(f"##reg_{rname}", buf, imgui.InputTextFlags_.chars_hexadecimal.value | imgui.InputTextFlags_.enter_returns_true.value)
                        if imgui.is_item_active():
                            drafts[rname] = new_s
                        else:
                            drafts.pop(rname, None)
                        if ch:
                            try:
                                w_val = int(new_s.strip() or "0", 16) & mask
                                if self.core.reg_write(rname, w_val):
                                    self.dbg_status_msg = f"Set {rname}=${w_val:0{width}X}"
                                drafts.pop(rname, None)
                            except ValueError:
                                pass
                    if imgui.begin_table("DbgRegEditTbl", 3, imgui.TableFlags_.sizing_fixed_fit):
                        imgui.table_next_row()
                        imgui.table_next_column(); _reg_field("A", af >> 8, 2, 0xFF)
                        imgui.table_next_column(); _reg_field("F", af & 0xF0, 2, 0xF0)
                        imgui.table_next_column(); _reg_field("PC", pc, 4, 0xFFFF)
                        imgui.table_next_row()
                        imgui.table_next_column(); _reg_field("B", bc >> 8, 2, 0xFF)
                        imgui.table_next_column(); _reg_field("C", bc & 0xFF, 2, 0xFF)
                        imgui.table_next_column(); _reg_field("SP", sp, 4, 0xFFFF)
                        imgui.table_next_row()
                        imgui.table_next_column(); _reg_field("D", de >> 8, 2, 0xFF)
                        imgui.table_next_column(); _reg_field("E", de & 0xFF, 2, 0xFF)
                        imgui.table_next_column(); _reg_field("HL", hl, 4, 0xFFFF)
                        imgui.end_table()
                    imgui.text_disabled(f"H: {hl >> 8:02X}   L: {hl & 0xFF:02X}")
                    imgui.text_disabled(f"AF:{af & 0xFFF0:04X}  BC:{bc:04X}  DE:{de:04X}")
                    imgui.text_disabled("(Enter in box to write reg)")
                    imgui.separator()
                    f_cur = af & 0xF0
                    for fi, (flbl, fbit) in enumerate((("Z", 0x80), ("N", 0x40), ("H", 0x20), ("C", 0x10))):
                        if fi > 0:
                            imgui.same_line(0.0, 6.0)
                        f_chg, f_on = imgui.checkbox(f"{flbl}##dbg_f_{flbl}", bool(f_cur & fbit))
                        if f_chg:
                            nf = ((f_cur | fbit) if f_on else (f_cur & ~fbit)) & 0xF0
                            if self.core.reg_write("F", nf):
                                self.dbg_status_msg = f"Set F=${nf:02X}"
                else:
                    imgui.text(f"A: {af >> 8:02X}   F: {af & 0xFF:02X}   PC: {pc:04X}")
                    imgui.text(f"B: {bc >> 8:02X}   C: {bc & 0xFF:02X}   SP: {sp:04X}")
                    imgui.text(f"D: {de >> 8:02X}   E: {de & 0xFF:02X}")
                    imgui.text(f"H: {hl >> 8:02X}   L: {hl & 0xFF:02X}")
                    imgui.separator()
                    f_z = "Z" if (af & 0x80) else "-"
                    f_n = "N" if (af & 0x40) else "-"
                    f_h = "H" if (af & 0x20) else "-"
                    f_c = "C" if (af & 0x10) else "-"
                    imgui.text(f"Flags: [{f_z}] [{f_n}] [{f_h}] [{f_c}]")
                imgui.separator()
                def _gb_hw_tip(*entries: tuple[int, int]) -> None:
                    if not imgui.is_item_hovered():
                        return
                    imgui.begin_tooltip()
                    imgui.push_text_wrap_pos(420.0)
                    for idx_e, (ra, rv) in enumerate(entries):
                        hi = get_gb_hw_reg(ra)
                        if hi is None:
                            continue
                        if idx_e > 0:
                            imgui.separator()
                        hn, ha, hm, hd, hb = hi
                        imgui.text_colored((0.45, 0.95, 0.65, 1.0), f"${ra:04X} {hn}  [{ha} | {hm}]  val=${rv:02X} ({rv:08b})")
                        imgui.text_wrapped(hd)
                        for dl in decode_gb_hw_live(ra, rv):
                            imgui.text_colored((1.0, 0.88, 0.42, 1.0), f"  {dl}")
                        for bl in hb:
                            imgui.text_disabled(f"  {bl}")
                    imgui.pop_text_wrap_pos()
                    imgui.end_tooltip()
                imgui.text(f"Scanline (LY): {ly:3d} (${ly:02X})")
                _gb_hw_tip((0xFF44, ly))
                imgui.text(f"LYC: {lyc:3d}  Mode: {stat & 3}")
                _gb_hw_tip((0xFF45, lyc), (0xFF41, stat))
                imgui.text(f"LCDC: ${lcdc:02X}  STAT: ${stat:02X}")
                _gb_hw_tip((0xFF40, lcdc), (0xFF41, stat))
                imgui.text(f"Scroll: ({scx}, {scy})")
                _gb_hw_tip((0xFF43, scx), (0xFF42, scy))
                imgui.text(f"IE: ${raw[29]:02X}   IF: ${raw[28]:02X}")
                _gb_hw_tip((0xFFFF, raw[29]), (0xFF0F, raw[28]))
                rb_v = self._gb_rom_bank()
                imgui.text(f"Speed: {'1x DMG' if raw[30] == 0xFF else ('2x CGB' if raw[30] & 0x80 else '1x Normal')}   Bank: ${rb_v:02X}")
                _gb_hw_tip((0xFF4D, raw[30]))
                joyp_v = self._dbg_read_byte(0xFF00)
                imgui.text(f"JOYP ($FF00): ${joyp_v:02X}")
                _gb_hw_tip((0xFF00, joyp_v))
                imgui.separator()
                imgui.text_colored(self._theme_accent(), "Call Stack (SP)")
                for s_off in range(0, 12, 2):
                    s_addr = (sp + s_off) & 0xFFFF
                    ret_addr = self._dbg_read_byte(s_addr) | (self._dbg_read_byte((s_addr + 1) & 0xFFFF) << 8)
                    stk_sym = self._dbg_sym_label(ret_addr)
                    stk_lbl = f"${s_addr:04X}: -> ${ret_addr:04X}" + (f" ; {stk_sym}" if stk_sym else "")
                    if imgui.selectable(f"{stk_lbl}##stk_{s_off}", False)[0]:
                        self.dbg_view_addr = ret_addr
                        self.dbg_goto_addr = f"{ret_addr:04X}"
                        self.dbg_follow_pc = False
            elif m68k:
                for i in range(8):
                    imgui.text(f"D{i}: {m68k.get(f'D{i}', 0):08X}  A{i}: {m68k.get(f'A{i}', 0):08X}")
                imgui.separator()
                imgui.text_colored((0.4, 0.95, 0.6, 1.0), f"PC: {m68k.get('PC', 0):06X}")
                imgui.text(f"SR: {m68k.get('SR', 0):04X}")
            else:
                imgui.text_disabled("Load a core/ROM to inspect registers.")
        imgui.end_child()


        imgui.end()

    def _render_ram_tools_window(self) -> None:
        imgui.set_next_window_size((680.0, 520.0), imgui.Cond_.first_use_ever)
        opened, self.show_ram_tools = imgui.begin("RAM Watch & Scanner###RamToolsWin", self.show_ram_tools)
        if opened:
            is_gb = self.core is not None and "pyboy" in getattr(self.core, "core_name", "").lower()
            self._dbg_sync_rom_and_profile()
            if imgui.begin_tab_bar("DbgLeftBottomTabs"):
             if imgui.begin_tab_item("Watch")[0]:
              imgui.set_next_item_width(88.0)
              _, self.dbg_watch_name = imgui.input_text_with_hint("##WName", "Label", self.dbg_watch_name)
              imgui.same_line()
              imgui.set_next_item_width(68.0)
              _, self.dbg_watch_addr = imgui.input_text_with_hint(
                  "##WAddr", "Hex$", self.dbg_watch_addr, imgui.InputTextFlags_.chars_hexadecimal
              )
              imgui.same_line()
              imgui.set_next_item_width(58.0)
              _, self.dbg_watch_size = imgui.combo("##WSize", self.dbg_watch_size, ["8b", "16b", "32b"])
              imgui.same_line()
              if imgui.button("+##WAdd") and self.dbg_watch_addr.strip():
                  try:
                      w_addr = int(self.dbg_watch_addr.strip(), 16)
                      w_lbl = self.dbg_watch_name.strip() or f"${w_addr:X}"
                      self.dbg_watches.append({
                          "name": w_lbl,
                          "addr": w_addr,
                          "size": self.dbg_watch_size,
                          "break_change": False,
                          "last_val": self._dbg_read_val(w_addr, self.dbg_watch_size),
                      })
                      self.dbg_watch_name = ""
                      self.dbg_watch_addr = ""
                  except ValueError:
                      pass

              if imgui.begin_table("DbgWatchTbl", 6, imgui.TableFlags_.borders_inner_h | imgui.TableFlags_.row_bg):
                  imgui.table_setup_column("Name")
                  imgui.table_setup_column("Addr")
                  imgui.table_setup_column("Value")
                  imgui.table_setup_column("Brk", imgui.TableColumnFlags_.width_fixed, 34.0)
                  imgui.table_setup_column("RW", imgui.TableColumnFlags_.width_fixed, 34.0)
                  imgui.table_setup_column("##DelW", imgui.TableColumnFlags_.width_fixed, 24.0)
                  imgui.table_headers_row()
                  del_idx = -1
                  for idx, w in enumerate(self.dbg_watches):
                      val = self._dbg_read_val(w["addr"], w["size"])
                      w["last_val"] = val
                      width = (2, 4, 8)[w["size"]]
                      w_name = w["name"]
                      w_addr = w["addr"]
                      imgui.table_next_row()
                      imgui.table_next_column(); imgui.text(w_name)
                      imgui.table_next_column(); imgui.text_disabled(f"${w_addr:X}")
                      imgui.table_next_column(); imgui.text(f"${val:0{width}X} ({val})")
                      imgui.table_next_column()
                      _, w["break_change"] = imgui.checkbox(f"##wb_{idx}", w["break_change"])
                      imgui.table_next_column()
                      _wm = int(w.get("wp_mode", 0)) & 3
                      _wl = ("-", "R", "W", "RW")[_wm]
                      if imgui.small_button(f"{_wl}##wp_{idx}"):
                          w["wp_mode"] = (2, 0, 3, 1)[_wm]
                          self._dbg_save_profile()
                          self._sync_pyboy_watchpoints()
                      if imgui.is_item_hovered():
                          imgui.set_tooltip("Mid-frame data breakpoint (click: - -> W -> RW -> R)")
                      imgui.table_next_column()
                      if imgui.small_button(f"x##wd_{idx}"):
                          del_idx = idx
                  if del_idx >= 0:
                      self.dbg_watches.pop(del_idx)
                      self._dbg_save_profile()
                  imgui.end_table()
              imgui.end_tab_item()
             if imgui.begin_tab_item("Memory Search")[0]:
              core_l = getattr(self.core, "core_name", "").lower()
              is_md = any(k in core_l for k in ("genesis", "picodrive", "vyper"))
              is_le = is_gb or any(k in core_l for k in ("snes", "mgba", "gba", "nes", "fceumm", "mesen", "pcsx", "mednafen_psx"))
              endian_s = "little" if is_le else "big"

              scan_regions = (
                  ["WRAM ($C000-$DFFF)", "SRAM ($A000-$BFFF)", "HRAM ($FF80-$FFFE)", "VRAM ($8000-$9FFF)", "Custom Range"]
                  if is_gb
                  else ["WRAM", "SRAM"]
              )
              scan_reg = min(len(scan_regions) - 1, max(0, int(getattr(self, "_dbg_scan_region", 0))))
              scan_mode = min(1, max(0, int(getattr(self, "_dbg_scan_mode", 0))))
              scan_start_s = getattr(self, "_dbg_scan_start", "C000")
              scan_end_s = getattr(self, "_dbg_scan_end", "DFFF")

              imgui.set_next_item_width(165.0)
              reg_chg, scan_reg = imgui.combo("##ScanReg", scan_reg, scan_regions)
              self._dbg_scan_region = scan_reg
              if reg_chg:
                  self.dbg_scan_results = None

              imgui.same_line()
              imgui.set_next_item_width(72.0)
              _, self.dbg_scan_val = imgui.input_text("##ScanVal", self.dbg_scan_val)

              imgui.same_line()
              imgui.set_next_item_width(54.0)
              sz_chg, self.dbg_scan_size = imgui.combo("##ScanSz", min(2, max(0, int(self.dbg_scan_size))), ["8b", "16b", "32b"])
              if sz_chg:
                  self.dbg_scan_results = None

              imgui.same_line()
              imgui.set_next_item_width(58.0)
              md_chg, scan_mode = imgui.combo("##ScanMode", scan_mode, ["INT", "BCD"])
              self._dbg_scan_mode = scan_mode
              if md_chg:
                  self.dbg_scan_results = None

              imgui.same_line()
              if imgui.button("Reset##ScanReset"):
                  self.dbg_scan_results = None

              if is_gb and scan_reg == 4:
                  imgui.text("Range $")
                  imgui.same_line(0.0, 2.0)
                  imgui.set_next_item_width(58.0)
                  s_chg, scan_start_s = imgui.input_text("##ScanStart", scan_start_s, imgui.InputTextFlags_.chars_hexadecimal.value)
                  imgui.same_line()
                  imgui.text("to $")
                  imgui.same_line(0.0, 2.0)
                  imgui.set_next_item_width(58.0)
                  e_chg, scan_end_s = imgui.input_text("##ScanEnd", scan_end_s, imgui.InputTextFlags_.chars_hexadecimal.value)
                  self._dbg_scan_start = scan_start_s
                  self._dbg_scan_end = scan_end_s
                  if s_chg or e_chg:
                      self.dbg_scan_results = None

              step_b = (1, 2, 4)[min(2, max(0, int(self.dbg_scan_size)))]
              stride = 1 if is_gb else step_b
              base_ram = 0xC000 if is_gb else (0xFF0000 if is_md else 0x0000)
              scan_buf = b""

              if is_gb:
                  slice_fn = getattr(self.core, "mem_read_slice", None)
                  if scan_reg == 0:
                      base_ram, span_len = 0xC000, 0x2000
                  elif scan_reg == 1:
                      base_ram, span_len = 0xA000, 0x2000
                  elif scan_reg == 2:
                      base_ram, span_len = 0xFF80, 0x007F
                  elif scan_reg == 3:
                      base_ram, span_len = 0x8000, 0x2000
                  else:
                      try:
                          r0 = min(0xFFFF, max(0, int(scan_start_s.strip() or "0", 16)))
                          r1 = min(0xFFFF, max(r0, int(scan_end_s.strip() or "FFFF", 16)))
                      except ValueError:
                          r0, r1 = 0xC000, 0xDFFF
                      base_ram, span_len = r0, (r1 - r0 + 1)

                  if slice_fn is not None and getattr(self.core, "game_loaded", False):
                      got = slice_fn(base_ram, span_len)
                      if got is not None:
                          scan_buf = bytes(got)
                  if not scan_buf:
                      if scan_reg == 0 and self.hw.get("wram") is not None:
                          scan_buf = bytes(self.hw.get("wram"))
                      elif scan_reg == 1 and self.hw.get("sram") is not None:
                          scan_buf = bytes(self.hw.get("sram"))
                      elif scan_reg == 3 and self.hw.get("vram") is not None:
                          scan_buf = bytes(self.hw.get("vram"))
              else:
                  key = "sram" if scan_reg == 1 else "wram"
                  mv = self.hw.get(key)
                  scan_buf = bytes(mv) if mv is not None else b""
                  base_ram = 0x0000 if key == "sram" else (0xFF0000 if is_md else 0x0000)

              def _dec_scan(off: int) -> int | None:
                  if off < 0 or off + step_b > len(scan_buf):
                      return None
                  chunk = scan_buf[off : off + step_b]
                  if scan_mode == 1:
                      val = 0
                      seq = reversed(chunk) if endian_s == "little" else chunk
                      for by in seq:
                          hi, lo = (by >> 4) & 0x0F, by & 0x0F
                          if hi > 9 or lo > 9:
                              return None
                          val = val * 100 + hi * 10 + lo
                      return val
                  return int.from_bytes(chunk, endian_s)

              def _run_scan(op: str, need_val: bool = True, need_prev: bool = False) -> None:
                  if need_prev and self.dbg_scan_results is None:
                      return
                  if op == "snap" and len(scan_buf) > 0x200000:
                      return
                  target_v = 0
                  if need_val:
                      try:
                          txt = self.dbg_scan_val.strip()
                          target_v = int(txt, 10) if scan_mode == 1 else int(txt, 0)
                      except ValueError:
                          return
                  hits: list[tuple[int, int]] = []
                  if self.dbg_scan_results is None:
                      max_off = len(scan_buf) - step_b + 1
                      for off in range(0, max(0, max_off), stride):
                          v = _dec_scan(off)
                          if v is None:
                              continue
                          ok = (
                              op == "snap"
                              or (op == "==" and v == target_v)
                              or (op == "!=" and v != target_v)
                              or (op == ">" and v > target_v)
                              or (op == ">=" and v >= target_v)
                              or (op == "<" and v < target_v)
                              or (op == "<=" and v <= target_v)
                          )
                          if ok:
                              hits.append((base_ram + off, v))
                  else:
                      for addr_h, old_v in self.dbg_scan_results:
                          v = _dec_scan(addr_h - base_ram)
                          if v is None:
                              continue
                          ok = (
                              op == "snap"
                              or (op == "==" and v == target_v)
                              or (op == "!=" and v != target_v)
                              or (op == ">" and v > target_v)
                              or (op == ">=" and v >= target_v)
                              or (op == "<" and v < target_v)
                              or (op == "<=" and v <= target_v)
                              or (op == "chg" and v != old_v)
                              or (op == "same" and v == old_v)
                              or (op == "inc" and v > old_v)
                              or (op == "dec" and v < old_v)
                          )
                          if ok:
                              hits.append((addr_h, v))
                  self.dbg_scan_results = hits

              for i_b, (lbl, op) in enumerate((("Exact", "=="), ("!=", "!="), (">", ">"), (">=", ">="), ("<", "<"), ("<=", "<="))):
                  if i_b > 0:
                      imgui.same_line()
                  if imgui.button(f"{lbl}##sc_{i_b}"):
                      _run_scan(op, need_val=True, need_prev=False)
              imgui.same_line()
              if imgui.button("Snapshot##sc_snap"):
                  self.dbg_scan_results = None
                  _run_scan("snap", need_val=False, need_prev=False)

              has_prev = self.dbg_scan_results is not None
              imgui.begin_disabled(not has_prev)
              for i_d, (lbl, op) in enumerate((("Changed", "chg"), ("Unchanged", "same"), ("Increased", "inc"), ("Decreased", "dec"))):
                  if i_d > 0:
                      imgui.same_line()
                  if imgui.button(f"{lbl}##scd_{i_d}"):
                      _run_scan(op, need_val=False, need_prev=True)
              imgui.end_disabled()

              res_count = (max(0, len(scan_buf) - step_b + 1) // max(1, stride)) if self.dbg_scan_results is None else len(self.dbg_scan_results)
              end_addr = base_ram + max(0, len(scan_buf) - 1)
              mode_lbl = "BCD" if scan_mode == 1 else "INT"
              imgui.text_disabled(f"Matches: {res_count} | ${base_ram:04X}-${end_addr:04X} | {mode_lbl} {step_b * 8}b")
              if self.dbg_scan_results:
                  if imgui.begin_child("ScanHitsScroll", imgui.ImVec2(0.0, 0.0), True):
                      for addr_h, old_v in self.dbg_scan_results[:80]:
                          cur_v = _dec_scan(addr_h - base_ram)
                          if cur_v is None:
                              continue
                          disp_v = f"{cur_v} (BCD)" if scan_mode == 1 else f"{cur_v} (${cur_v:X})"
                          imgui.text(f"${addr_h:04X}: {disp_v} [prev: {old_v}]")
                          imgui.same_line()
                          if imgui.small_button(f"+Watch##sw_{addr_h}"):
                              self.dbg_watches.append({"name": f"Scan_${addr_h:X}", "addr": addr_h, "size": min(2, max(0, int(self.dbg_scan_size))), "break_change": False, "last_val": cur_v})
                              self._dbg_save_profile()
                  imgui.end_child()
              imgui.end_tab_item()
             if imgui.begin_tab_item("Script Hook")[0]:
              scripts_dir = _vd_cfg_dir() / "scripts"
              if not getattr(self, "_dbg_scripts_seeded", False):
                  self._dbg_scripts_seeded = True
                  try:
                      scripts_dir.mkdir(parents=True, exist_ok=True)
                      starters = {
                          "01_oam_hitboxes_hud.py": "\n".join([
                              "def on_frame():",
                              "    p = ppu()",
                              "    h = 16 if (p and (p['lcdc'] & 4)) else 8",
                              "    if p: draw_text(2, 2, f'LY:{p[\"ly\"]:03d} SCX:{p[\"scx\"]} SCY:{p[\"scy\"]}', '#55FFFF')",
                              "    for i in range(40):",
                              "        s = oam(i)",
                              "        if s and s['visible']:",
                              "            draw_rect(s['x'], s['y'], 8, h, '#00FF66', 1.5)",
                              "            draw_text(s['x'], max(0, s['y'] - 7), f'{s[\"tile\"]:02X}', '#FFEE55')",
                          ]) + "\n",
                          "02_midframe_bgp_race.py": "\n".join([
                              "prev_bgp = None",
                              "def on_frame():",
                              "    global prev_bgp",
                              "    p = ppu()",
                              "    r = regs()",
                              "    if not p: return",
                              "    if prev_bgp is not None and p['bgp'] != prev_bgp and p['ly'] < 144:",
                              "        pause(f'BGP changed mid-frame @ LY={p[\"ly\"]}, PC=${r[\"pc\"]:04X}')",
                              "    prev_bgp = p['bgp']",
                          ]) + "\n",
                          "03_oam0_tracker.py": "\n".join([
                              "def on_frame():",
                              "    s0 = oam(0)",
                              "    if s0 and frame() % 30 == 0:",
                              "        log(f'OAM#0 pos=({s0[\"x\"]},{s0[\"y\"]}) tile=${s0[\"tile\"]:02X} pal={s0[\"pal\"]}')",
                          ]) + "\n",
                      }
                      for fname, body in starters.items():
                          fp = scripts_dir / fname
                          if not fp.exists():
                              fp.write_text(body, encoding="utf-8")
                  except Exception:
                      pass
              script_files = sorted([f for f in scripts_dir.glob("*") if f.suffix.lower() in (".py", ".lua")]) if scripts_dir.exists() else []
              if script_files:
                  labels = [f.name for f in script_files]
                  sel_p = min(len(labels) - 1, max(0, getattr(self, "_dbg_script_preset_idx", 0)))
                  imgui.set_next_item_width(max(130.0, imgui.get_content_region_avail().x - 165.0))
                  _, self._dbg_script_preset_idx = imgui.combo("##DbgScriptPreset", sel_p, labels)
                  imgui.same_line()
                  if imgui.button("Run##DbgPresetRun"):
                      self.script_engine.load_script(str(script_files[self._dbg_script_preset_idx]))
                  imgui.same_line()
                  if imgui.button("Edit##DbgPresetEdit"):
                      chosen = script_files[self._dbg_script_preset_idx]
                      self._script_path_input = str(chosen)
                      self._live_script_buf = chosen.read_text(encoding="utf-8", errors="replace")
                      self.show_coop_script = True
              if self.script_engine.on_frame_cb is not None:
                  imgui.same_line()
                  if imgui.button("Stop##DbgPresetStop"):
                      self.script_engine.unload_script()
              imgui.text_disabled(f"Dir: {scripts_dir} (auto hot-reloads on save)")
              if self.script_engine.last_error:
                  imgui.text_colored((1.0, 0.45, 0.45, 1.0), self.script_engine.last_error.splitlines()[-1])
              for lg in self.script_engine.logs[-5:]:
                  imgui.text_wrapped(lg)
              imgui.end_tab_item()
            imgui.end_tab_bar()
        imgui.end()

    def _render_cpu_vdp_window(self) -> None:
        imgui.set_next_window_size((640.0, 520.0), imgui.Cond_.first_use_ever)
        is_gb_win = self.core is not None and "pyboy" in getattr(self.core, "core_name", "").lower()
        win_title = (
            "CPU / PPU & Palette Inspector###CpuVdpInspectorWin"
            if is_gb_win
            else "CPU / VDP & CRAM Inspector###CpuVdpInspectorWin"
        )
        opened, self.show_cpu_vdp = imgui.begin(win_title, self.show_cpu_vdp)
        if opened:
            is_gb = self.core is not None and "pyboy" in getattr(self.core, "core_name", "").lower()
            if is_gb:
                self._render_gb_cpu_ppu_contents()
                imgui.end()
                return
            # --- 68K Registers ---
            if imgui.collapsing_header(
                "Motorola 68000 Registers", imgui.TreeNodeFlags_.default_open
            ):
                m68k = self._read_m68k_regs()
                if not m68k:
                    imgui.text_disabled("68K CPU context unavailable.")
                else:
                    if imgui.begin_table("M68KTable", 4, imgui.TableFlags_.borders_inner_v):
                        for i in range(8):
                            imgui.table_next_row()
                            imgui.table_next_column()
                            imgui.text(f"D{i}: {m68k.get(f'D{i}', 0):08X}")
                            imgui.table_next_column()
                            imgui.text(f"A{i}: {m68k.get(f'A{i}', 0):08X}")
                            imgui.table_next_column()
                            if i == 0:
                                imgui.text_colored(
                                    (0.4, 0.95, 0.6, 1.0), f"PC: {m68k.get('PC', 0):06X}"
                                )
                            elif i == 1:
                                sr = m68k.get("SR", 0)
                                flags_str = (
                                    f"{'T' if sr & 0x8000 else '-'}"
                                    f"{'S' if sr & 0x2000 else '-'}"
                                    f" I{(sr >> 8) & 7} "
                                    f"{'X' if sr & 0x10 else '-'}"
                                    f"{'N' if sr & 0x08 else '-'}"
                                    f"{'Z' if sr & 0x04 else '-'}"
                                    f"{'V' if sr & 0x02 else '-'}"
                                    f"{'C' if sr & 0x01 else '-'}"
                                )
                                imgui.text(f"SR: {sr:04X} ({flags_str})")
                            elif i == 2 and "USP" in m68k:
                                imgui.text(f"USP: {m68k['USP']:08X}")
                            elif i == 3 and "ISP" in m68k:
                                imgui.text(f"ISP: {m68k['ISP']:08X}")
                            imgui.table_next_column()
                        imgui.end_table()

            # --- Z80 Registers ---
            if imgui.collapsing_header("Zilog Z80 Registers", imgui.TreeNodeFlags_.default_open):
                z80 = self._read_z80_regs()
                if not z80:
                    imgui.text_disabled("Z80 context unavailable.")
                else:
                    if imgui.begin_table("Z80Table", 4):
                        pairs = [
                            ("PC", z80.get("PC", 0), 4),
                            ("SP", z80.get("SP", 0), 4),
                            ("AF", z80.get("AF", 0), 4),
                            ("BC", z80.get("BC", 0), 4),
                            ("DE", z80.get("DE", 0), 4),
                            ("HL", z80.get("HL", 0), 4),
                            ("BANK", z80.get("BANK", 0), 6),
                            ("BUSREQ", z80.get("BUSREQ", 0), 1),
                        ]
                        for idx, (label, val, width) in enumerate(pairs):
                            if idx % 4 == 0:
                                imgui.table_next_row()
                            imgui.table_next_column()
                            imgui.text(f"{label}: {val:0{width}X}")
                        imgui.end_table()

            # --- VDP Registers ---
            if imgui.collapsing_header(
                "VDP Registers ($00-$17)", imgui.TreeNodeFlags_.default_open
            ):
                vregs = self._read_vdp_regs()
                if not vregs:
                    imgui.text_disabled("VDP register state unavailable.")
                else:
                    if imgui.begin_table("VDPRegTable", 6, imgui.TableFlags_.borders_inner_h):
                        for i in range(len(vregs)):
                            if i % 6 == 0:
                                imgui.table_next_row()
                            imgui.table_next_column()
                            imgui.text(f"${i:02X}: {vregs[i]:02X}")
                        imgui.end_table()

            # --- CRAM 64-Color Palette ---
            if imgui.collapsing_header(
                "CRAM Live Palette (4x16)", imgui.TreeNodeFlags_.default_open
            ):
                cram = self._read_cram_words()
                if not cram:
                    imgui.text_disabled("CRAM palette unavailable.")
                else:
                    for pal in range(4):
                        imgui.text(f"Pal {pal}:")
                        imgui.same_line()
                        for col_idx in range(16):
                            idx = pal * 16 + col_idx
                            word = cram[idx] if idx < len(cram) else 0
                            # Genesis 9-bit BGR: 0000 BBB0 GGG0 RRR0
                            r3 = (word >> 1) & 0x7
                            g3 = (word >> 5) & 0x7
                            b3 = (word >> 9) & 0x7
                            r8 = (r3 * 255) // 7
                            g8 = (g3 * 255) // 7
                            b8 = (b3 * 255) // 7

                            imgui.color_button(
                                f"##cram_{idx}",
                                (r8 / 255.0, g8 / 255.0, b8 / 255.0, 1.0),
                                imgui.ColorEditFlags_.no_tooltip,
                                (20.0, 20.0),
                            )
                            if imgui.is_item_hovered():
                                imgui.set_tooltip(
                                    f"CRAM[{idx}] (Pal {pal}, Color {col_idx})\n"
                                    f"Raw Word: 0x{word:04X}\n"
                                    f"RGB (8-bit): ({r8}, {g8}, {b8})  |  #{r8:02X}{g8:02X}{b8:02X}"
                                )
                            if col_idx < 15:
                                imgui.same_line(0.0, 3.0)
        imgui.end()

    # -------------------------------------------------------------------------
    # Floating Window 2: Live Memory Hex Viewer
    # -------------------------------------------------------------------------
    def _get_memory_slice(self, region: int, base: int, length: int) -> tuple[int, bytes]:
        """Returns (clamped_base_addr, byte_slice) for the selected memory region."""
        vdp = self.hw.get("vdp")
        bus = self.hw.get("bus")
        wram = self.hw.get("wram")
        z80 = self.hw.get("z80")
        sram = self.hw.get("sram")

        is_gb = self.core is not None and "pyboy" in getattr(self.core, "core_name", "").lower()
        if is_gb:
            vram_gb = self.hw.get("vram")
            telem = self.hw.get("gb_telemetry")
            if region == 0:
                addr = base if 0xC000 <= base <= 0xDFFF else (0xC000 | (base & 0x1FFF))
                addr = min(0xE000 - length, max(0xC000, addr))
                if wram is not None:
                    off = addr - 0xC000
                    raw = bytes(wram[off : off + length])
                    return addr, raw.ljust(length, b"\x00")
                return addr, b"\x00" * length
            if region == 1:
                addr = base if 0x8000 <= base <= 0x9FFF else (0x8000 | (base & 0x1FFF))
                addr = min(0xA000 - length, max(0x8000, addr))
                if vram_gb is not None:
                    off = addr - 0x8000
                    raw = bytes(vram_gb[off : off + length])
                    return addr, raw.ljust(length, b"\x00")
                return addr, b"\x00" * length
            if region == 2:
                addr = 0xFE00
                if telem is not None and len(telem) >= 224:
                    raw = bytes(telem[64:224])
                    return addr, raw[:length].ljust(length, b"\x00")
                return addr, b"\x00" * length
            if region in (4, 5, 6) and self.core is not None and hasattr(self.core, "mem_read_slice"):
                if region == 4:
                    addr = min(0x4000 - length, max(0, base & 0x3FFF))
                    raw = self.core.mem_read_slice(addr, length, bank=0)
                elif region == 5:
                    addr = 0xFF00
                    raw = self.core.mem_read_slice(0xFF00, length, bank=None)
                else:
                    addr = min(0x10000 - length, max(0, base & 0xFFFF))
                    raw = self.core.mem_read_slice(addr, length, bank=None)
                return addr, (raw if raw is not None else b"").ljust(length, b"\x00")
            addr = base if 0xA000 <= base <= 0xBFFF else (0xA000 | (base & 0x1FFF))
            if sram is not None:
                b = bytes(sram)
                if len(b) > 0:
                    off = min(max(0, len(b) - length), max(0, addr - 0xA000))
                    return 0xA000 + off, b[off : off + length].ljust(length, b"\x00")
            return 0xA000, b"\x00" * length

        # 0: 68K Work RAM ($FF0000 - $FFFFFF)
        if region == 0:
            addr = base if 0xFF0000 <= base <= 0xFFFFFF else (0xFF0000 | (base & 0xFFFF))
            addr = min(0xFFFFFF - length + 1, max(0xFF0000, addr))
            if wram is not None:
                off = addr & 0xFFFF
                raw = bytes(wram[off : off + length])
                return addr, raw.ljust(length, b"\x00")
            return addr, bytes(self._peek8(addr + i) for i in range(length))

        # 1: VDP VRAM (64 KB)
        if region == 1:
            addr = min(0x10000 - length, max(0, base & 0xFFFF))
            vram_obj = getattr(vdp, "vram", None) if vdp is not None else None
            if vram_obj is not None:
                raw = getattr(vram_obj, "buf", vram_obj)
                b = raw.tobytes() if hasattr(raw, "tobytes") else bytes(raw)
                return addr, b[addr : addr + length].ljust(length, b"\x00")
            return addr, b"\x00" * length

        # 2: Z80 RAM (8 KB)
        if region == 2:
            addr = min(0x2000 - length, max(0, base & 0x1FFF))
            zram = None
            for obj in (z80, bus):
                if obj is None:
                    continue
                for attr in ("ram", "z80_ram", "memory"):
                    if hasattr(obj, attr):
                        zram = getattr(obj, attr)
                        break
                if zram is not None:
                    break
            if zram is not None:
                b = zram.tobytes() if hasattr(zram, "tobytes") else bytes(zram)
                return addr, b[addr : addr + length].ljust(length, b"\x00")
            return addr, b"\x00" * length

        # 3: Cart SRAM
        addr = max(0, base)
        if sram is not None:
            b = sram.tobytes() if hasattr(sram, "tobytes") else bytes(sram)
            if len(b) > 0:
                addr = min(max(0, len(b) - length), addr)
                return addr, b[addr : addr + length].ljust(length, b"\x00")
        return addr, b"\x00" * length

    def _gb_is_cgb(self, t_bytes: bytes) -> bool:
        if len(t_bytes) >= 33 and t_bytes[32] == 1:
            return True
        if len(t_bytes) >= 31 and t_bytes[30] == 0xFF:
            return False
        if len(t_bytes) >= 352:
            bg, obj = t_bytes[224:288], t_bytes[288:352]
            return (any(bg) and not all(b == 0xFF for b in bg)) or (any(obj) and not all(b == 0xFF for b in obj))
        return False

    def _gb_dmg_lut(self) -> tuple[int, int, int, int]:
        return {
            "DMG Pea Soup": (0x8BAC0F, 0x779A0D, 0x306230, 0x0F380F),
            "Game Boy Light (EL)": (0x4EE2C0, 0x36B398, 0x1D6E5E, 0x0B332C),
            "BGB 0.3": (0xE0F8D0, 0x88C070, 0x346856, 0x081820),
            "Super Game Boy 1A": (0xF8E8C8, 0xD89048, 0xA82820, 0x301850),
            "Classic Green": (0x9BBC0F, 0x8BAC0F, 0x306230, 0x0F380F),
            "Pocket": (0xC4CFA1, 0x8B956D, 0x4D533C, 0x1F1F1F),
            "High Contrast": (0xF8F8F8, 0xA8A8A8, 0x505050, 0x080808),
            "Virtual Boy Red": (0xFF1E1E, 0xA80000, 0x520000, 0x0C0000),
        }.get(
            self.dynamic_core_options.get("pyboy_dmg_palette", "Default"),
            (0xE0F8D0, 0x88C070, 0x346856, 0x081820),
        )

    def _render_gb_cpu_ppu_contents(self) -> None:
        telem = self.hw.get("gb_telemetry")
        if telem is None or len(telem) < 32:
            imgui.text_disabled("Game Boy telemetry unavailable (boot a .gb/.gbc ROM).")
            return
        raw = bytes(telem[:32])
        pc = int.from_bytes(raw[0:2], "little")
        sp = int.from_bytes(raw[2:4], "little")
        af = int.from_bytes(raw[4:6], "little")
        bc = int.from_bytes(raw[6:8], "little")
        de = int.from_bytes(raw[8:10], "little")
        hl = int.from_bytes(raw[10:12], "little")
        flags = (
            f"{'Z' if af & 0x80 else '-'}"
            f"{'N' if af & 0x40 else '-'}"
            f"{'H' if af & 0x20 else '-'}"
            f"{'C' if af & 0x10 else '-'}"
        )
        if imgui.collapsing_header("Sharp LR35902 / SM83 CPU Registers", imgui.TreeNodeFlags_.default_open):
            if imgui.begin_table("SM83Table", 3, imgui.TableFlags_.borders_inner_v):
                rows_data = [
                    (f"AF: {af:04X} (A={af>>8:02X})", f"BC: {bc:04X}", f"PC: {pc:04X}"),
                    (f"DE: {de:04X}", f"HL: {hl:04X}", f"SP: {sp:04X}"),
                    (f"Flags: {flags}", f"IE ($FFFF): {raw[29]:02X}", f"IF ($FF0F): {raw[28]:02X}"),
                ]
                for c0, c1, c2 in rows_data:
                    imgui.table_next_row()
                    imgui.table_next_column(); imgui.text(c0)
                    imgui.table_next_column(); imgui.text(c1)
                    imgui.table_next_column(); imgui.text_colored((0.4, 0.95, 0.6, 1.0), c2)
                imgui.end_table()

        lcdc, stat, scy, scx, ly, lyc, dma, bgp, obp0, obp1, wy, wx = raw[16:28]
        key1, nr51 = raw[30], raw[31]
        if imgui.collapsing_header("Game Boy PPU & Audio I/O ($FF40-$FF4B)", imgui.TreeNodeFlags_.default_open):
            if imgui.begin_table("GBPPUTable", 4, imgui.TableFlags_.borders_inner_v):
                ppu_rows = [
                    (f"LCDC: {lcdc:02X}", f"STAT: {stat:02X}", f"LY: {ly:02X} ({ly})", f"LYC: {lyc:02X}"),
                    (f"SCX: {scx:02X} ({scx})", f"SCY: {scy:02X} ({scy})", f"WX: {wx:02X} ({wx})", f"WY: {wy:02X} ({wy})"),
                    (f"BGP: {bgp:02X}", f"OBP0: {obp0:02X}", f"OBP1: {obp1:02X}", f"DMA: {dma:02X}"),
                    (f"KEY1: {key1:02X} ({'DMG' if key1 == 0xFF else ('2x' if key1 & 0x80 else '1x')})", f"NR51: {nr51:02X}", f"BG: {'ON' if lcdc & 1 else 'OFF'}", f"OBJ: {'ON' if lcdc & 2 else 'OFF'}"),
                ]
                for r0, r1, r2, r3 in ppu_rows:
                    imgui.table_next_row()
                    imgui.table_next_column(); imgui.text(r0)
                    imgui.table_next_column(); imgui.text(r1)
                    imgui.table_next_column(); imgui.text(r2)
                    imgui.table_next_column(); imgui.text(r3)
                imgui.end_table()

        if imgui.collapsing_header("Live Palettes (DMG Registers & CGB CRAM)", imgui.TreeNodeFlags_.default_open):
            dmg_lut = {
                "DMG Pea Soup": (0x8BAC0F, 0x779A0D, 0x306230, 0x0F380F),
                "Game Boy Light (EL)": (0x4EE2C0, 0x36B398, 0x1D6E5E, 0x0B332C),
                "BGB 0.3": (0xE0F8D0, 0x88C070, 0x346856, 0x081820),
                "Super Game Boy 1A": (0xF8E8C8, 0xD89048, 0xA82820, 0x301850),
                "Classic Green": (0x9BBC0F, 0x8BAC0F, 0x306230, 0x0F380F),
                "Pocket": (0xC4CFA1, 0x8B956D, 0x4D533C, 0x1F1F1F),
                "High Contrast": (0xF8F8F8, 0xA8A8A8, 0x505050, 0x080808),
                "Virtual Boy Red": (0xFF1E1E, 0xA80000, 0x520000, 0x0C0000),
            }.get(self.dynamic_core_options.get("pyboy_dmg_palette", "Default"), (0xFFFFFF, 0xAAAAAA, 0x555555, 0x000000))

            for reg_label, reg_val in (("BGP ", bgp), ("OBP0", obp0), ("OBP1", obp1)):
                imgui.text(f"{reg_label} (${reg_val:02X}):")
                imgui.same_line()
                for c_idx in range(4):
                    shade = (reg_val >> (c_idx * 2)) & 0x03
                    rgb24 = dmg_lut[shade]
                    r8, g8, b8 = (rgb24 >> 16) & 0xFF, (rgb24 >> 8) & 0xFF, rgb24 & 0xFF
                    imgui.color_button(
                        f"##gb_dmg_{reg_label}_{c_idx}",
                        (r8 / 255.0, g8 / 255.0, b8 / 255.0, 1.0),
                        imgui.ColorEditFlags_.no_tooltip,
                        (20.0, 20.0),
                    )
                    if imgui.is_item_hovered():
                        imgui.set_tooltip(f"{reg_label}[{c_idx}] -> Shade {shade} (#{rgb24:06X})")
                    if c_idx < 3:
                        imgui.same_line(0.0, 4.0)

            full_t = bytes(telem)
            if self._gb_is_cgb(full_t) and len(full_t) >= 352 and any(full_t[224:352]):
                imgui.separator()
                for bank_lbl, base_off in (("GBC BG ", 224), ("GBC OBJ", 288)):
                    for pal_i in range(8):
                        imgui.text(f"{bank_lbl} {pal_i}:")
                        imgui.same_line()
                        for col_i in range(4):
                            off = base_off + pal_i * 8 + col_i * 2
                            w15 = full_t[off] | (full_t[off + 1] << 8)
                            r8 = ((w15 & 0x1F) * 255) // 31
                            g8 = (((w15 >> 5) & 0x1F) * 255) // 31
                            b8 = (((w15 >> 10) & 0x1F) * 255) // 31
                            imgui.color_button(
                                f"##gbc_{bank_lbl}_{pal_i}_{col_i}",
                                (r8 / 255.0, g8 / 255.0, b8 / 255.0, 1.0),
                                imgui.ColorEditFlags_.no_tooltip,
                                (18.0, 18.0),
                            )
                            if imgui.is_item_hovered():
                                imgui.set_tooltip(
                                    f"{bank_lbl} Pal {pal_i}, Color {col_i}\n"
                                    f"RGB555: 0x{w15:04X} | #{r8:02X}{g8:02X}{b8:02X}"
                                )
                            if col_i < 3:
                                imgui.same_line(0.0, 3.0)
                        if pal_i % 2 == 0:
                            imgui.same_line(0.0, 14.0)

    def _render_gb_ppu_window(self) -> None:
        imgui.set_next_window_size((640.0, 500.0), imgui.Cond_.first_use_ever)
        opened, self.show_gb_ppu_viewer = imgui.begin("Game Boy PPU / OAM & Tilemap Viewer", self.show_gb_ppu_viewer)
        if opened:
            telem = self.hw.get("gb_telemetry")
            vram = self.hw.get("vram")
            if telem is None or len(telem) < 224 or vram is None or len(vram) < 0x2000:
                imgui.text_disabled("Load a .gb/.gbc ROM with PyBoy to inspect OAM sprites and tilemaps.")
                imgui.end()
                return
            t_bytes = bytes(telem)
            v_bytes = bytes(vram)
            lcdc = t_bytes[16]
            scy, scx = t_bytes[18], t_bytes[19]

            if imgui.begin_tab_bar("GBPPUTabs"):
                if imgui.begin_tab_item("OAM Sprites (40)")[0]:
                    _, self._gb_oam_active_only = imgui.checkbox("Show only visible on-screen sprites", self._gb_oam_active_only)
                    imgui.same_line()
                    obj_h = 16 if (lcdc & 0x04) else 8
                    imgui.text_disabled(f"Sprite Size: 8x{obj_h} | OBJ Layer: {'Enabled' if lcdc & 0x02 else 'Disabled'}")

                    bits = np.arange(7, -1, -1, dtype=np.uint8)
                    v_spr0 = np.frombuffer(v_bytes[:0x1000], dtype=np.uint8).reshape(256, 8, 2)
                    spr_b0 = (((v_spr0[:, :, 0:1] >> bits) & 1) | (((v_spr0[:, :, 1:2] >> bits) & 1) << 1))
                    has_vram_b1 = self._gb_is_cgb(t_bytes) and len(v_bytes) >= 0x4000
                    if has_vram_b1:
                        v_spr1 = np.frombuffer(v_bytes[0x2000:0x3000], dtype=np.uint8).reshape(256, 8, 2)
                        spr_b1 = (((v_spr1[:, :, 0:1] >> bits) & 1) | (((v_spr1[:, :, 1:2] >> bits) & 1) << 1))
                    else:
                        spr_b1 = spr_b0

                    has_cgb_obj = self._gb_is_cgb(t_bytes) and len(t_bytes) >= 352 and any(t_bytes[288:352])
                    cgb_obj_rgba = np.zeros((8, 4, 4), dtype=np.uint8)
                    if has_cgb_obj and len(t_bytes) >= 352:
                        for pi in range(8):
                            for ci in range(1, 4):
                                off = 288 + pi * 8 + ci * 2
                                w15 = t_bytes[off] | (t_bytes[off + 1] << 8)
                                cgb_obj_rgba[pi, ci] = [
                                    ((w15 & 0x1F) * 255) // 31,
                                    (((w15 >> 5) & 0x1F) * 255) // 31,
                                    (((w15 >> 10) & 0x1F) * 255) // 31,
                                    255,
                                ]

                    dmg_obj_rgba = np.zeros((2, 4, 4), dtype=np.uint8)
                    dmg_lut = self._gb_dmg_lut()
                    for pi, reg_val in enumerate((t_bytes[24], t_bytes[25])):
                        for ci in range(1, 4):
                            rgb24 = dmg_lut[(reg_val >> (ci * 2)) & 0x03]
                            dmg_obj_rgba[pi, ci] = [(rgb24 >> 16) & 0xFF, (rgb24 >> 8) & 0xFF, rgb24 & 0xFF, 255]

                    oam = t_bytes[64:224]
                    sheet = np.zeros((40 * obj_h, 8, 4), dtype=np.uint8)
                    for idx in range(40):
                        tid = oam[idx * 4 + 2]
                        attr = oam[idx * 4 + 3]
                        bank_tiles = spr_b1 if (has_vram_b1 and (attr & 0x08)) else spr_b0
                        if obj_h == 16:
                            px = np.vstack((bank_tiles[tid & 0xFE], bank_tiles[tid | 0x01]))
                        else:
                            px = bank_tiles[tid]
                        if attr & 0x20:
                            px = px[:, ::-1]
                        if attr & 0x40:
                            px = px[::-1, :]
                        pal = cgb_obj_rgba[attr & 7] if has_cgb_obj else dmg_obj_rgba[(attr >> 4) & 1]
                        sheet[idx * obj_h : (idx + 1) * obj_h] = pal[px]

                    oam_tid = self.ui.update_rgba_texture("gb_oam_sheet", sheet)
                    prev_w = 24.0
                    prev_h = 36.0 if obj_h == 16 else 24.0

                    if imgui.begin_table("GBOAMTable", 7, imgui.TableFlags_.borders | imgui.TableFlags_.row_bg | imgui.TableFlags_.scroll_y):
                        imgui.table_setup_column("#", imgui.TableColumnFlags_.width_fixed, 34.0)
                        imgui.table_setup_column("Preview", imgui.TableColumnFlags_.width_fixed, 52.0)
                        imgui.table_setup_column("X", imgui.TableColumnFlags_.width_fixed, 52.0)
                        imgui.table_setup_column("Y", imgui.TableColumnFlags_.width_fixed, 52.0)
                        imgui.table_setup_column("Tile ID", imgui.TableColumnFlags_.width_fixed, 64.0)
                        imgui.table_setup_column("Pal / Bank", imgui.TableColumnFlags_.width_fixed, 114.0)
                        imgui.table_setup_column("Flags", imgui.TableColumnFlags_.width_stretch)
                        imgui.table_headers_row()
                        for idx in range(40):
                            sy = oam[idx * 4 + 0] - 16
                            sx = oam[idx * 4 + 1] - 8
                            tid = oam[idx * 4 + 2]
                            attr = oam[idx * 4 + 3]
                            visible = (-8 < sx < 160) and (-obj_h < sy < 144)
                            if self._gb_oam_active_only and not visible:
                                continue
                            imgui.table_next_row()
                            imgui.table_next_column(); imgui.text(f"{idx:02d}")
                            imgui.table_next_column()
                            v0 = idx / 40.0
                            v1 = (idx + 1) / 40.0
                            if oam_tid is not None:
                                p_min = imgui.get_cursor_screen_pos()
                                imgui.get_window_draw_list().add_rect_filled(
                                    p_min,
                                    imgui.ImVec2(p_min.x + prev_w, p_min.y + prev_h),
                                    imgui.get_color_u32((0.14, 0.16, 0.18, 1.0)),
                                )
                                imgui.image(
                                    imgui.ImTextureRef(oam_tid),
                                    imgui.ImVec2(prev_w, prev_h),
                                    imgui.ImVec2(0.0, v0),
                                    imgui.ImVec2(1.0, v1),
                                )
                                if imgui.is_item_hovered():
                                    imgui.begin_tooltip()
                                    imgui.text_colored(
                                        self._theme_accent(),
                                        f"OAM #{idx:02d} (${0xFE00 + idx * 4:04X})  Pos: ({sx}, {sy})",
                                    )
                                    t_disp = f"${tid & 0xFE:02X}/${tid | 0x01:02X}" if obj_h == 16 else f"${tid:02X}"
                                    v_addr = 0x8000 + (tid & (0xFE if obj_h == 16 else 0xFF)) * 16
                                    imgui.text(f"Tile: {t_disp} (VRAM ${v_addr:04X}) | Bank {(attr >> 3) & 1} | CGB Pal {attr & 7}")
                                    z_min = imgui.get_cursor_screen_pos()
                                    zw, zh = 48.0, (96.0 if obj_h == 16 else 48.0)
                                    imgui.get_window_draw_list().add_rect_filled(
                                        z_min,
                                        imgui.ImVec2(z_min.x + zw, z_min.y + zh),
                                        imgui.get_color_u32((0.14, 0.16, 0.18, 1.0)),
                                    )
                                    imgui.image(
                                        imgui.ImTextureRef(oam_tid),
                                        imgui.ImVec2(zw, zh),
                                        imgui.ImVec2(0.0, v0),
                                        imgui.ImVec2(1.0, v1),
                                    )
                                    imgui.end_tooltip()
                            imgui.table_next_column(); imgui.text(f"{sx:4d}")
                            imgui.table_next_column(); imgui.text(f"{sy:4d}")
                            imgui.table_next_column(); imgui.text_colored((0.45, 0.9, 1.0, 1.0), f"${tid:02X}")
                            imgui.table_next_column(); imgui.text(f"DMG:{(attr>>4)&1} CGB:{attr&7} B:{(attr>>3)&1}")
                            flags_txt = f"{'PRI ' if attr & 0x80 else ''}{'Y-FLIP ' if attr & 0x40 else ''}{'X-FLIP' if attr & 0x20 else ''}"
                            imgui.table_next_column(); imgui.text(flags_txt or "-")
                        imgui.end_table()
                    imgui.end_tab_item()

                if imgui.begin_tab_item("32x32 Tilemaps ($9800 / $9C00)")[0]:
                    imgui.set_next_item_width(210.0)
                    _, self._gb_tilemap_sel = imgui.combo("Map", self._gb_tilemap_sel, ["Map 0 ($9800 - $9BFF)", "Map 1 ($9C00 - $9FFF)"])
                    imgui.same_line()
                    view_mode = getattr(self, "_gb_tm_view_mode", 0)
                    imgui.set_next_item_width(145.0)
                    _, self._gb_tm_view_mode = imgui.combo("View", view_mode, ["Live Pixels", "Pixels + Hex", "Hex Grid"])
                    imgui.same_line()
                    show_vp = getattr(self, "_gb_tm_show_vp", True)
                    _, self._gb_tm_show_vp = imgui.checkbox("Viewport Box", show_vp)
                    imgui.same_line()
                    use_cgb = getattr(self, "_gb_tm_use_cgb", True)
                    is_cgb_tm = self._gb_is_cgb(t_bytes)
                    imgui.begin_disabled(not is_cgb_tm)
                    _, self._gb_tm_use_cgb = imgui.checkbox("GBC Colors", use_cgb)
                    imgui.end_disabled()

                    bg_map = 1 if (lcdc & 0x08) else 0
                    win_map = 1 if (lcdc & 0x40) else 0
                    unsigned_mode = bool(lcdc & 0x10)
                    imgui.text_disabled(f"Active BG: {bg_map} | WIN: {win_map} | Scroll: ({scx}, {scy}) | Data: {'$8000 unsigned' if unsigned_mode else '$8800 signed'}")

                    bgp = t_bytes[23]
                    dmg_lut = {
                        "DMG Pea Soup": (0x8BAC0F, 0x779A0D, 0x306230, 0x0F380F),
                        "Game Boy Light (EL)": (0x4EE2C0, 0x36B398, 0x1D6E5E, 0x0B332C),
                        "BGB 0.3": (0xE0F8D0, 0x88C070, 0x346856, 0x081820),
                        "Super Game Boy 1A": (0xF8E8C8, 0xD89048, 0xA82820, 0x301850),
                        "Classic Green": (0x9BBC0F, 0x8BAC0F, 0x306230, 0x0F380F),
                        "Pocket": (0xC4CFA1, 0x8B956D, 0x4D533C, 0x1F1F1F),
                        "High Contrast": (0xF8F8F8, 0xA8A8A8, 0x505050, 0x080808),
                        "Virtual Boy Red": (0xFF1E1E, 0xA80000, 0x520000, 0x0C0000),
                    }.get(self.dynamic_core_options.get("pyboy_dmg_palette", "Default"), (0xE0F8D0, 0x88C070, 0x346856, 0x081820))
                    dmg_rgba = np.zeros((4, 4), dtype=np.uint8)
                    for ci in range(4):
                        rgb24 = dmg_lut[(bgp >> (ci * 2)) & 0x03]
                        dmg_rgba[ci] = [(rgb24 >> 16) & 0xFF, (rgb24 >> 8) & 0xFF, rgb24 & 0xFF, 255]

                    has_cgb_pal = self._gb_is_cgb(t_bytes) and len(t_bytes) >= 288 and any(t_bytes[224:288])
                    has_vram_b1 = self._gb_is_cgb(t_bytes) and len(v_bytes) >= 0x4000
                    cgb_rgba = np.zeros((8, 4, 4), dtype=np.uint8)
                    if has_cgb_pal:
                        for pi in range(8):
                            for ci in range(4):
                                off = 224 + pi * 8 + ci * 2
                                w15 = t_bytes[off] | (t_bytes[off + 1] << 8)
                                cgb_rgba[pi, ci] = [
                                    ((w15 & 0x1F) * 255) // 31,
                                    (((w15 >> 5) & 0x1F) * 255) // 31,
                                    (((w15 >> 10) & 0x1F) * 255) // 31,
                                    255,
                                ]

                    v_arr0 = np.frombuffer(v_bytes[:0x1800], dtype=np.uint8).reshape(384, 8, 2)
                    bits = np.arange(7, -1, -1, dtype=np.uint8)
                    tiles_b0 = (((v_arr0[:, :, 0:1] >> bits) & 1) | (((v_arr0[:, :, 1:2] >> bits) & 1) << 1))
                    if has_vram_b1:
                        v_arr1 = np.frombuffer(v_bytes[0x2000:0x3800], dtype=np.uint8).reshape(384, 8, 2)
                        tiles_b1 = (((v_arr1[:, :, 0:1] >> bits) & 1) | (((v_arr1[:, :, 1:2] >> bits) & 1) << 1))
                    else:
                        tiles_b1 = tiles_b0

                    map_off = 0x1800 if self._gb_tilemap_sel == 0 else 0x1C00
                    if self._gb_tm_view_mode in (0, 1):
                        canvas = np.zeros((256, 256, 4), dtype=np.uint8)
                        for ty in range(32):
                            for tx in range(32):
                                tid_raw = v_bytes[map_off + ty * 32 + tx]
                                t_idx = tid_raw if unsigned_mode else (256 + (tid_raw - 256 if tid_raw >= 128 else tid_raw))
                                attr = v_bytes[0x2000 + map_off + ty * 32 + tx] if has_vram_b1 else 0
                                bank = (attr >> 3) & 1
                                px_grid = (tiles_b1 if bank else tiles_b0)[t_idx]
                                if attr & 0x20:
                                    px_grid = px_grid[:, ::-1]
                                if attr & 0x40:
                                    px_grid = px_grid[::-1, :]
                                pal_lut = cgb_rgba[attr & 7] if (has_cgb_pal and self._gb_tm_use_cgb) else dmg_rgba
                                canvas[ty * 8 : (ty + 1) * 8, tx * 8 : (tx + 1) * 8] = pal_lut[px_grid]

                        tm_tid = self.ui.update_rgba_texture("gb_tilemap", canvas)
                        if tm_tid is not None:
                            avail = imgui.get_content_region_avail()
                            max_side = min(avail.x * (0.52 if self._gb_tm_view_mode == 1 else 0.96), max(160.0, avail.y - 8.0))
                            disp_sz = max(128.0, max_side)
                            p0 = imgui.get_cursor_screen_pos()
                            imgui.image(imgui.ImTextureRef(tm_tid), imgui.ImVec2(disp_sz, disp_sz))

                            if self._gb_tm_show_vp:
                                dl = imgui.get_window_draw_list()
                                sc = disp_sz / 256.0
                                vp_col = imgui.get_color_u32((0.25, 0.95, 1.0, 0.95))
                                x0, y0 = float(scx), float(scy)
                                x1, y1 = (x0 + 160.0) % 256.0, (y0 + 144.0) % 256.0
                                xs = [(x0, 256.0), (0.0, x1)] if x0 + 160.0 > 256.0 else [(x0, x0 + 160.0)]
                                ys = [(y0, 256.0), (0.0, y1)] if y0 + 144.0 > 256.0 else [(y0, y0 + 144.0)]
                                for rx0, rx1 in xs:
                                    for ry0, ry1 in ys:
                                        dl.add_rect(
                                            imgui.ImVec2(p0.x + rx0 * sc, p0.y + ry0 * sc),
                                            imgui.ImVec2(p0.x + rx1 * sc, p0.y + ry1 * sc),
                                            vp_col, 0.0, 1.5, 0,
                                        )

                            if imgui.is_item_hovered():
                                mp = imgui.get_mouse_pos()
                                tx = min(31, max(0, int(((mp.x - p0.x) / disp_sz) * 32.0)))
                                ty = min(31, max(0, int(((mp.y - p0.y) / disp_sz) * 32.0)))
                                m_addr = 0x8000 + map_off + ty * 32 + tx
                                tid_h = v_bytes[map_off + ty * 32 + tx]
                                t_idx_h = tid_h if unsigned_mode else (256 + (tid_h - 256 if tid_h >= 128 else tid_h))
                                attr_h = v_bytes[0x2000 + map_off + ty * 32 + tx] if has_vram_b1 else 0
                                imgui.set_tooltip(
                                    f"Map ({tx}, {ty}) @ ${m_addr:04X}\n"
                                    f"Tile ID: ${tid_h:02X} (VRAM ${0x8000 + t_idx_h * 16:04X})\n"
                                    f"CGB Attr: ${attr_h:02X} (Pal {attr_h & 7}, Bank {(attr_h >> 3) & 1})"
                                )

                    if self._gb_tm_view_mode in (1, 2):
                        if self._gb_tm_view_mode == 1:
                            imgui.same_line()
                        imgui.begin_child("GBTilemapGrid", (0.0, 0.0), True, imgui.WindowFlags_.horizontal_scrollbar)
                        for row in range(32):
                            row_vals = " ".join(f"{v_bytes[map_off + row * 32 + col]:02X}" for col in range(32))
                            imgui.text(f"{row:02d}: {row_vals}")
                        imgui.end_child()
                    imgui.end_tab_item()

                if imgui.begin_tab_item("VRAM Tiles ($8000-$97FF)")[0]:
                    bgp = t_bytes[23]
                    dmg_lut = self._gb_dmg_lut()
                    pal_a = np.zeros((4, 4), dtype=np.uint8)
                    for ci in range(4):
                        rgb24 = dmg_lut[(bgp >> (ci * 2)) & 0x03]
                        pal_a[ci] = [(rgb24 >> 16) & 0xFF, (rgb24 >> 8) & 0xFF, rgb24 & 0xFF, 255]
                    has_vram_b1 = self._gb_is_cgb(t_bytes) and len(v_bytes) >= 0x4000
                    bank_sel = getattr(self, "_gb_tileset_bank", 0)
                    if has_vram_b1:
                        _, self._gb_tileset_bank = imgui.combo("VRAM Bank", bank_sel, ["Bank 0 (384 tiles)", "Bank 1 (384 tiles)"])
                    else:
                        self._gb_tileset_bank = 0
                    b_off = 0x2000 if self._gb_tileset_bank == 1 else 0
                    v_arr = np.frombuffer(v_bytes[b_off : b_off + 0x1800], dtype=np.uint8).reshape(384, 8, 2)
                    bits = np.arange(7, -1, -1, dtype=np.uint8)
                    t_idx_grid = (((v_arr[:, :, 0:1] >> bits) & 1) | (((v_arr[:, :, 1:2] >> bits) & 1) << 1))
                    atlas = pal_a[t_idx_grid].reshape(24, 16, 8, 8, 4).transpose(0, 2, 1, 3, 4).reshape(192, 128, 4)
                    at_tid = self.ui.update_rgba_texture("gb_vram_atlas", atlas)
                    if at_tid is not None:
                        avail = imgui.get_content_region_avail()
                        scale = max(1.5, min(avail.x / 128.0, max(192.0, avail.y - 8.0) / 192.0))
                        dw, dh = 128.0 * scale, 192.0 * scale
                        p0 = imgui.get_cursor_screen_pos()
                        imgui.image(imgui.ImTextureRef(at_tid), imgui.ImVec2(dw, dh))
                        if imgui.is_item_hovered():
                            mp = imgui.get_mouse_pos()
                            gx = min(15, max(0, int(((mp.x - p0.x) / dw) * 16.0)))
                            gy = min(23, max(0, int(((mp.y - p0.y) / dh) * 24.0)))
                            t_num = gy * 16 + gx
                            imgui.set_tooltip(
                                f"Tile #{t_num} (${t_num & 0xFF:02X})\n"
                                f"VRAM Address: ${0x8000 + t_num * 16:04X} (Bank {self._gb_tileset_bank})"
                            )
                    imgui.end_tab_item()
                imgui.end_tab_bar()
        imgui.end()

    def _render_memory_viewer_window(self) -> None:
        imgui.set_next_window_size((610.0, 440.0), imgui.Cond_.first_use_ever)
        opened, self.show_mem_viewer = imgui.begin("Memory Hex Viewer", self.show_mem_viewer)
        if opened:
            is_gb = self.core is not None and "pyboy" in getattr(self.core, "core_name", "").lower()
            regions = (
                ["GB Work RAM ($C000)", "GB VRAM ($8000)", "GB OAM ($FE00)", "Cart SRAM ($A000)", "GB ROM Bank 0 ($0000)", "GB I/O & HRAM ($FF00)", "GB Full Bus ($0000-$FFFF)"]
                if is_gb
                else ["68K Work RAM ($FF0000)", "VDP VRAM (64 KB)", "Z80 RAM (8 KB)", "Cart SRAM"]
            )
            imgui.set_next_item_width(210.0)
            self._mem_region = min(self._mem_region, len(regions) - 1)
            changed, new_reg = imgui.combo("##MemRegion", self._mem_region, regions)
            if changed:
                self._mem_region = new_reg
                default_bases = [0xC000, 0x8000, 0xFE00, 0xA000, 0x0000, 0xFF00, 0x0000] if is_gb else [0xFF0000, 0x0000, 0x0000, 0x0000]
                self._mem_base_addr = default_bases[new_reg]
                self._mem_addr_input = f"{self._mem_base_addr:06X}"

            imgui.same_line()
            imgui.text("Addr ($):")
            imgui.same_line()
            imgui.set_next_item_width(100.0)
            enter_pressed, self._mem_addr_input = imgui.input_text(
                "##HexAddr",
                self._mem_addr_input,
                imgui.InputTextFlags_.chars_hexadecimal | imgui.InputTextFlags_.enter_returns_true,
            )
            imgui.same_line()
            if imgui.button("Jump") or enter_pressed:
                try:
                    self._mem_base_addr = int(self._mem_addr_input.strip() or "0", 16)
                except ValueError:
                    pass

            imgui.same_line()
            if imgui.button("-256"):
                self._mem_base_addr = max(0, self._mem_base_addr - 256)
                self._mem_addr_input = f"{self._mem_base_addr:06X}"
            imgui.same_line()
            if imgui.button("+256"):
                self._mem_base_addr += 256
                self._mem_addr_input = f"{self._mem_base_addr:06X}"

            imgui.separator()

            rows = 16
            bytes_per_row = 16
            base_addr, data = self._get_memory_slice(
                self._mem_region, self._mem_base_addr, rows * bytes_per_row
            )

            if imgui.begin_child("HexDumpScroll", imgui.ImVec2(0.0, 0.0), True):
                for r in range(rows):
                    row_off = r * bytes_per_row
                    chunk = data[row_off : row_off + bytes_per_row]
                    hex_left = " ".join(f"{b:02X}" for b in chunk[:8])
                    hex_right = " ".join(f"{b:02X}" for b in chunk[8:])
                    ascii_part = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
                    imgui.text(
                        f"{base_addr + row_off:06X} | {hex_left:<23}  {hex_right:<23} | {ascii_part}"
                    )
            imgui.end_child()
        imgui.end()

    # -------------------------------------------------------------------------
    # Floating Window 3: Interactive Python Hardware Console
    # -------------------------------------------------------------------------
    def _ensure_ipython_shell(self):
        sh = getattr(self, "_ipy_shell", None)
        if sh is not None:
            return sh
        try:
            from IPython.core.interactiveshell import InteractiveShell
            sh = InteractiveShell(user_ns=self._py_ns)
            sh.colors = "NoColor"
            self._ipy_shell = sh
            return sh
        except Exception:
            self._ipy_shell = False
            return False

    def _exec_python_cmd(self, code_str: str) -> None:
        cmd = code_str.strip()
        if not cmd:
            return
        self._py_cmd_log.append(cmd)
        self._py_cmd_idx = -1
        self.set_hardware_context({})

        sh = self._ensure_ipython_shell()
        if sh:
            in_n = sh.execution_count
            self._py_history.append(((0.45, 0.90, 1.0, 1.0), f"In [{in_n}]: {cmd}"))
            stdout_buf = py_io.StringIO()
            with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stdout_buf):
                res = sh.run_cell(cmd, store_history=True)
            printed = stdout_buf.getvalue()
            if printed:
                for line in printed.rstrip().splitlines():
                    self._py_history.append(((0.85, 0.9, 0.95, 1.0), line))
            if getattr(res, "result", None) is not None:
                self._py_history.append(((0.45, 0.95, 0.6, 1.0), f"Out[{in_n}]: {res.result!r}"))
        else:
            self._py_history.append(((0.95, 0.85, 0.35, 1.0), f">>> {cmd}"))
            stdout_buf = py_io.StringIO()
            try:
                with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stdout_buf):
                    try:
                        compiled = compile(cmd, "<vyper-repl>", "eval")
                        result = eval(compiled, self._py_ns, self._py_ns)
                        printed = stdout_buf.getvalue()
                        if printed:
                            for line in printed.rstrip().splitlines():
                                self._py_history.append(((0.85, 0.9, 0.95, 1.0), line))
                        if result is not None:
                            self._py_history.append(((0.45, 0.95, 0.6, 1.0), repr(result)))
                    except SyntaxError:
                        exec(compile(cmd, "<vyper-repl>", "exec"), self._py_ns, self._py_ns)
                        printed = stdout_buf.getvalue()
                        if printed:
                            for line in printed.rstrip().splitlines():
                                self._py_history.append(((0.85, 0.9, 0.95, 1.0), line))
            except Exception:
                err_lines = traceback.format_exc().strip().splitlines()
                for line in err_lines[-3:]:
                    self._py_history.append(((1.0, 0.45, 0.45, 1.0), line))

        if len(self._py_history) > 300:
            self._py_history = self._py_history[-300:]
        self._py_scroll_bottom = True

    def _render_python_console_window(self) -> None:
        imgui.set_next_window_size((640.0, 380.0), imgui.Cond_.first_use_ever)
        has_ipy = bool(self._ensure_ipython_shell())
        win_title = "IPython Environment Console###PyHwConsole"
        opened, self.show_py_console = imgui.begin(win_title, self.show_py_console)
        if opened:
            if imgui.button("Clear"):
                self._py_history.clear()
            imgui.same_line()
            imgui.text_disabled("Vars: regs(), ppu(), oam(i), gb_read/write(), mem_read/write(), wram, peek8/16, poke8/16")
            imgui.separator()

            footer_h = imgui.get_frame_height_with_spacing() + 6.0
            if imgui.begin_child("PyReplScroll", imgui.ImVec2(0.0, -footer_h), True):
                for color, line in self._py_history:
                    imgui.text_colored(color, line)
                if self._py_scroll_bottom:
                    imgui.set_scroll_here_y(1.0)
                    self._py_scroll_bottom = False
            imgui.end_child()

            imgui.set_next_item_width(-65.0)
            submitted, self._py_input = imgui.input_text(
                "##PyReplInput",
                self._py_input,
                imgui.InputTextFlags_.enter_returns_true,
            )
            if submitted:
                cmd = self._py_input
                self._py_input = ""
                self._exec_python_cmd(cmd)
                imgui.set_keyboard_focus_here(-1)

            imgui.same_line()
            if imgui.button("Run", (56.0, 0.0)):
                cmd = self._py_input
                self._py_input = ""
                self._exec_python_cmd(cmd)
        imgui.end()

    def _render_coop_script_window(self) -> None:
        imgui.set_next_window_size((640.0, 460.0), imgui.Cond_.first_use_ever)
        opened, self.show_coop_script = imgui.begin("Co-Op / Live Script Injector", self.show_coop_script)
        if opened:
            se = self.script_engine
            wram_ok = se.wram is not None and se.wram.view is not None
            imgui.text_colored((0.4, 0.95, 0.55, 1.0) if wram_ok else (1.0, 0.45, 0.45, 1.0), f"WRAM: {se.wram.size} bytes bound" if wram_ok else "WRAM: Not bound")
            imgui.same_line()
            _, se.solo_route_p1_to_p2 = imgui.checkbox("Solo Test: Route P1 -> P2", se.solo_route_p1_to_p2)
            imgui.separator()
            imgui.set_next_item_width(320.0)
            _, self._script_path_input = imgui.input_text("##ScriptFilePath", self._script_path_input)
            imgui.same_line()
            if imgui.button("Load File"): se.load_script(self._script_path_input.strip())
            imgui.same_line()
            if imgui.button("Possess Preset"):
                self._script_path_input = "scripts/enemy_possession.py"
                se.load_script(self._script_path_input)
            imgui.same_line()
            if imgui.button("Unload"): se.unload_script()
            if imgui.button("Next Enemy"):
                fn = se.active_ns.get("next_candidate") or se.active_ns.get("cycle_slot")
                if callable(fn): fn()
            imgui.same_line()
            if imgui.button("Auto-Scan"):
                fn = se.active_ns.get("scan_moving")
                if callable(fn): fn()
            imgui.same_line()
            if imgui.button("Freeze P1"):
                fn = se.active_ns.get("toggle_freeze_p1")
                if callable(fn): fn()
            imgui.separator()
            imgui.text("Live Script Injection (on_frame):")
            imgui.same_line()
            imgui.set_next_item_width(105.0)
            _, self._script_lang_idx = imgui.combo("##ScriptLang", self._script_lang_idx, ["Python", "Lua"])
            imgui.same_line()
            if imgui.button("Paste"):
                if sdl2.SDL_HasClipboardText():
                    clip = sdl2.SDL_GetClipboardText()
                    if clip:
                        self._live_script_buf = clip.decode("utf-8", errors="replace")
            imgui.same_line()
            if imgui.button("Inject Live"):
                se.script_path = ""
                lang = "lua" if self._script_lang_idx == 1 else "python"
                if se.inject_code(self._live_script_buf, lang=lang): se.log(f"[Live] Injected {lang} hook!")
            _, self._live_script_buf = imgui.input_text_multiline("##LiveScriptEditor", self._live_script_buf, imgui.ImVec2(-1.0, 175.0))
            if se.last_error: imgui.text_colored((1.0, 0.4, 0.4, 1.0), se.last_error)
            imgui.separator()
            if imgui.begin_child("CoopScriptLog", imgui.ImVec2(0.0, 0.0), True):
                for line in se.logs[-80:]: imgui.text_unformatted(line)
                if imgui.get_scroll_y() >= imgui.get_scroll_max_y() - 12.0 or getattr(self, "_coop_log_len", 0) != len(se.logs):
                    imgui.set_scroll_here_y(1.0)
                    self._coop_log_len = len(se.logs)
            imgui.end_child()
        imgui.end()

    def shutdown(self) -> None:
        self.ui.shutdown()


    def _render_vxor_window(self, core) -> None:
        imgui.set_next_window_size((460.0, 290.0), imgui.Cond_.first_use_ever)
        expanded, self.show_vxor_window = imgui.begin("Time-Travel Replay (.vxor)", self.show_vxor_window)
        if expanded:
            s = self.vxor_session
            if core is None or not getattr(core, "game_loaded", False):
                imgui.text_colored((1.0, 0.75, 0.35, 1.0), "Boot a ROM to record or scrub .vxor replays.")
            else:
                if not s.recording:
                    if imgui.button("Record .vxor"):
                        s.start_recording()
                else:
                    if imgui.button("Stop Recording"):
                        s.stop_recording(core)
                imgui.same_line()
                if imgui.button("Clear") and not s.recording:
                    s.clear()
                    s.scrubbing = False
                if getattr(s, "_resume_state", None) is not None and not s.recording:
                    imgui.same_line()
                    if imgui.button("Resume Live"):
                        s.resume_live_gameplay(core)
                imgui.same_line()
                imgui.set_next_item_width(110.0)
                ch_kf, new_kf = imgui.input_int("KF Interval", s.keyframe_interval)
                if ch_kf and not s.recording:
                    s.keyframe_interval = max(10, min(600, new_kf))
                imgui.same_line()
                _, s.tas_rerecord = imgui.checkbox("TAS Re-Record", s.tas_rerecord)
                if imgui.is_item_hovered():
                    imgui.set_tooltip("When checked, Take Over trims everything after the current frame and records forward.")

                total = len(s.frames)
                imgui.separator()
                if total > 0:
                    slider_w = imgui.get_content_region_avail().x
                    imgui.set_next_item_width(slider_w)
                    ch_cur, new_cur = imgui.slider_int("##VxorTimeline", s.cursor, 0, total - 1, f"Frame %d / {total - 1}")
                    if ch_cur:
                        s.seek_preview(core, new_cur)
                    play_label = "||" if s.playing_live else ">"
                    sp = imgui.get_style().item_spacing.x
                    pad_x = imgui.get_style().frame_padding.x * 2.0
                    row_w = (
                        imgui.calc_text_size("< -1f").x + pad_x
                        + imgui.calc_text_size(play_label).x + pad_x
                        + imgui.calc_text_size("+1f >").x + pad_x
                        + imgui.calc_text_size("Take Over").x + pad_x
                        + sp * 3.0
                    )
                    imgui.set_cursor_pos_x(imgui.get_cursor_pos_x() + max(0.0, (slider_w - row_w) * 0.5))
                    if imgui.button("< -1f"):
                        s.seek_preview(core, s.cursor - 1)
                    imgui.same_line()
                    if imgui.button(play_label):
                        if s.playing_live:
                            s.pause_at_current()
                        else:
                            s.start_playback(core)
                    imgui.same_line()
                    if imgui.button("+1f >"):
                        s.seek_preview(core, s.cursor + 1)
                    imgui.same_line()
                    if imgui.button("Take Over"):
                        if s.take_over_live(core):
                            self.paused = False
                else:
                    imgui.text("No frames captured yet.")

                imgui.separator()
                avg_d = (s.delta_bytes / s.delta_count) if s.delta_count else 0.0
                imgui.text(f"Size: {s.total_bytes / 1024:.1f} KB | Keyframes: {s.keyframe_count} | Re-records: {s.rerecord_count}")
                _, self.vxor_path = imgui.input_text("File", self.vxor_path)
                if imgui.button("Save .vxor") and total > 0:
                    try:
                        s.save_file(self.vxor_path)
                    except Exception as exc:
                        s.status_msg = f"Save err: {exc}"
                imgui.same_line()
                if imgui.button("Load .vxor") and not s.recording:
                    try:
                        s.save_resume_point(core)
                        s.load_file(self.vxor_path)
                    except Exception as exc:
                        s.status_msg = f"Load err: {exc}"
                imgui.text_colored((0.55, 0.9, 0.65, 1.0), s.status_msg)
        imgui.end()


    def _lookup_buffer_symbol(self, text: str, word: str, lang_idx: int) -> tuple[str, str] | None:
        import ast, re
        w = re.escape(word)
        lines = text.splitlines()

        def leading_comments(line_idx: int, prefix: str) -> str:
            acc = []
            i = line_idx - 1
            while i >= 0 and lines[i].strip().startswith(prefix):
                acc.append(lines[i].strip()[len(prefix):].strip())
                i -= 1
            return "\n".join(reversed(acc))

        if lang_idx == 0:
            try:
                tree = ast.parse(text)
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == word:
                        args = ast.unparse(node.args) if hasattr(ast, "unparse") else "..."
                        ret = f" -> {ast.unparse(node.returns)}" if getattr(node, "returns", None) and hasattr(ast, "unparse") else ""
                        pfx = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
                        return f"{pfx} {word}({args}){ret}", ast.get_docstring(node) or f"Defined at line {node.lineno}"
                    if isinstance(node, ast.ClassDef) and node.name == word:
                        return f"class {word}", ast.get_docstring(node) or f"Class at line {node.lineno}"
                    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == word:
                        ann = ast.unparse(node.annotation) if hasattr(ast, "unparse") else "Any"
                        val = f" = {ast.unparse(node.value)[:60]}" if getattr(node, "value", None) is not None and hasattr(ast, "unparse") else ""
                        return f"{word}: {ann}{val}", f"Annotated variable (line {node.lineno})"
                    if isinstance(node, ast.Assign):
                        for t in node.targets:
                            if isinstance(t, ast.Name) and t.id == word:
                                val = ast.unparse(node.value) if hasattr(ast, "unparse") else "..."
                                return f"{word} = {val[:70]}", f"Variable assigned at line {node.lineno}"
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            bound = alias.asname or alias.name.split(".", 1)[0]
                            if bound == word:
                                import importlib, inspect
                                mod_name = alias.name if alias.asname else bound
                                try:
                                    mod = importlib.import_module(mod_name)
                                    doc = inspect.getdoc(mod) or f"Module {mod_name}"
                                    return f"(module) {mod_name}", doc
                                except Exception:
                                    return f"(module) {mod_name}", f"Imported at line {node.lineno}"
                    if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                        import importlib, inspect, typing
                        if word == node.module or word in node.module.split("."):
                            try:
                                mod = importlib.import_module(node.module)
                                return f"(module) {node.module}", inspect.getdoc(mod) or f"Module {node.module}"
                            except Exception:
                                return f"(module) {node.module}", f"Imported at line {node.lineno}"
                        for alias in node.names:
                            bound = alias.asname or alias.name
                            if bound == word:
                                try:
                                    mod = importlib.import_module(node.module)
                                    obj = getattr(mod, alias.name)
                                    tname = type(obj).__name__
                                    try:
                                        sig_obj = inspect.signature(obj)
                                        ret = ""
                                        if sig_obj.return_annotation is inspect.Signature.empty:
                                            hints = typing.get_type_hints(obj) if callable(obj) else {}
                                            if "return" in hints:
                                                r = hints["return"]
                                                ret = f" -> {getattr(r, '__name__', str(r))}"
                                        sig = f"({tname}) {alias.name}{sig_obj}{ret}"
                                    except (ValueError, TypeError):
                                        sig = f"({tname}) {node.module}.{alias.name}"
                                    doc = inspect.getdoc(obj) or f"Imported from {node.module}"
                                    return sig, doc
                                except AttributeError:
                                    return f"from {node.module} import {alias.name}", f"Attribute '{alias.name}' not found in {node.module} (check capitalization?)"
                                except Exception:
                                    return f"from {node.module} import {alias.name}", f"Imported at line {node.lineno}"


            except SyntaxError:
                pass

        if lang_idx == 1:
            for idx, ln in enumerate(lines):
                m = re.match(rf"^\s*(local\s+)?function\s+([\w.:]*\b{w})\s*\(([^)]*)\)", ln)
                if m:
                    return f"{m.group(1) or ""}function {m.group(2)}({m.group(3)})", leading_comments(idx, "--") or f"Lua function (line {idx + 1})"
                m = re.match(rf"^\s*(local\s+)?{w}\s*=\s*(.+)$", ln)
                if m:
                    return f"{m.group(1) or ""}{word} = {m.group(2).strip()[:70]}", leading_comments(idx, "--") or f"Lua variable (line {idx + 1})"
        if lang_idx in (2, 3):
            cq = r"(?:const|uniform|attribute|varying|in|out|inout|flat|smooth|highp|mediump|lowp|static|extern|inline|COMPAT_ATTRIBUTE|COMPAT_VARYING|COMPAT_PRECISION)"
            ct = r"[A-Za-z_][A-Za-z0-9_]*(?:\s*[*&]+)?"
            for idx, ln in enumerate(lines):
                m = re.match(rf"^\s*#define\s+{w}\b(.*)$", ln)
                if m:
                    return f"#define {word} {m.group(1).strip() or "(flag)"}", leading_comments(idx, "//") or f"Macro at line {idx + 1}"
                m = re.match(rf"^\s*struct\s+{w}\b", ln)
                if m:
                    return f"struct {word}", leading_comments(idx, "//") or f"Struct at line {idx + 1}"
                m = re.match(rf"^\s*((?:{cq}\s+)*{ct})\s+{w}\s*\(([^;{{}}]*)\)", ln)
                if m and m.group(1).strip() not in ("return", "if", "while", "for", "switch"):
                    return f"{m.group(1).strip()} {word}({m.group(2).strip()})", leading_comments(idx, "//") or f"Function at line {idx + 1}"
                m = re.match(rf"^\s*((?:{cq}\s+)*{ct})\s+(?:[^;()]*,\s*)?{w}\b([^;()]*);", ln)
                if m and m.group(1).strip() not in ("return", "else", "case"):
                    return f"{m.group(1).strip()} {word}{m.group(2).strip()}"[:100], leading_comments(idx, "//") or f"Variable at line {idx + 1}"
        return None

    def _render_code_editor_api_tooltip(self, editor) -> None:
        import builtins, inspect
        if not imgui.is_window_hovered(imgui.HoveredFlags_.child_windows) or not hasattr(editor, "get_word_at_mouse_pos"):
            return
        word = editor.get_word_at_mouse_pos(imgui.get_mouse_pos())
        if not word:
            return
        glsl_docs = {
            "MVPMatrix": ("uniform mat4 MVPMatrix", "Model-View-Projection matrix."),
            "OutputSize": ("uniform vec2 OutputSize", "Viewport output size in pixels."),
            "TextureSize": ("uniform vec2 TextureSize", "Input texture dimensions in pixels."),
            "InputSize": ("uniform vec2 InputSize", "Active core video dimensions."),
            "FrameCount": ("uniform int FrameCount", "Rendered frame counter."),
            "FrameDirection": ("uniform int FrameDirection", "1 forward, -1 rewinding."),
            "VertexCoord": ("attribute vec4 VertexCoord", "Quad vertex position."),
            "TexCoord": ("attribute vec4 TexCoord", "Normalized UV coordinates."),
            "FragColor": ("out vec4 FragColor", "Output pixel color."),
            "float": ("GLSL type: float", "32-bit floating-point scalar."),
            "int": ("GLSL type: int", "32-bit signed integer scalar."),
            "bool": ("GLSL type: bool", "Boolean type (true/false)."),
            "vec2": ("GLSL type: vec2(x, y)", "2-component float vector."),
            "vec3": ("GLSL type: vec3(x, y, z)", "3-component float vector."),
            "vec4": ("GLSL type: vec4(x, y, z, w)", "4-component float vector."),
            "mat3": ("GLSL type: mat3", "3x3 float matrix."),
            "mat4": ("GLSL type: mat4", "4x4 float matrix."),
            "sampler2D": ("GLSL type: sampler2D", "2D texture sampler."),
            "pow": ("genType pow(genType x, genType y)", "Returns x raised to power y."),
            "mix": ("genType mix(genType x, genType y, genType a)", "Linear interpolation: x*(1-a) + y*a."),
            "clamp": ("genType clamp(genType x, genType minVal, genType maxVal)", "Clamps x to [minVal, maxVal]."),
            "smoothstep": ("genType smoothstep(genType edge0, genType edge1, genType x)", "Smooth Hermite interpolation."),
            "dot": ("float dot(genType x, genType y)", "Dot product of x and y."),
            "length": ("float length(genType x)", "Euclidean length of x."),
            "normalize": ("genType normalize(genType x)", "Unit vector in direction of x."),
            "fract": ("genType fract(genType x)", "Fractional part: x - floor(x)."),
            "floor": ("genType floor(genType x)", "Nearest integer <= x."),
            "abs": ("genType abs(genType x)", "Absolute value of x."),
            "min": ("genType min(genType x, genType y)", "Minimum of x and y."),
            "max": ("genType max(genType x, genType y)", "Maximum of x and y."),
            "texture": ("vec4 texture(sampler2D sampler, vec2 P)", "Samples texel at UV P."),
            "texture2D": ("vec4 texture2D(sampler2D sampler, vec2 P)", "GLSL 1.20 2D texture lookup."),
        }
        vyper_docs = {
            "on_frame": ("def on_frame() -> None", "Invoked once per emulated frame."),
            "get_input": ("get_input(port: int) -> dict[str, bool]", "Pressed RetroPad buttons for port 1 or 2."),
            "log": ("log(*args) -> None", "Prints to Live Script Injector log."),
            "frame": ("frame() -> int", "Current emulation frame index."),
        }
        sig, desc = None, None
        hit = self._lookup_buffer_symbol(editor.get_text(), word, self._code_editor_lang)
        if hit is not None:
            sig, desc = hit
        elif self._code_editor_lang == 2:
            if word in glsl_docs:
                sig, desc = glsl_docs[word]
        else:
            if word in vyper_docs:
                sig, desc = vyper_docs[word]
            elif self._code_editor_lang == 0:
                ns = {**self._py_ns, **getattr(self.script_engine, "active_ns", {})}
                obj = ns.get(word) or getattr(builtins, word, None)
                if obj is not None:
                    tname = type(obj).__name__
                    try:
                        sig = f"({tname}) {word}{inspect.signature(obj)}"
                    except (ValueError, TypeError):
                        sig = f"({tname}) {word}"
                    desc = inspect.getdoc(obj) or ""

        if sig is not None:
            imgui.begin_tooltip()
            imgui.push_text_wrap_pos(440.0)
            imgui.text_colored(self._theme_accent(), sig)
            if desc:
                imgui.separator()
                imgui.text_wrapped(desc[:600])
            imgui.pop_text_wrap_pos()
            imgui.end_tooltip()

    def _ensure_code_editor(self):
        if self._code_editor is None:
            editor = ed.TextEditor()
            if hasattr(editor, "set_palette"):
                if hasattr(ed.TextEditor, "get_dark_palette"):
                    editor.set_palette(ed.TextEditor.get_dark_palette())
                elif hasattr(ed.TextEditor, "PaletteId"):
                    editor.set_palette(ed.TextEditor.PaletteId.dark)
            if hasattr(editor, "set_show_mini_map_enabled"):
                editor.set_show_mini_map_enabled(True)
            if hasattr(editor, "set_show_whitespaces_enabled"):
                editor.set_show_whitespaces_enabled(False)
            if hasattr(editor, "set_tab_size"):
                editor.set_tab_size(4)
            self._code_editor = editor
            self._apply_code_editor_lang(self._code_editor_lang)
            editor.set_text(
                "# VyperDrive Code / Shader Editor\n"
                "# Load a .py script, .glsl shader, or .json config above.\n\n"
                "def on_frame():\n"
                "    pass\n"
            )
        return self._code_editor

    def _apply_code_editor_lang(self, lang_idx: int) -> None:
        editor = self._ensure_code_editor()
        if hasattr(editor, "set_language") and hasattr(ed.TextEditor, "Language"):
            lang_enum = ed.TextEditor.Language
            langs = [
                getattr(lang_enum, "python", None),
                getattr(lang_enum, "lua", None),
                getattr(lang_enum, "glsl", None),
                getattr(lang_enum, "cpp", getattr(lang_enum, "c_plus_plus", None)),
                getattr(lang_enum, "json", None),
            ]
            if 0 <= lang_idx < len(langs) and langs[lang_idx] is not None:
                lang_obj = langs[lang_idx]() if callable(langs[lang_idx]) else langs[lang_idx]
                editor.set_language(lang_obj)
        elif hasattr(editor, "set_language_definition") and hasattr(ed.TextEditor, "LanguageDefinition"):
            ld = ed.TextEditor.LanguageDefinition
            langs = [ld.python(), ld.lua(), ld.glsl(), ld.c_plus_plus(), ld.json()]
            if 0 <= lang_idx < len(langs):
                editor.set_language_definition(langs[lang_idx])

    def _on_code_path_tab_complete(self, data: imgui.InputTextCallbackData) -> int:
        import os
        raw = data.buf
        if not raw:
            return 0
        has_tilde = raw.startswith("~")
        home = os.path.expanduser("~")
        expanded = os.path.expanduser(raw)
        if expanded.endswith(os.sep) and os.path.isdir(expanded):
            parent, prefix = expanded, ""
        else:
            parent = os.path.dirname(expanded) or "."
            prefix = os.path.basename(expanded)
        if not os.path.isdir(parent):
            return 0
        try:
            entries = sorted(os.listdir(parent), key=str.lower)
        except OSError:
            return 0
        matches = []
        for name in entries:
            if not prefix and name.startswith("."):
                continue
            if name.startswith(prefix):
                full = os.path.join(parent, name)
                is_dir = os.path.isdir(full)
                disp = ("~" + full[len(home):]) if (has_tilde and full.startswith(home)) else full
                if is_dir and not disp.endswith(os.sep):
                    disp += os.sep
                matches.append(disp)
        self._code_path_matches = matches
        if not matches:
            return 0
        target = matches[0] if len(matches) == 1 else os.path.commonprefix(matches)
        if len(target) > len(raw):
            data.delete_chars(0, data.buf_text_len)
            data.insert_chars(0, target)
            self._code_editor_path = target
        return 0

    def _update_code_editor_diagnostics(self, editor) -> None:
        from imgui_bundle import imgui_color_text_edit as ed
        if not hasattr(editor, "add_squiggle"):
            return
        if self._code_editor_lang != 0:
            if getattr(self, "_last_diag_key", None) is not None:
                editor.clear_squiggles()
                if hasattr(editor, "clear_markers"):
                    editor.clear_markers()
                self._last_diag_key = None
            return
        text = editor.get_text()
        key = (self._code_editor_lang, text)
        if getattr(self, "_last_diag_key", None) == key:
            return
        self._last_diag_key = key

        editor.clear_squiggles()
        if hasattr(editor, "clear_markers"):
            editor.clear_markers()

        import ast, builtins, importlib
        lines = text.splitlines()
        red_wave = 0xFF3B3BFF
        red_gutter = 0x442222FF
        sq_style = getattr(getattr(ed.TextEditor, "SquiggleStyle", None), "wave", 0)

        def mark_span(lineno: int, col: int, length: int, msg: str) -> None:
            r = max(0, lineno - 1)
            c0 = max(0, col)
            c1 = max(c0 + 1, c0 + max(1, length))
            editor.add_squiggle(ed.TextEditor.DocPos(r, c0), ed.TextEditor.DocPos(r, c1), 1, red_wave, msg, sq_style)
            if hasattr(editor, "add_marker"):
                editor.add_marker(r, red_gutter, 0x00000000, msg, msg)

        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            if exc.lineno:
                ln = lines[exc.lineno - 1] if 0 < exc.lineno <= len(lines) else ""
                col = max(0, (exc.offset or 1) - 1)
                mark_span(exc.lineno, col, max(1, len(ln) - col), f"SyntaxError: {exc.msg}")
            return

        defined = set(dir(builtins)) | {"__name__", "__file__", "__doc__", "on_frame", "get_input", "log", "frame"}
        defined.update(self._py_ns.keys())
        defined.update(getattr(self.script_engine, "active_ns", {}).keys())

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                defined.add(node.name)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                        defined.add(a.arg)
                    if node.args.vararg:
                        defined.add(node.args.vararg.arg)
                    if node.args.kwarg:
                        defined.add(node.args.kwarg.arg)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    defined.add(alias.asname or alias.name.split(".", 1)[0])
                    try:
                        importlib.import_module(alias.name)
                    except Exception:
                        ln = lines[node.lineno - 1] if node.lineno <= len(lines) else ""
                        idx = ln.find(alias.name)
                        mark_span(node.lineno, idx if idx >= 0 else 0, len(alias.name), f"Unresolved module: '{alias.name}'")
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    defined.add(alias.asname or alias.name)
                if node.module and node.level == 0:
                    ln = lines[node.lineno - 1] if node.lineno <= len(lines) else ""
                    try:
                        mod = importlib.import_module(node.module)
                        for alias in node.names:
                            if alias.name != "*" and not hasattr(mod, alias.name):
                                idx = ln.rfind(alias.name)
                                mark_span(node.lineno, idx if idx >= 0 else 0, len(alias.name), f"'{alias.name}' does not exist in '{node.module}'")
                    except Exception:
                        idx = ln.find(node.module)
                        mark_span(node.lineno, idx if idx >= 0 else 0, len(node.module), f"Unresolved module: '{node.module}'")
            elif isinstance(node, ast.ExceptHandler) and node.name:
                defined.add(node.name)
            elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Param)):
                defined.add(node.id)
            elif isinstance(node, ast.comprehension):
                for sub in ast.walk(node.target):
                    if isinstance(sub, ast.Name):
                        defined.add(sub.id)

        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id not in defined:
                mark_span(node.lineno, node.col_offset, len(node.id), f"Undefined reference: '{node.id}'")

    def _render_code_editor_autocomplete(self, editor) -> None:
        import ast, builtins, importlib, keyword, re
        from imgui_bundle import imgui_color_text_edit as ed
        if not hasattr(editor, "get_main_cursor_position"):
            return
        pos = editor.get_main_cursor_position()
        text = editor.get_text()
        lines = text.splitlines()
        if pos.line >= len(lines):
            return
        line_str = lines[pos.line][:pos.index]
        m = re.search(r"(?:([A-Za-z_][A-Za-z0-9_.]*)\.)?([A-Za-z_][A-Za-z0-9_]*)?$", line_str)
        chain = m.group(1) if m else None
        prefix = (m.group(2) or "") if m else ""
        force_open = imgui.is_key_pressed(imgui.Key.space) and imgui.get_io().key_ctrl
        if not force_open and not chain and len(prefix) < 2:
            self._ac_open = False
            return

        pool: set[str] = set()
        if self._code_editor_lang == 0:
            env: dict[str, object] = {**builtins.__dict__, **self._py_ns, **getattr(self.script_engine, "active_ns", {})}
            tree = None
            candidates = [text]
            if pos.line < len(lines):
                fixed_lines = list(lines)
                fixed_lines[pos.line] = re.sub(r"[A-Za-z_][A-Za-z0-9_.]*\.[A-Za-z0-9_]*$", "pass", fixed_lines[pos.line])
                candidates.append("\n".join(fixed_lines))
                candidates.append("\n".join(lines[:pos.line]))
            for cand in candidates:
                try:
                    tree = ast.parse(cand)
                    break
                except SyntaxError:
                    continue
            if tree is not None:
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        pool.add(node.name)
                        if isinstance(node, ast.ClassDef):
                            class_members = {n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
                            for sub in node.body:
                                if isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name):
                                    class_members.add(sub.target.id)
                            env[node.name] = type(node.name, (), {k: None for k in class_members})
                    elif isinstance(node, ast.Import):
                        for alias in node.names:
                            bound = alias.asname or alias.name.split(".", 1)[0]
                            pool.add(bound)
                            try:
                                env[bound] = importlib.import_module(alias.name if alias.asname else bound)
                            except Exception:
                                pass
                    elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                        try:
                            mod = importlib.import_module(node.module)
                            for alias in node.names:
                                if alias.name == "*":
                                    for k in getattr(mod, "__all__", [x for x in dir(mod) if not x.startswith("_")]):
                                        pool.add(k)
                                        env[k] = getattr(mod, k, None)
                                else:
                                    bound = alias.asname or alias.name
                                    pool.add(bound)
                                    if hasattr(mod, alias.name):
                                        env[bound] = getattr(mod, alias.name)
                        except Exception:
                            pass
                    elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name):
                        cls_obj = env.get(node.value.func.id)
                        if cls_obj is not None:
                            for t in node.targets:
                                if isinstance(t, ast.Name):
                                    env[t.id] = cls_obj


            if chain:
                parts = chain.split(".")
                cur = env.get(parts[0])
                if cur is None:
                    try:
                        cur = importlib.import_module(parts[0])
                    except Exception:
                        cur = None
                for part in parts[1:]:
                    if cur is None:
                        break
                    if hasattr(cur, part):
                        cur = getattr(cur, part)
                    else:
                        try:
                            cur = importlib.import_module(f"{getattr(cur, '__name__', parts[0])}.{part}")
                        except Exception:
                            cur = None
                if cur is not None:
                    pool = {attr for attr in dir(cur) if not attr.startswith("__")}
                else:
                    pool = set()
            else:
                pool.update(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{2,}\b", text))
                pool.update(keyword.kwlist)
                pool.update(dir(builtins))
                pool.update(("on_frame", "get_input", "log", "frame"))
        else:
            if chain:
                return
            pool.update(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{2,}\b", text))
            if self._code_editor_lang == 2:
                pool.update(("uniform", "attribute", "varying", "vec2", "vec3", "vec4", "mat3", "mat4", "float", "int", "void",
                             "MVPMatrix", "OutputSize", "TextureSize", "InputSize", "FrameCount", "FrameDirection",
                             "VertexCoord", "TexCoord", "FragColor", "texture2D", "texture", "mix", "clamp", "smoothstep", "pow", "dot"))

        matches = sorted([w for w in pool if w.startswith(prefix) and w != prefix], key=lambda s: (s.startswith("_"), len(s), s.lower()))[:16]
        if not matches:
            self._ac_open = False
            return

        idx = getattr(self, "_ac_idx", 0) % len(matches)
        if imgui.is_key_pressed(imgui.Key.down_arrow):
            idx = (idx + 1) % len(matches)
        elif imgui.is_key_pressed(imgui.Key.up_arrow):
            idx = (idx - 1) % len(matches)
        self._ac_idx = idx

        def apply_choice(choice: str) -> None:
            start_pos = ed.TextEditor.DocPos(pos.line, pos.index - len(prefix))
            end_pos = ed.TextEditor.DocPos(pos.line, pos.index)
            if hasattr(editor, "replace_section_text"):
                editor.replace_section_text(start_pos, end_pos, choice)
            elif hasattr(editor, "insert_section_text"):
                editor.insert_section_text(end_pos, choice[len(prefix):])
            self._ac_open = False

        if imgui.is_key_pressed(imgui.Key.tab):
            apply_choice(matches[idx])
            return

        win_pos = imgui.get_window_pos()
        imgui.set_next_window_pos((win_pos.x + 70.0, win_pos.y + 115.0))
        imgui.set_next_window_size((280.0, min(230.0, 22.0 * len(matches) + 12.0)))
        flags = (imgui.WindowFlags_.no_title_bar | imgui.WindowFlags_.no_resize |
                 imgui.WindowFlags_.no_move | imgui.WindowFlags_.no_focus_on_appearing |
                 imgui.WindowFlags_.no_saved_settings)
        if imgui.begin("##CodeEditorAutocomplete", None, flags):
            for i, item in enumerate(matches):
                if imgui.selectable(item, i == idx)[0]:
                    apply_choice(item)
        imgui.end()

    def _save_core_option_change(self, key: str, val: str) -> None:
        self.dynamic_core_options[key] = val
        if self.on_core_option_changed is not None:
            self.on_core_option_changed(key, val)
        try:
            opt_path = self._core_options_path_for(self.core_name)
            opt_path.parent.mkdir(parents=True, exist_ok=True)
            opt_path.write_text(json.dumps(self.dynamic_core_options, indent=2))
        except Exception:
            pass

    @staticmethod
    def _parse_opt_cat(raw_cat: str) -> tuple[str, str, str]:
        """Splits 'Sidebar|Tab::Section' into (sidebar, tab, section)."""
        base, sec = (raw_cat.split("::", 1) + [""])[:2]
        sidebar, tab = (base.split("|", 1) + [""])[:2]
        return (sidebar.strip() or "General"), tab.strip(), sec.strip()

    def _show_core_opt_tooltip(self, desc_txt: str, key: str) -> None:
        mx, my = imgui.get_mouse_pos()
        io = imgui.get_io()
        tx = min(mx + 12.0, max(8.0, io.display_size.x - 440.0))
        ty = min(my + 36.0, max(8.0, io.display_size.y - 90.0))
        imgui.set_next_window_pos((tx, ty), imgui.Cond_.always)
        imgui.begin_tooltip()
        imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + 420.0)
        imgui.text_unformatted(f"{desc_txt}\n({key})" if desc_txt else key)
        imgui.pop_text_wrap_pos()
        imgui.end_tooltip()

    def _render_single_core_option(self, suf: str, key: str, choices: list[str], label: str, combo_w: float, inline_form: bool = False, show_tooltip: bool = False) -> None:
        cur_val = self.dynamic_core_options.get(key, choices[0])
        desc_txt = self.dynamic_option_descriptions.get(key, "")
        is_bool = set(choices) == {"false", "true"} and len(choices) == 2
        is_hidden = not self.dynamic_option_visible.get(key, True)
        if is_hidden:
            imgui.push_style_color(imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled))

        if is_bool:
            checked = (cur_val == "true")
            ch_b, new_b = imgui.checkbox(f"{label}##opt_{suf}_{key}", checked)
            if imgui.is_item_hovered():
                self._core_opt_hovered = (label, desc_txt, key)
                if show_tooltip:
                    self._show_core_opt_tooltip(desc_txt, key)
            if ch_b:
                self._save_core_option_change(key, "true" if new_b else "false")
            if is_hidden:
                imgui.pop_style_color()
            return

        if inline_form:
            imgui.align_text_to_frame_padding()
            imgui.text_unformatted(f"{label}:")
            if imgui.is_item_hovered():
                self._core_opt_hovered = (label, desc_txt, key)
                if show_tooltip:
                    self._show_core_opt_tooltip(desc_txt, key)
            imgui.table_next_column()
            imgui.set_next_item_width(combo_w)
        else:
            imgui.text_wrapped(label)
            if imgui.is_item_hovered():
                self._core_opt_hovered = (label, desc_txt, key)
                if show_tooltip:
                    self._show_core_opt_tooltip(desc_txt, key)
            imgui.set_next_item_width(combo_w)

        if imgui.begin_combo(f"##opt_{suf}_{key}", cur_val):
            for choice in choices:
                is_sel = (choice == cur_val)
                clicked, _ = imgui.selectable(choice, is_sel)
                if clicked:
                    self._save_core_option_change(key, choice)
                if is_sel:
                    imgui.set_item_default_focus()
            imgui.end_combo()
        if imgui.is_item_hovered():
            self._core_opt_hovered = (label, desc_txt, key)
            if show_tooltip:
                self._show_core_opt_tooltip(desc_txt, key)
        if is_hidden:
            imgui.pop_style_color()

    def _render_section_items(self, suf: str, items: list[tuple[str, list[str], str]], show_tooltip: bool = False) -> None:
        combos = [(k, ch, lbl) for k, ch, lbl in items if not (set(ch) == {"false", "true"} and len(ch) == 2)]
        bools  = [(k, ch, lbl) for k, ch, lbl in items if (set(ch) == {"false", "true"} and len(ch) == 2)]

        if combos:
            avail_w = imgui.get_content_region_avail().x
            val_col_w = min(260.0, max(160.0, avail_w * 0.36))
            if imgui.begin_table(f"OptForm_{suf}_{combos[0][0]}", 2, imgui.TableFlags_.sizing_fixed_fit):
                imgui.table_setup_column("Lbl", imgui.TableColumnFlags_.width_stretch)
                imgui.table_setup_column("Val", imgui.TableColumnFlags_.width_fixed, val_col_w)
                for key, choices, label in combos:
                    imgui.table_next_row()
                    imgui.table_next_column()
                    self._render_single_core_option(suf, key, choices, label, val_col_w, inline_form=True, show_tooltip=show_tooltip)
                imgui.end_table()

        if bools:
            cols = 2 if imgui.get_content_region_avail().x >= 380.0 else 1
            if imgui.begin_table(f"OptBools_{suf}_{bools[0][0]}", cols, imgui.TableFlags_.sizing_stretch_same):
                for idx, (key, choices, label) in enumerate(bools):
                    if idx % cols == 0:
                        imgui.table_next_row()
                    imgui.table_next_column()
                    self._render_single_core_option(suf, key, choices, label, 0.0, inline_form=False, show_tooltip=show_tooltip)
                imgui.end_table()

    def _render_core_options_contents(self, is_popup: bool) -> None:
        suf = "Menu" if is_popup else "Win"
        if is_popup:
            imgui.text_colored(self._theme_accent(), f"{self._display_core_name()} Options:")
        show_hidden = getattr(self, "_core_opt_show_hidden", False)
        hidden_cnt = sum(1 for k in self.dynamic_option_choices if not self.dynamic_option_visible.get(k, True))
        extra_w = (165.0 if hidden_cnt > 0 or show_hidden else 0.0) + (55.0 if is_popup else 0.0)
        filter_w = (340.0 if is_popup else max(160.0, imgui.get_content_region_avail().x - extra_w))
        imgui.set_next_item_width(filter_w)
        _, self._core_opt_filter = imgui.input_text_with_hint(
            f"##CoreOptFilter{suf}",
            "Filter options (e.g. resolution, vsync, audio)...",
            self._core_opt_filter,
        )
        if hidden_cnt > 0 or show_hidden:
            imgui.same_line()
            _, self._core_opt_show_hidden = imgui.checkbox(f"Show Hidden ({hidden_cnt})##CoreOptShowHid{suf}", show_hidden)
            if imgui.is_item_hovered():
                imgui.set_tooltip("Override core option visibility (RETRO_ENVIRONMENT_SET_CORE_OPTIONS_DISPLAY).")
            show_hidden = self._core_opt_show_hidden
        if is_popup:
            imgui.same_line()
            if imgui.button("Float"):
                self.show_core_options = True
                imgui.close_current_popup()
        filt = self._core_opt_filter.strip().lower()

        # Build hierarchy: sidebar -> tab -> section -> [(key, choices, label)]
        tree: dict[str, dict[str, dict[str, list[tuple[str, list[str], str]]]]] = {}
        flat_grouped: dict[str, list[tuple[str, list[str], str]]] = {}
        for key, choices in self.dynamic_option_choices.items():
            if not show_hidden and not self.dynamic_option_visible.get(key, True):
                continue
            label = self.dynamic_option_labels.get(key, key)
            raw_cat = self.dynamic_option_categories.get(key, "General")
            sidebar, tab, sec = self._parse_opt_cat(raw_cat)
            if filt and not any(filt in s.lower() for s in (key, label, sidebar, tab, sec)):
                continue
            tree.setdefault(sidebar, {}).setdefault(tab, {}).setdefault(sec, []).append((key, choices, label))
            flat_name = f"{sidebar} - {tab}" if tab else sidebar
            flat_grouped.setdefault(flat_name, []).append((key, choices, label))

        has_cats = len(tree) > 1 or (len(tree) == 1 and "General" not in tree)

        if not is_popup and has_cats and imgui.get_content_region_avail().x >= 480.0:
            avail_y = imgui.get_content_region_avail().y
            split_h = 6.0
            cur_help_h = getattr(self, "_core_opt_help_h", 120.0)
            help_h = max(56.0, min(cur_help_h, max(56.0, avail_y - 120.0 - split_h)))
            self._core_opt_help_h = help_h
            body_h = max(120.0, avail_y - help_h - split_h - (2.0 * imgui.get_style().item_spacing.y))
            sidebar_names = list(tree.keys())
            if self._core_opt_selected_cat not in tree and sidebar_names:
                self._core_opt_selected_cat = sidebar_names[0]

            if not filt:
                max_lbl_w = max((imgui.calc_text_size(n).x for n in sidebar_names), default=120.0)
                side_w = max(155.0, min(240.0, max_lbl_w + 30.0))
                if imgui.begin_child(f"CoreOptCats_{suf}", imgui.ImVec2(side_w, body_h), imgui.ChildFlags_.borders):
                    for sname in sidebar_names:
                        if imgui.selectable(f"{sname}##cat_nav_{sname}", sname == self._core_opt_selected_cat)[0]:
                            self._core_opt_selected_cat = sname
                imgui.end_child()
                imgui.same_line()

            if imgui.begin_child(f"CoreOptsScroll{suf}", imgui.ImVec2(0.0, body_h), imgui.ChildFlags_.borders):
                show_sides = sidebar_names if filt else [self._core_opt_selected_cat]
                for sname in show_sides:
                    tabs_map = tree.get(sname, {})
                    if not tabs_map:
                        continue
                    # Top-of-page options (tab == "")
                    top_secs = tabs_map.get("", {})
                    for sec_name, items in top_secs.items():
                        if sec_name:
                            imgui.spacing()
                            imgui.text_colored(self._theme_accent(), sec_name)
                            imgui.separator()
                        self._render_section_items(suf, items, show_tooltip=is_popup)

                    named_tabs = [(t, secs) for t, secs in tabs_map.items() if t]
                    if named_tabs:
                        imgui.spacing()
                        if filt:
                            for tname, secs in named_tabs:
                                imgui.text_colored(self._theme_accent(), f"{sname} - {tname}")
                                imgui.separator()
                                for sec_name, items in secs.items():
                                    if sec_name:
                                        imgui.text_disabled(sec_name)
                                    self._render_section_items(suf, items, show_tooltip=is_popup)
                        elif imgui.begin_tab_bar(f"OptTabs_{sname}"):
                            for tname, secs in named_tabs:
                                if imgui.begin_tab_item(tname)[0]:
                                    for sec_name, items in secs.items():
                                        if sec_name:
                                            imgui.spacing()
                                            imgui.text_colored(self._theme_accent(), sec_name)
                                            imgui.separator()
                                        self._render_section_items(suf, items, show_tooltip=is_popup)
                                    imgui.end_tab_item()
                            imgui.end_tab_bar()
            imgui.end_child()

            imgui.invisible_button(f"##CoreOptSplit_{suf}", imgui.ImVec2(-1.0, split_h))
            if imgui.is_item_hovered() or imgui.is_item_active():
                imgui.set_mouse_cursor(imgui.MouseCursor_.resize_ns)
            if imgui.is_item_active():
                dy = imgui.get_io().mouse_delta.y
                if dy != 0.0:
                    self._core_opt_help_h = max(56.0, min(avail_y - 120.0 - split_h, self._core_opt_help_h - dy))

            if imgui.begin_child(f"CoreOptHelp_{suf}", imgui.ImVec2(0.0, help_h), imgui.ChildFlags_.borders):
                if self._core_opt_hovered is not None:
                    h_lbl, h_desc, h_key = self._core_opt_hovered
                    imgui.text_colored(self._theme_accent(), f"{h_lbl}  ({h_key})")
                    imgui.text_wrapped(h_desc if h_desc else "No additional description available.")
                else:
                    imgui.text_disabled("Hover over any option above to view its description.")
            imgui.end_child()
            return

        # Compact / popup view
        child_size = imgui.ImVec2(430.0, 320.0) if is_popup else imgui.ImVec2(0.0, 0.0)
        if imgui.begin_child(f"CoreOptsScroll{suf}", child_size, imgui.ChildFlags_.borders):
            combo_w = 220.0 if is_popup else min(240.0, max(150.0, imgui.get_content_region_avail().x - 12.0))
            for cat_name, items in flat_grouped.items():
                if has_cats:
                    hdr_flags = imgui.TreeNodeFlags_.default_open if filt or cat_name == next(iter(flat_grouped)) else 0
                    if not imgui.collapsing_header(f"{cat_name} ({len(items)})##cat_{suf}_{cat_name}", hdr_flags):
                        continue
                for key, choices, label in items:
                    self._render_single_core_option(suf, key, choices, label, combo_w, inline_form=False, show_tooltip=is_popup)
                    imgui.separator()
        imgui.end_child()

    def _render_core_options_window(self) -> None:
        io = imgui.get_io()
        max_w = max(720.0, io.display_size.x - 40.0)
        req_w = 720.0
        if self.dynamic_option_choices:
            vis_lbls = [self.dynamic_option_labels.get(k, k) for k in self.dynamic_option_choices if self.dynamic_option_visible.get(k, True)]
            cats = {self._parse_opt_cat(self.dynamic_option_categories.get(k, "General"))[0] for k in self.dynamic_option_choices if self.dynamic_option_visible.get(k, True)}
            side_w = max(155.0, min(240.0, max((imgui.calc_text_size(c).x for c in cats), default=120.0) + 30.0)) if len(cats) > 1 or (len(cats) == 1 and "General" not in cats) else 0.0
            longest_lbl = max((imgui.calc_text_size(f"{l}:").x for l in vis_lbls), default=220.0)
            req_w = min(max_w, max(720.0, side_w + longest_lbl + 330.0))
        core_sig = (self._display_core_name(), len(self.dynamic_option_choices))
        if getattr(self, "_core_opt_win_sig", None) != core_sig:
            self._core_opt_win_sig = core_sig
            imgui.set_next_window_size((req_w, 560.0), imgui.Cond_.always)
        else:
            imgui.set_next_window_size((req_w, 560.0), imgui.Cond_.first_use_ever)
        expanded, self.show_core_options = imgui.begin(
            f"{self._display_core_name()} Options###CoreOptionsFloatingWin",
            self.show_core_options,
            imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse,
        )
        if expanded:
            if not self.dynamic_option_choices or self.on_core_option_changed is None:
                imgui.text_disabled("No core options available.")
            else:
                self._render_core_options_contents(is_popup=False)
        imgui.end()

    def _render_shader_params_contents(self, sh_params: list[dict], is_popup: bool) -> None:
        sh_key = str(self.video.shader_path)
        suf = "Menu" if is_popup else "Win"
        if imgui.button(f"Reset All to Defaults##ResetShaderParams{suf}"):
            self.video.shader_params.pop(sh_key, None)
            self.video.save()
            for meta in sh_params:
                if self.on_shader_param_changed is not None:
                    self.on_shader_param_changed(meta["name"], float(meta["default"]))
        if is_popup:
            imgui.same_line()
            if imgui.button("Float / Dock"):
                self.show_shader_params = True
                imgui.close_current_popup()
        imgui.separator()
        child_size = imgui.ImVec2(410.0, 310.0) if is_popup else imgui.ImVec2(0.0, 0.0)
        if imgui.begin_child(
            f"ShaderParamsScroll{suf}",
            child_size,
            imgui.ChildFlags_.borders,
        ):
            for meta in sh_params:
                p_name = meta["name"]
                p_desc = meta.get("desc") or p_name
                p_min = float(meta["min"])
                p_max = float(meta["max"])
                p_step = float(meta.get("step", 0.01))
                cur_v = float(meta["val"])
                fmt = "%.4f" if p_step < 0.005 else ("%.3f" if p_step < 0.05 else "%.2f")
                imgui.text_wrapped(p_desc)
                if imgui.is_item_hovered() and p_desc != p_name:
                    imgui.set_tooltip(f"{p_name} (default: {meta['default']})")
                slider_w = 290.0 if is_popup else max(140.0, imgui.get_content_region_avail().x - 52.0)
                imgui.set_next_item_width(slider_w)
                ch_p, new_v = imgui.slider_float(
                    f"##sp_{suf}_{p_name}",
                    cur_v,
                    p_min,
                    p_max,
                    fmt,
                )
                if ch_p:
                    if self.on_shader_param_changed is not None:
                        self.on_shader_param_changed(p_name, float(new_v))
                    self.video.shader_params.setdefault(sh_key, {})[p_name] = float(new_v)
                    self.video.save()
                imgui.same_line()
                if imgui.small_button(f"Def##rst_{suf}_{p_name}"):
                    def_v = float(meta["default"])
                    if self.on_shader_param_changed is not None:
                        self.on_shader_param_changed(p_name, def_v)
                    if sh_key in self.video.shader_params:
                        self.video.shader_params[sh_key].pop(p_name, None)
                        self.video.save()
                imgui.separator()
        imgui.end_child()

    def _render_shader_params_window(self) -> None:
        imgui.set_next_window_size((440.0, 420.0), imgui.Cond_.first_use_ever)
        sh_title = self.video.shader_path.name if self.video.shader_path else "None"
        expanded, self.show_shader_params = imgui.begin(
            f"Shader Parameters ({sh_title})###ShaderParamsFloatingWin",
            self.show_shader_params,
        )
        if expanded:
            sh_params = (
                self.get_shader_parameters()
                if (self.video.shader_path is not None and self.get_shader_parameters is not None)
                else []
            )
            if not sh_params:
                imgui.text_disabled("No adjustable parameters for the active shader.")
            else:
                self._render_shader_params_contents(sh_params, is_popup=False)
        imgui.end()

    def _render_code_editor_window(self) -> None:
        imgui.set_next_window_size((780.0, 520.0), imgui.Cond_.first_use_ever)
        expanded, self.show_code_editor = imgui.begin("Code / Shader Editor", self.show_code_editor)
        if expanded:
            editor = self._ensure_code_editor()

            imgui.set_next_item_width(310.0)
            if not hasattr(self, "_code_path_tab_cb"):
                self._code_path_tab_cb = self._on_code_path_tab_complete
                self._code_path_matches = []
            ch_path, self._code_editor_path = imgui.input_text_with_hint(
                "##CodeEditorPath",
                "Path to .py, .glsl, .lua, or .json... (Tab to complete)",
                self._code_editor_path,
                imgui.InputTextFlags_.callback_completion,
                self._code_path_tab_cb,
            )
            if ch_path:
                self._code_path_matches = []
            if getattr(self, "_code_path_matches", None) and len(self._code_path_matches) > 1:
                imgui.set_next_window_pos((imgui.get_item_rect_min().x, imgui.get_item_rect_max().y + 2.0))
                imgui.set_next_window_size((460.0, min(180.0, 24.0 * len(self._code_path_matches) + 12.0)))
                pop_flags = (
                    imgui.WindowFlags_.no_title_bar
                    | imgui.WindowFlags_.no_resize
                    | imgui.WindowFlags_.no_move
                    | imgui.WindowFlags_.no_saved_settings
                )
                if imgui.begin("##CodePathCompletions", None, pop_flags):
                    for m in self._code_path_matches[:30]:
                        if imgui.selectable(m, False)[0]:
                            self._code_editor_path = m
                            self._code_path_matches = []
                imgui.end()
            imgui.same_line()
            if imgui.button("Open"):
                fp = Path(self._code_editor_path.strip()).expanduser()
                if fp.is_file():
                    editor.set_text(fp.read_text(encoding="utf-8", errors="replace"))
                    ext = fp.suffix.lower()
                    ext_map = {".py": 0, ".lua": 1, ".glsl": 2, ".frag": 2, ".vert": 2, ".c": 3, ".cpp": 3, ".h": 3, ".json": 4}
                    if ext in ext_map:
                        self._code_editor_lang = ext_map[ext]
                        self._apply_code_editor_lang(self._code_editor_lang)
                    self._code_editor_status = f"Loaded {fp.name}"
                else:
                    self._code_editor_status = "File not found."

            imgui.same_line()
            if imgui.button("Save") and self._code_editor_path.strip():
                fp = Path(self._code_editor_path.strip()).expanduser()
                try:
                    fp.parent.mkdir(parents=True, exist_ok=True)
                    fp.write_text(editor.get_text(), encoding="utf-8")
                    self._code_editor_status = f"Saved {fp.name}"
                except Exception as exc:
                    self._code_editor_status = f"Save error: {exc}"

            imgui.same_line()
            if self.video.shader_path is not None and imgui.button("Active Shader"):
                sp = self.video.shader_path
                if sp.suffix.lower() == ".glslp":
                    for line in sp.read_text(errors="replace").splitlines():
                        if line.strip().startswith("shader0"):
                            rel = line.split("=", 1)[1].strip().strip("\"'")
                            cand = (sp.parent / rel).resolve()
                            if cand.is_file():
                                sp = cand
                            break
                if sp.is_file():
                    self._code_editor_path = str(sp)
                    editor.set_text(sp.read_text(encoding="utf-8", errors="replace"))
                    self._code_editor_lang = 2
                    self._apply_code_editor_lang(2)
                    self._code_editor_status = f"Loaded {sp.name}"

            imgui.set_next_item_width(115.0)
            ch_lang, new_lang = imgui.combo(
                "Syntax", self._code_editor_lang, ["Python", "Lua", "GLSL", "C/C++", "JSON"]
            )
            if ch_lang:
                self._code_editor_lang = new_lang
                self._apply_code_editor_lang(new_lang)

            imgui.same_line()
            ch_mm, self._code_editor_minimap = imgui.checkbox("Minimap", self._code_editor_minimap)
            if ch_mm:
                editor.set_show_mini_map_enabled(self._code_editor_minimap)

            imgui.same_line()
            if imgui.button("Run in Live Injector"):
                lang_str = "lua" if self._code_editor_lang == 1 else "python"
                self.script_engine.script_path = ""
                if self.script_engine.inject_code(editor.get_text(), lang=lang_str):
                    self._code_editor_status = f"Injected {lang_str} hook into LiveScriptEngine!"
                else:
                    self._code_editor_status = self.script_engine.last_error or "Injection failed."

            if self._code_editor_status:
                imgui.same_line()
                imgui.text_colored(self._theme_accent(), self._code_editor_status)

            imgui.separator()

            # Use a monospace font from UIFontManager if available so cursor columns align accurately
            mono_fnt = None
            for k, fnt in self.ui.font_mgr.fonts.items():
                if any(m in k.lower() for m in ("mono", "code", "hack", "consolas", "courier")):
                    mono_fnt = fnt
                    break
            if mono_fnt is not None:
                try:
                    imgui.push_font(mono_fnt, self.ui.font_mgr.font_size * self.ui.font_mgr.font_scale)
                except TypeError:
                    imgui.push_font(mono_fnt)

            if imgui.small_button("Undo") and hasattr(editor, "undo") and editor.can_undo():
                editor.undo()
            imgui.same_line()
            if imgui.small_button("Redo") and hasattr(editor, "redo") and editor.can_redo():
                editor.redo()
            if hasattr(editor, "is_word_wrap_enabled"):
                imgui.same_line()
                ww = editor.is_word_wrap_enabled()
                ch_ww, ww = imgui.checkbox("Wrap", ww)
                if ch_ww:
                    editor.set_word_wrap_enabled(ww)
            if hasattr(editor, "is_show_whitespaces_enabled"):
                imgui.same_line()
                ws = editor.is_show_whitespaces_enabled()
                ch_ws, ws = imgui.checkbox("Spaces", ws)
                if ch_ws:
                    editor.set_show_whitespaces_enabled(ws)
                    if hasattr(editor, "set_show_indentation_guides_enabled"):
                        editor.set_show_indentation_guides_enabled(ws)
            if hasattr(editor, "is_show_scrollbar_mini_map_enabled"):
                imgui.same_line()
                sb = editor.is_show_scrollbar_mini_map_enabled()
                ch_sb, sb = imgui.checkbox("Ticks", sb)
                if ch_sb:
                    editor.set_show_scrollbar_mini_map_enabled(sb)
            imgui.same_line()
            imgui.set_next_item_width(140.0)
            _, self._code_find_q = imgui.input_text_with_hint("##CodeFind", "Find (Ctrl+F)...", getattr(self, "_code_find_q", ""))
            if imgui.is_key_pressed(imgui.Key.f) and imgui.get_io().key_ctrl:
                imgui.set_keyboard_focus_here(-1)
            if getattr(self, "_code_find_q", "") and hasattr(editor, "add_squiggle"):
                from imgui_bundle import imgui_color_text_edit as ed
                q = self._code_find_q
                bg_style = getattr(getattr(ed.TextEditor, "SquiggleStyle", None), "background", 1)
                for li, ln in enumerate(editor.get_text().splitlines()):
                    pos = ln.find(q)
                    while pos != -1:
                        editor.add_squiggle(ed.TextEditor.DocPos(li, pos), ed.TextEditor.DocPos(li, pos + len(q)), 2, 0x5533AAFF, f"Match: {q}", bg_style)
                        pos = ln.find(q, pos + len(q))
            avail = imgui.get_content_region_avail()
            try:
                editor.render("##VyperCodeEditor", avail, True)
            except TypeError:
                editor.render("##VyperCodeEditor", False, avail, True)
            self._render_code_editor_api_tooltip(editor)
            self._update_code_editor_diagnostics(editor)
            self._render_code_editor_autocomplete(editor)

            if mono_fnt is not None:
                imgui.pop_font()
        imgui.end()

    def _render_native_controls_window(self) -> None:
        from .vyper_native_core import (
            NATIVE_AXIS_SLOTS,
            NATIVE_PAD_ACTIONS,
            _sdl_axis_name,
            _sdl_btn_name,
            _sdl_key_name,
        )

        imgui.set_next_window_size((860.0, 560.0), imgui.Cond_.first_use_ever)
        expanded, self.show_native_controls = imgui.begin(
            f"Native Controller Settings ({self._display_core_name()})###NativeControlsWin",
            self.show_native_controls,
        )
        if not expanded:
            imgui.end()
            return

        if not getattr(self.core, "is_native_vyper", False):
            imgui.text_disabled(f"Load a VyperNative core (e.g. pcsx2_vyper{(".dll" if sys.platform == "win32" else ".so")}) to configure direct SDL2 bindings.")
            imgui.end()
            return

        imgui.text("Port:")
        imgui.same_line()
        if imgui.radio_button("Port 1 (P1)##NatP1", self.active_port == 0):
            self.active_port = 0
            self.native_listening_for = None
        imgui.same_line()
        if imgui.radio_button("Port 2 (P2)##NatP2", self.active_port == 1):
            self.active_port = 1
            self.native_listening_for = None

        prof = self.core.get_native_profile(self.active_port)
        imgui.same_line(0.0, 24.0)
        if imgui.button("Reset Profile to Defaults##NatReset"):
            prof.reset_defaults()
            self.core.save_native_profile(self.active_port)
            self.native_listening_for = None

        if self.native_listening_for is not None:
            k_type, k_tgt = self.native_listening_for
            prompt = (
                "Move a controller stick/trigger"
                if k_type == "axis"
                else ("Press any controller button/trigger" if k_type == "pad_btn" else "Press any keyboard key")
            )
            imgui.text_colored((1.0, 0.85, 0.2, 1.0), f"{prompt} for [{k_tgt}] (Del = Unbind, Esc = Cancel)...")
        else:
            imgui.text_disabled("Direct SDL2 -> VyperPadState mapping (bypasses Libretro RetroPad).")

        imgui.separator()
        avail = imgui.get_content_region_avail()
        left_w = max(360.0, avail.x * 0.54)

        if imgui.begin_child("NativeBindPane", imgui.ImVec2(left_w, 0.0), imgui.ChildFlags_.borders):
            imgui.text_colored(self._theme_accent(), "Digital Buttons")
            tflags = (
                imgui.TableFlags_.borders_inner_h
                | imgui.TableFlags_.row_bg
                | imgui.TableFlags_.sizing_stretch_prop
            )
            if imgui.begin_table("NatBtnTable", 3, tflags):
                imgui.table_setup_column("Native Input", imgui.TableColumnFlags_.width_stretch, 0.36)
                imgui.table_setup_column("Controller", imgui.TableColumnFlags_.width_stretch, 0.34)
                imgui.table_setup_column("Keyboard", imgui.TableColumnFlags_.width_stretch, 0.30)
                imgui.table_headers_row()

                for bit_idx, label, _grp in NATIVE_PAD_ACTIONS:
                    imgui.table_next_row()
                    imgui.table_next_column()
                    imgui.text_unformatted(label)

                    imgui.table_next_column()
                    wait_p = self.native_listening_for == ("pad_btn", bit_idx)
                    p_txt = (
                        "Listening...##np"
                        if wait_p
                        else f"{_sdl_btn_name(prof.pad_btn_for_bit.get(bit_idx))}##np_{bit_idx}"
                    )
                    if imgui.button(p_txt, (-1.0, 0.0)):
                        self.native_listening_for = ("pad_btn", bit_idx)

                    imgui.table_next_column()
                    wait_k = self.native_listening_for == ("key_btn", bit_idx)
                    k_txt = (
                        "Listening...##nk"
                        if wait_k
                        else f"{_sdl_key_name(prof.key_for_bit.get(bit_idx))}##nk_{bit_idx}"
                    )
                    if imgui.button(k_txt, (-1.0, 0.0)):
                        self.native_listening_for = ("key_btn", bit_idx)
                imgui.end_table()

            imgui.spacing()
            imgui.text_colored(self._theme_accent(), "Analog Axes & Triggers")
            if imgui.begin_table("NatAxisTable", 2, tflags):
                imgui.table_setup_column("Native Axis", imgui.TableColumnFlags_.width_stretch, 0.45)
                imgui.table_setup_column("SDL2 Axis", imgui.TableColumnFlags_.width_stretch, 0.55)
                imgui.table_headers_row()
                for slot, label in NATIVE_AXIS_SLOTS:
                    imgui.table_next_row()
                    imgui.table_next_column()
                    imgui.text_unformatted(label)
                    imgui.table_next_column()
                    wait_a = self.native_listening_for == ("axis", slot)
                    a_txt = (
                        "Move stick/trigger...##na"
                        if wait_a
                        else f"{_sdl_axis_name(prof.axis_map.get(slot))}##na_{slot}"
                    )
                    if imgui.button(a_txt, (-1.0, 0.0)):
                        self.native_listening_for = ("axis", slot)
                imgui.end_table()
        imgui.end_child()

        imgui.same_line()
        if imgui.begin_child("NativeVisPane", imgui.ImVec2(0.0, 0.0), imgui.ChildFlags_.borders):
            imgui.text_colored(self._theme_accent(), f"Live DualShock / Pad Telemetry (P{self.active_port + 1})")
            snap = self.core.get_pad_snapshot(self.active_port)
            btns = snap["buttons"]

            dl = imgui.get_window_draw_list()
            p0 = imgui.get_cursor_screen_pos()
            vis_w = max(260.0, imgui.get_content_region_avail().x)
            vis_h = 245.0
            imgui.dummy(imgui.ImVec2(vis_w, vis_h))

            acc_u32 = imgui.get_color_u32(self._theme_accent())
            dim_u32 = imgui.get_color_u32((0.20, 0.23, 0.28, 1.0))
            ring_u32 = imgui.get_color_u32((0.40, 0.46, 0.54, 0.85))
            txt_u32 = imgui.get_color_u32(imgui.Col_.text)

            bar_w = (vis_w - 48.0) * 0.5
            for idx_s, (sh_lbl, tr_lbl, b_bit, tr_val) in enumerate((
                ("L1", "L2", 10, snap["l2"]),
                ("R1", "R2", 11, snap["r2"]),
            )):
                bx = p0.x + 12.0 + idx_s * (bar_w + 24.0)
                by = p0.y + 8.0
                dl.add_rect_filled(imgui.ImVec2(bx, by), imgui.ImVec2(bx + bar_w, by + 16.0), dim_u32, 3.0)
                fill_w = bar_w * (tr_val / 255.0)
                if fill_w > 1.0:
                    dl.add_rect_filled(imgui.ImVec2(bx, by), imgui.ImVec2(bx + fill_w, by + 16.0), acc_u32, 3.0)
                dl.add_text(imgui.ImVec2(bx + 4.0, by + 1.0), txt_u32, f"{tr_lbl}: {tr_val}")
                by2 = by + 22.0
                b_on = bool(btns & (1 << b_bit))
                dl.add_rect_filled(
                    imgui.ImVec2(bx, by2), imgui.ImVec2(bx + bar_w, by2 + 18.0), acc_u32 if b_on else dim_u32, 4.0
                )
                dl.add_text(imgui.ImVec2(bx + bar_w * 0.42, by2 + 2.0), txt_u32, sh_lbl)

            cy_mid = p0.y + 96.0
            d_cx = p0.x + vis_w * 0.24
            f_cx = p0.x + vis_w * 0.76
            dpad_defs = [(4, 0, -18, "U"), (5, 0, 18, "D"), (6, -18, 0, "L"), (7, 18, 0, "R")]
            for b_bit, ox, oy, ch in dpad_defs:
                on = bool(btns & (1 << b_bit))
                dl.add_rect_filled(
                    imgui.ImVec2(d_cx + ox - 10, cy_mid + oy - 10),
                    imgui.ImVec2(d_cx + ox + 10, cy_mid + oy + 10),
                    acc_u32 if on else dim_u32,
                    3.0,
                )
                dl.add_text(imgui.ImVec2(d_cx + ox - 4, cy_mid + oy - 7), txt_u32, ch)

            mid_x = p0.x + vis_w * 0.5
            for idx_c, (b_bit, lbl_c) in enumerate(((2, "SEL"), (3, "STA"))):
                cx_c = mid_x + (-24.0 if idx_c == 0 else 24.0)
                on = bool(btns & (1 << b_bit))
                dl.add_rect_filled(
                    imgui.ImVec2(cx_c - 18, cy_mid - 8), imgui.ImVec2(cx_c + 18, cy_mid + 8), acc_u32 if on else dim_u32, 4.0
                )
                dl.add_text(imgui.ImVec2(cx_c - 11, cy_mid - 7), txt_u32, lbl_c)

            face_defs = [(9, 0, -18, "^"), (0, 0, 18, "X"), (1, -18, 0, "[]"), (8, 18, 0, "O")]
            for b_bit, ox, oy, ch in face_defs:
                on = bool(btns & (1 << b_bit))
                dl.add_circle_filled(imgui.ImVec2(f_cx + ox, cy_mid + oy), 11.0, acc_u32 if on else dim_u32)
                dl.add_text(imgui.ImVec2(f_cx + ox - (5 if len(ch) > 1 else 3), cy_mid + oy - 7), txt_u32, ch)

            st_y = p0.y + 184.0
            rad = 42.0
            ps_on = bool(btns & (1 << 16))
            ps_y = st_y - 16.0
            dl.add_circle_filled(imgui.ImVec2(mid_x, ps_y), 12.0, acc_u32 if ps_on else dim_u32, 24)
            dl.add_circle(imgui.ImVec2(mid_x, ps_y), 12.0, acc_u32 if ps_on else ring_u32, 24, 1.5 if ps_on else 1.0)
            dl.add_text(imgui.ImVec2(mid_x - 6.0, ps_y - 7.0), txt_u32, "PS")
            for idx_st, (st_lbl, ax_x, ax_y, dz_v, l3_bit) in enumerate((
                ("L-Stick", snap["lx"], snap["ly"], prof.left_deadzone, 14),
                ("R-Stick", snap["rx"], snap["ry"], prof.right_deadzone, 15),
            )):
                scx = p0.x + vis_w * (0.28 if idx_st == 0 else 0.72)
                l3_on = bool(btns & (1 << l3_bit))
                dl.add_circle_filled(imgui.ImVec2(scx, st_y), rad, dim_u32, 32)
                dl.add_circle(imgui.ImVec2(scx, st_y), rad, acc_u32 if l3_on else ring_u32, 32, 2.0 if l3_on else 1.0)
                dz_r = rad * min(1.0, dz_v / 32767.0)
                if dz_r > 1.0:
                    dl.add_circle(imgui.ImVec2(scx, st_y), dz_r, ring_u32, 24, 1.0)
                nx = max(-1.0, min(1.0, ax_x / 32767.0))
                ny = max(-1.0, min(1.0, ax_y / 32767.0))
                dot_x = scx + nx * (rad - 5.0)
                dot_y = st_y + ny * (rad - 5.0)
                dl.add_line(imgui.ImVec2(scx, st_y), imgui.ImVec2(dot_x, dot_y), acc_u32, 1.5)
                dl.add_circle_filled(imgui.ImVec2(dot_x, dot_y), 5.0, acc_u32)
                dl.add_text(imgui.ImVec2(scx - 36.0, st_y + rad + 4.0), txt_u32, f"{st_lbl} ({ax_x},{ax_y})")

            imgui.separator()
            imgui.text_colored(self._theme_accent(), "Deadzones & Axis Inversion")
            changed = False

            imgui.set_next_item_width(-1.0)
            ch, prof.left_deadzone = imgui.slider_int(
                "Left Deadzone##NatLDZ", prof.left_deadzone, 0, 14000, "L-Stick DZ: %d"
            )
            changed |= ch
            ch, prof.invert_lx = imgui.checkbox("Invert Left X##NatILX", prof.invert_lx)
            changed |= ch
            imgui.same_line()
            ch, prof.invert_ly = imgui.checkbox("Invert Left Y##NatILY", prof.invert_ly)
            changed |= ch

            imgui.spacing()
            imgui.set_next_item_width(-1.0)
            ch, prof.right_deadzone = imgui.slider_int(
                "Right Deadzone##NatRDZ", prof.right_deadzone, 0, 14000, "R-Stick DZ: %d"
            )
            changed |= ch
            ch, prof.invert_rx = imgui.checkbox("Invert Right X##NatIRX", prof.invert_rx)
            changed |= ch
            imgui.same_line()
            ch, prof.invert_ry = imgui.checkbox("Invert Right Y##NatIRY", prof.invert_ry)
            changed |= ch

            if changed:
                self.core.save_native_profile(self.active_port)

        imgui.end_child()
        imgui.end()

    def _render_scout_graph(self, sc) -> None:
        io = imgui.get_io()
        map_w, map_h_px = sc.get_atlas_size() if hasattr(sc, 'get_atlas_size') else (int(getattr(sc, 'MAP_W', 4096)), int(getattr(sc, 'MAP_H', 768)))
        if not getattr(self, '_scout_win_placed', False):
            vp = imgui.get_main_viewport()
            win_w = min(820.0, max(420.0, vp.size.x * 0.56))
            win_h = 240.0
            pos_x = vp.pos.x + max(16.0, vp.size.x - win_w - 20.0)
            pos_y = vp.pos.y + 36.0
            imgui.set_next_window_pos((pos_x, pos_y), imgui.Cond_.appearing)
            imgui.set_next_window_size((win_w, win_h), imgui.Cond_.appearing)
            self.scout_zoom = 4.5
            self.scout_pan_x = 0.0
            self.scout_pan_y = 0.0
            self.scout_follow_player = True
            self._scout_map_tex_id = None
            self._scout_win_placed = True
        opened, self.scout_hud_enabled = imgui.begin('Live Stage Map###ScoutMapWin', self.scout_hud_enabled)
        if opened:
            if hasattr(sc, 'get_live_atlas_xy'):
                _lx, _ly = sc.get_live_atlas_xy()
                live_x, live_y = int(_lx), int(_ly)
            else:
                live_x = int(getattr(sc, '_live_x', 320))
                live_y = int(getattr(sc, '_live_y', 280))
            imgui.text_colored(self._theme_accent(), f'Live Map | Pos: ({live_x}, {live_y}) | Zoom: {self.scout_zoom:.2f}x')
            imgui.same_line()
            if imgui.small_button('Follow'):
                self.scout_pan_x = 0.0
                self.scout_pan_y = 0.0
                self.scout_follow_player = True
            imgui.same_line()
            if imgui.small_button('Overview'):
                self.scout_zoom = 1.2
                self.scout_pan_x = 0.0
                self.scout_pan_y = 0.0
                self.scout_follow_player = False
            dag = getattr(sc, 'save_dag', None)
            if dag is not None:
                imgui.same_line()
                if imgui.small_button('Commit') and hasattr(sc, 'request_dag_commit'):
                    sc.request_dag_commit('manual', '')
                imgui.same_line()
                if imgui.small_button(f'DAG:{len(dag.nodes)}##DagJumpBtn'):
                    imgui.open_popup('##DagAllStagesPopup')
                if imgui.begin_popup('##DagAllStagesPopup'):
                    if not dag.nodes:
                        imgui.text_disabled('No commits yet')
                    else:
                        sids = sorted({n.stage_id for n in dag.nodes.values()}, key=lambda x: (int(x) if str(x).isdigit() else 9999, str(x)))
                        for sid in sids:
                            imgui.separator_text(f'Stage {sid}')
                            for n in dag.nodes_for_stage(sid):
                                tag = ' [PIN]' if n.pinned else ''
                                lbl_txt = f' {n.label}' if n.label else ''
                                kb_s = n.stored_size / 1024.0
                                row = f'{n.node_id}{lbl_txt}{tag}  ({n.world_pos[0]},{n.world_pos[1]})  {kb_s:.1f}KB'
                                if imgui.menu_item(row, '', n.node_id == dag.head_id)[0] and hasattr(sc, 'request_dag_checkout'):
                                    sc.request_dag_checkout(n.node_id)
                    imgui.end_popup()
            res = getattr(sc, '_wram_resolver', None)
            prof = getattr(res, '_cached', None) if res is not None else None
            imgui.same_line()
            if prof is not None:
                imgui.text_colored(imgui.ImVec4(0.45, 0.90, 0.55, 1.0), f'[WRAM: {prof.game}]')
            else:
                imgui.text_disabled('[WRAM: Optical]')
            if res is not None:
                imgui.same_line()
                if imgui.small_button('Reload##WramReloadBtn'):
                    res.reload()
            p0 = imgui.get_cursor_screen_pos()
            avail = imgui.get_content_region_avail()
            map_h = max(60.0, avail.y - 20.0)
            p1 = (p0.x + max(16.0, avail.x), p0.y + map_h)
            imgui.invisible_button('##ScoutMapCanvas', (max(16.0, avail.x), map_h))
            hovered = imgui.is_item_hovered()
            if hovered and abs(io.mouse_wheel) > 0.0:
                self.scout_zoom = max(0.6, min(8.0, self.scout_zoom * (1.2 if io.mouse_wheel > 0 else 0.83)))
            if imgui.is_item_active() and (imgui.is_mouse_dragging(0) or imgui.is_mouse_dragging(2)):
                delta = io.mouse_delta
                self.scout_pan_x += delta.x
                self.scout_pan_y += delta.y
                self.scout_follow_player = False
            dl = imgui.get_window_draw_list()
            dl.push_clip_rect((p0.x + 2.0, p0.y + 2.0), (p1[0] - 2.0, p1[1] - 2.0), True)
            tex_id = getattr(self, '_scout_map_tex_id', None)
            canvas_arr = sc.get_live_map_canvas() if hasattr(sc, 'get_live_map_canvas') else None
            if canvas_arr is not None and hasattr(self, 'ui') and hasattr(self.ui, 'update_rgba_texture'):
                aver = sc.get_atlas_version() if hasattr(sc, 'get_atlas_version') else 0
                if tex_id is None or getattr(self, '_scout_atlas_ver', -1) != aver:
                    tex_id = self.ui.update_rgba_texture('live_stage_map', canvas_arr)
                    import gc as _gc
                    _gc.collect()
                    self._scout_map_tex_id = tex_id
                    self._scout_atlas_ver = aver
                    if hasattr(sc, 'pop_pano_patches'):
                        sc.pop_pano_patches()
                else:
                    patches = sc.pop_pano_patches() if hasattr(sc, 'pop_pano_patches') else []
                    for (px0, py0, sub_rgba) in patches:
                        self.ui.update_rgba_subrect('live_stage_map', map_w, map_h_px, px0, py0, sub_rgba)
            u = float(live_x) / float(max(1, map_w))
            v = float(live_y) / float(max(1, map_h_px))
            fit_scale = min(max(16.0, avail.x) / float(max(1, map_w)), map_h / float(max(1, map_h_px)))
            draw_w = float(map_w) * fit_scale * self.scout_zoom
            draw_h = float(map_h_px) * fit_scale * self.scout_zoom
            if self.scout_follow_player:
                cx = p0.x + avail.x * 0.5 + self.scout_pan_x
                cy = p0.y + map_h * 0.5 + self.scout_pan_y
                img_x0 = cx - u * draw_w
                img_y0 = cy - v * draw_h
            else:
                img_x0 = p0.x + (avail.x - draw_w) * 0.5 + self.scout_pan_x
                img_y0 = p0.y + (map_h - draw_h) * 0.5 + self.scout_pan_y
            if tex_id:
                dl.add_image(imgui.ImTextureRef(tex_id), (img_x0, img_y0), (img_x0 + draw_w, img_y0 + draw_h))
            dag_hit = None
            if dag is not None:
                import math as _m, time as _t
                st_nodes = list(dag.nodes.values())
                lineage = dag.active_lineage_ids()
                if hasattr(sc, 'get_stage_dividers'):
                    for _div in sc.get_stage_dividers():
                        if len(_div) == 4:
                            _sid, _ax0, _ay0, _rh = _div
                        else:
                            _sid, _ax0 = _div
                            _ay0, _rh = 0, map_h_px
                        _dx = img_x0 + (float(_ax0) / float(max(1, map_w))) * draw_w
                        _dy0 = img_y0 + (float(_ay0) / float(max(1, map_h_px))) * draw_h
                        _dy1 = img_y0 + (float(_ay0 + _rh) / float(max(1, map_h_px))) * draw_h
                        if _ax0 > 0:
                            dl.add_line((_dx - 12.0 * fit_scale * self.scout_zoom, _dy0), (_dx - 12.0 * fit_scale * self.scout_zoom, _dy1), 0x44FFFFFF, 1.0)
                        if _ay0 > 0 and _ax0 == 0:
                            dl.add_line((img_x0, _dy0 - 8.0 * fit_scale * self.scout_zoom), (img_x0 + draw_w, _dy0 - 8.0 * fit_scale * self.scout_zoom), 0x33FFFFFF, 1.0)
                        dl.add_text((_dx + 3.0, _dy0 + 3.0), 0x99FFFFFF, f'S{_sid}')
                npos = {}
                for n in st_nodes:
                    if hasattr(sc, 'stage_to_atlas_xy'):
                        _nx, _ny = sc.stage_to_atlas_xy(n.stage_id, n.world_pos[0], n.world_pos[1])
                    else:
                        _nx, _ny = n.world_pos[0], n.world_pos[1]
                    npos[n.node_id] = (img_x0 + (float(_nx) / float(max(1, map_w))) * draw_w, img_y0 + (float(_ny) / float(max(1, map_h_px))) * draw_h)
                for n in st_nodes:
                    if n.parent_id and n.parent_id in npos:
                        in_lin = (n.node_id in lineage) and (n.parent_id in lineage)
                        col = 0xEE00FF88 if in_lin else 0x66AAAAAA
                        dl.add_line(npos[n.parent_id], npos[n.node_id], col, 2.2 if in_lin else 1.2)
                mp = io.mouse_pos
                clusters = []
                for n in st_nodes:
                    px, py = npos[n.node_id]
                    placed = False
                    for cl in clusters:
                        if _m.hypot(px - cl[0], py - cl[1]) <= 8.0:
                            cl[2].append(n)
                            placed = True
                            break
                    if not placed:
                        clusters.append([px, py, [n]])
                pulse = 7.5 + 2.5 * _m.sin(_t.monotonic() * 6.0)
                for cx_n, cy_n, grp in clusters:
                    if len(grp) > 1 and _m.hypot(mp.x - cx_n, mp.y - cy_n) > 18.0:
                        dl.add_circle_filled((cx_n, cy_n), 8.0, 0xCC335577)
                        dl.add_circle((cx_n, cy_n), 8.0, 0xFF00E5FF, 16, 1.5)
                        dl.add_text((cx_n - 4.0, cy_n - 7.0), 0xFFFFFFFF, str(len(grp)))
                        if hovered and _m.hypot(mp.x - cx_n, mp.y - cy_n) <= 10.0:
                            dag_hit = grp[-1]
                        continue
                    for k_i, n in enumerate(grp):
                        if len(grp) > 1:
                            ang = (2.0 * _m.pi * k_i) / float(len(grp))
                            px, py = cx_n + _m.cos(ang) * 14.0, cy_n + _m.sin(ang) * 14.0
                        else:
                            px, py = cx_n, cy_n
                        if n.node_id == dag.head_id:
                            dl.add_circle((px, py), pulse, 0xEE00FF66, 20, 2.0)
                        if n.node_type == 'death':
                            dl.add_line((px - 4, py - 4), (px + 4, py + 4), 0xFF4444EE, 2.0)
                            dl.add_line((px - 4, py + 4), (px + 4, py - 4), 0xFF4444EE, 2.0)
                        elif n.node_type == 'auto':
                            dl.add_circle_filled((px, py), 3.5, 0xDDFFFFFF)
                        else:
                            dc = 0xFF00D4FF if n.pinned else 0xFFFFCC33
                            dl.add_quad_filled((px, py - 6), (px + 5, py), (px, py + 6), (px - 5, py), dc)
                            dl.add_quad((px, py - 6), (px + 5, py), (px, py + 6), (px - 5, py), 0xFF000000, 1.2)
                        if hovered and _m.hypot(mp.x - px, mp.y - py) <= 9.0:
                            dag_hit = n
            dl.pop_clip_rect()
            if dag_hit is not None:
                imgui.begin_tooltip()
                ttl = f'{dag_hit.node_id}  {dag_hit.label}'.strip()
                imgui.text_colored((0.2, 0.9, 1.0, 1.0), ttl + (' [PIN]' if dag_hit.pinned else ''))
                imgui.text(f'{dag_hit.node_type} | Stage {dag_hit.stage_id} | Pos {dag_hit.world_pos}')
                kb_s = dag_hit.stored_size / 1024.0
                kb_r = dag_hit.raw_size / 1024.0
                imgui.text_disabled(f'{"KF" if dag_hit.is_keyframe else "XD"} d={dag_hit.chain_depth} | {kb_s:.1f} KB / {kb_r:.1f} KB')
                th_arr = sc.get_dag_thumb_rgba(dag_hit.node_id) if hasattr(sc, 'get_dag_thumb_rgba') else None
                if th_arr is not None and hasattr(self, 'ui') and hasattr(self.ui, 'update_rgba_texture'):
                    tkey = f'dag_th_{dag_hit.node_id}'
                    tid = self.ui.update_rgba_texture(tkey, th_arr)
                    if tid:
                        imgui.image(imgui.ImTextureRef(tid), (160, 144))
                imgui.end_tooltip()
                if imgui.is_mouse_clicked(0) and hasattr(sc, 'request_dag_checkout'):
                    sc.request_dag_checkout(dag_hit.node_id)
                if imgui.is_mouse_clicked(1):
                    self._dag_ctx_id = dag_hit.node_id
                    self._dag_rename_buf = dag_hit.label
                    imgui.open_popup('##DagNodeCtx')
            if dag is not None and imgui.begin_popup('##DagNodeCtx'):
                cid = getattr(self, '_dag_ctx_id', None)
                cnode = dag.nodes.get(cid) if cid else None
                if cnode is not None:
                    imgui.text_disabled(cnode.node_id)
                    _, self._dag_rename_buf = imgui.input_text('Label', getattr(self, '_dag_rename_buf', ''))
                    if imgui.menu_item('Rename', '', False)[0]:
                        dag.rename_node(cid, self._dag_rename_buf)
                    if imgui.menu_item('Unpin' if cnode.pinned else 'Pin', '', False)[0]:
                        dag.set_pinned(cid, not cnode.pinned)
                    if dag.head_id and (not cid == dag.head_id) and imgui.menu_item('WRAM Diff vs HEAD', '', False)[0]:
                        diffs = dag.wram_diff(dag.head_id, cid, limit=12)
                        print(f'[DAG] diff {dag.head_id} vs {cid}:', [(hex(i), a, b) for i, a, b in diffs], flush=True)
                    if imgui.menu_item('Delete Node', '', False)[0]:
                        dag.delete_node(cid)
                    if imgui.menu_item('Prune Branch', '', False)[0]:
                        dag.prune_branch(cid)
                imgui.end_popup()
            imgui.set_cursor_screen_pos((p0.x + 2.0, p1[1] + 3.0))
            imgui.text_disabled('Scroll:Zoom  Drag:Pan  Follow:Lock Player  Overview:Full Canvas')
        imgui.end()
