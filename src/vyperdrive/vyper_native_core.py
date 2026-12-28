# SPDX-License-Identifier: MIT
# Copyright (c) 2026 InZane84

from __future__ import annotations
from vyperdrive.paths import config_dir as _vd_cfg_dir, data_dir as _vd_data_dir

import sys
from collections import deque
import ctypes, os, threading, time, zlib
from pathlib import Path
from dataclasses import dataclass

VYPER_PIXEL_FORMAT_XRGB8888 = 1
VYPER_GFX_CONTEXT_OPENGL_CORE = 3
VYPER_MEM_SAVE_RAM = 0
VYPER_MEM_RTC = 1
VYPER_MEM_SYSTEM_RAM = 2
VYPER_MEM_VIDEO_RAM = 3
VYPER_BANK_NONE = -2
VYPER_BANK_BOOTROM = -1
VYPER_ANALOG_LEFT = 0
VYPER_ANALOG_RIGHT = 1
VYPER_ANALOG_BUTTON = 2
VYPER_AXIS_X = 0
VYPER_AXIS_Y = 1
VYPER_BTN_L2 = 12
VYPER_BTN_R2 = 13


@dataclass
class VyperGameGeometry:
    base_width: int
    base_height: int
    max_width: int
    max_height: int
    aspect_ratio: float


@dataclass
class VyperSystemTiming:
    fps: float
    sample_rate: float


@dataclass
class VyperSystemAVInfo:
    geometry: VyperGameGeometry
    timing: VyperSystemTiming

class VyperSystemInfo(ctypes.Structure):
    _fields_ = [("abi_version", ctypes.c_uint32), ("core_name", ctypes.c_char_p),
                ("core_version", ctypes.c_char_p), ("extensions", ctypes.c_char_p),
                ("supported_gfx_apis", ctypes.c_uint32), ("supports_savestates", ctypes.c_bool),
                ("bottom_left_origin", ctypes.c_bool), ("_pad", ctypes.c_uint8 * 2)]

class VyperAVInfo(ctypes.Structure):
    _fields_ = [("base_width", ctypes.c_uint32), ("base_height", ctypes.c_uint32),
                ("max_width", ctypes.c_uint32), ("max_height", ctypes.c_uint32),
                ("aspect_ratio", ctypes.c_float), ("_pad", ctypes.c_uint32),
                ("fps", ctypes.c_double), ("sample_rate", ctypes.c_double)]

class VyperOptionDesc(ctypes.Structure):
    _fields_ = [("key", ctypes.c_char_p), ("label", ctypes.c_char_p), ("category", ctypes.c_char_p),
                ("default_val", ctypes.c_char_p), ("choices", ctypes.c_char_p),
                ("type", ctypes.c_int32), ("min_val", ctypes.c_int32),
                ("max_val", ctypes.c_int32), ("step", ctypes.c_int32)]

class VyperPadState(ctypes.Structure):
    _fields_ = [("buttons", ctypes.c_uint32), ("lx", ctypes.c_int16), ("ly", ctypes.c_int16),
                ("rx", ctypes.c_int16), ("ry", ctypes.c_int16), ("l2", ctypes.c_uint8),
                ("r2", ctypes.c_uint8), ("_pad", ctypes.c_uint8 * 2)]

CB_VYPER_VIDEO = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_size_t, ctypes.c_uint64, ctypes.c_void_p)
CB_VYPER_AUDIO = ctypes.CFUNCTYPE(None, ctypes.POINTER(ctypes.c_int16), ctypes.c_size_t, ctypes.c_void_p)
CB_VYPER_LOG = ctypes.CFUNCTYPE(None, ctypes.c_int32, ctypes.c_char_p, ctypes.c_void_p)
CB_VYPER_HOOK = ctypes.CFUNCTYPE(None, ctypes.c_uint16, ctypes.c_uint16, ctypes.c_uint16, ctypes.c_uint16, ctypes.c_uint16, ctypes.c_uint16, ctypes.c_void_p)

class VyperHostCallbacks(ctypes.Structure):
    _fields_ = [("on_video_frame", CB_VYPER_VIDEO), ("on_audio_batch", CB_VYPER_AUDIO),
                ("on_log", CB_VYPER_LOG), ("user_data", ctypes.c_void_p)]

class VyperInitConfig(ctypes.Structure):
    _fields_ = [("system_dir", ctypes.c_char_p), ("save_dir", ctypes.c_char_p),
                ("gfx_api", ctypes.c_int32), ("sample_rate", ctypes.c_uint32),
                ("gl_context_handle", ctypes.c_void_p), ("vk_instance", ctypes.c_void_p)]

class _RegisterFileProxy:
    """PyBoyRegisterFile-compatible R/W view backed by vyper_reg_read / vyper_reg_write."""
    _MASKS = {"A": 0xFF, "F": 0xF0, "B": 0xFF, "C": 0xFF, "D": 0xFF, "E": 0xFF, "HL": 0xFFFF, "SP": 0xFFFF, "PC": 0xFFFF}
    def __init__(self, core: VyperNativeCore):
        object.__setattr__(self, "_core", core)
    def _get(self, name: str) -> int:
        v = self._core.reg_read(name)
        return 0 if v is None else (int(v) & self._MASKS[name])
    def _set(self, name: str, val: int) -> None:
        self._core.reg_write(name, int(val) & self._MASKS[name])
    A = property(lambda s: s._get("A"), lambda s, v: s._set("A", v))
    F = property(lambda s: s._get("F"), lambda s, v: s._set("F", v))
    B = property(lambda s: s._get("B"), lambda s, v: s._set("B", v))
    C = property(lambda s: s._get("C"), lambda s, v: s._set("C", v))
    D = property(lambda s: s._get("D"), lambda s, v: s._set("D", v))
    E = property(lambda s: s._get("E"), lambda s, v: s._set("E", v))
    HL = property(lambda s: s._get("HL"), lambda s, v: s._set("HL", v))
    SP = property(lambda s: s._get("SP"), lambda s, v: s._set("SP", v))
    PC = property(lambda s: s._get("PC"), lambda s, v: s._set("PC", v))
    def __repr__(self) -> str:
        return (f"RegisterFile(A={self.A:02X} F={self.F:02X} B={self.B:02X} C={self.C:02X} "
                f"D={self.D:02X} E={self.E:02X} HL={self.HL:04X} SP={self.SP:04X} PC={self.PC:04X})")


class VyperNativeCore:
    is_native_vyper = True

    def __init__(self, core_path: str, system_dir: str | Path | None = None, save_dir: str | Path | None = None):
        base = _vd_data_dir()
        self.core_path = str(Path(core_path).resolve())
        self.system_dir = str((Path(system_dir) if system_dir else base / "system").expanduser().resolve())
        self.save_dir = str((Path(save_dir) if save_dir else base / "saves").expanduser().resolve())
        os.makedirs(self.system_dir, exist_ok=True)
        os.makedirs(self.save_dir, exist_ok=True)

        self.pixel_format = VYPER_PIXEL_FORMAT_XRGB8888
        self.frame_width, self.frame_height, self.frame_pitch = 640, 480, 2560
        self.aspect_ratio = 4.0 / 3.0
        self.frame_buffer: bytes | None = None
        self._staged_frame: tuple[int, int, int, int, bytes | None] | None = None
        self.audio_buffer = bytearray()
        self._audio_queue: deque[bytes] = deque(maxlen=32)
        self._state_lock = threading.Lock()
        self._pads = [VyperPadState() for _ in range(4)]
        self._hook_refs: dict[tuple[int, int], object] = {}

        self.game_loaded = False
        self.shutdown_requested = False
        self.hw_render_enabled = False
        self.hw_context_type = VYPER_GFX_CONTEXT_OPENGL_CORE
        self.hw_depth, self.hw_stencil, self.hw_bottom_left_origin = True, False, True
        self.hw_fbo_id = 0
        self.hw_frame_rendered = False
        self.hw_proc_resolver = None
        self.vk_context = None
        self.input_descriptors: dict[tuple[int, int], str] = {}
        self.mouse_buttons: set[int] = set()
        self.pointer_pressed: set[int] = set()
        self.need_fullpath = True
        self.core_options: dict[str, str] = {}
        self.option_choices: dict[str, list[str]] = {}
        self.option_labels: dict[str, str] = {}
        self.option_visible: dict[str, bool] = {}
        self.option_descriptions: dict[str, str] = {}
        self.option_categories: dict[str, str] = {}
        self.osd_messages: list[dict] = []

        self.lib = ctypes.CDLL(self.core_path, winmode=0) if sys.platform == "win32" else ctypes.CDLL(self.core_path)
        self._bind_sigs()
        info = VyperSystemInfo()
        self.lib.vyper_get_system_info(ctypes.byref(info))
        self.core_name = info.core_name.decode("utf-8", "replace") if info.core_name else Path(core_path).stem
        self.core_version = info.core_version.decode("utf-8", "replace") if info.core_version else "0.1"
        self.valid_extensions = info.extensions.decode("utf-8").split("|") if info.extensions else []
        self.hw_bottom_left_origin = bool(info.bottom_left_origin)
        self._parse_options()

        self._cb_v = CB_VYPER_VIDEO(self._on_video)
        self._cb_a = CB_VYPER_AUDIO(self._on_audio)
        self._cb_l = CB_VYPER_LOG(self._on_log)
        cbs = VyperHostCallbacks(self._cb_v, self._cb_a, self._cb_l, None)
        self._sys_dir_bytes = self.system_dir.encode()
        self._save_dir_bytes = self.save_dir.encode()
        self._init_cfg = VyperInitConfig(self._sys_dir_bytes, self._save_dir_bytes, 1, 48000, None, None)
        if not self.lib.vyper_init(ctypes.byref(cbs), ctypes.byref(self._init_cfg)):
            raise RuntimeError(f"{self.core_name}: vyper_init failed")
        self._initialized = True

    def _bind_sigs(self) -> None:
        self.lib.vyper_get_system_info.argtypes = [ctypes.POINTER(VyperSystemInfo)]
        self.lib.vyper_get_options.argtypes = [ctypes.POINTER(ctypes.c_size_t)]
        self.lib.vyper_get_options.restype = ctypes.POINTER(VyperOptionDesc)
        if hasattr(self.lib, "vyper_get_option_description"):
            self.lib.vyper_get_option_description.argtypes = [ctypes.c_char_p]
            self.lib.vyper_get_option_description.restype = ctypes.c_char_p
        self.lib.vyper_init.argtypes = [ctypes.POINTER(VyperHostCallbacks), ctypes.POINTER(VyperInitConfig)]
        self.lib.vyper_init.restype = ctypes.c_bool
        self.lib.vyper_load_game.argtypes = [ctypes.c_char_p, ctypes.POINTER(VyperAVInfo)]
        self.lib.vyper_load_game.restype = ctypes.c_bool
        self.lib.vyper_set_paused.argtypes = [ctypes.c_bool]
        self.lib.vyper_set_pad.argtypes = [ctypes.c_int32, ctypes.POINTER(VyperPadState)]
        self.lib.vyper_set_option.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        self.lib.vyper_set_option.restype = ctypes.c_bool
        if hasattr(self.lib, "vyper_get_display_aspect"):
            self.lib.vyper_get_display_aspect.restype = ctypes.c_float
        self.lib.vyper_serialize_size.restype = ctypes.c_size_t
        self.lib.vyper_serialize.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        self.lib.vyper_serialize.restype = ctypes.c_bool
        self.lib.vyper_unserialize.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        self.lib.vyper_unserialize.restype = ctypes.c_bool
        self.lib.vyper_get_memory.argtypes = [ctypes.c_int32, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_size_t)]
        self.lib.vyper_get_memory.restype = ctypes.c_bool
        if hasattr(self.lib, "vyper_mem_read"):
            self.lib.vyper_mem_read.argtypes = [ctypes.c_int32, ctypes.c_uint16, ctypes.POINTER(ctypes.c_uint8)]
            self.lib.vyper_mem_read.restype = ctypes.c_bool
        if hasattr(self.lib, "vyper_mem_write"):
            self.lib.vyper_mem_write.argtypes = [ctypes.c_int32, ctypes.c_uint16, ctypes.c_uint8]
            self.lib.vyper_mem_write.restype = ctypes.c_bool
        if hasattr(self.lib, "vyper_mem_read_slice"):
            self.lib.vyper_mem_read_slice.argtypes = [ctypes.c_int32, ctypes.c_uint16, ctypes.c_uint16, ctypes.c_void_p]
            self.lib.vyper_mem_read_slice.restype = ctypes.c_bool
        if hasattr(self.lib, "vyper_hook_register"):
            self.lib.vyper_hook_register.argtypes = [ctypes.c_int32, ctypes.c_uint16, CB_VYPER_HOOK, ctypes.c_void_p]
            self.lib.vyper_hook_register.restype = ctypes.c_bool
        if hasattr(self.lib, "vyper_hook_deregister"):
            self.lib.vyper_hook_deregister.argtypes = [ctypes.c_int32, ctypes.c_uint16]
            self.lib.vyper_hook_deregister.restype = ctypes.c_bool
        if hasattr(self.lib, "vyper_get_cartridge_title"):
            self.lib.vyper_get_cartridge_title.argtypes = []
            self.lib.vyper_get_cartridge_title.restype = ctypes.c_char_p
        if hasattr(self.lib, "vyper_reg_read"):
            self.lib.vyper_reg_read.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_uint64)]
            self.lib.vyper_reg_read.restype = ctypes.c_bool
        if hasattr(self.lib, "vyper_reg_write"):
            self.lib.vyper_reg_write.argtypes = [ctypes.c_char_p, ctypes.c_uint64]
            self.lib.vyper_reg_write.restype = ctypes.c_bool
        if hasattr(self.lib, "vyper_step_instruction"):
            self.lib.vyper_step_instruction.argtypes = [ctypes.c_int32]
            self.lib.vyper_step_instruction.restype = ctypes.c_bool
        if hasattr(self.lib, "vyper_watchpoint_set"):
            self.lib.vyper_watchpoint_set.argtypes = [ctypes.c_uint16, ctypes.c_uint8]
            self.lib.vyper_watchpoint_set.restype = ctypes.c_bool
        if hasattr(self.lib, "vyper_watchpoint_clear"):
            self.lib.vyper_watchpoint_clear.argtypes = []
        if hasattr(self.lib, "vyper_watchpoint_poll"):
            self.lib.vyper_watchpoint_poll.argtypes = [ctypes.POINTER(ctypes.c_uint16), ctypes.POINTER(ctypes.c_uint8), ctypes.POINTER(ctypes.c_uint8), ctypes.POINTER(ctypes.c_uint16)]
            self.lib.vyper_watchpoint_poll.restype = ctypes.c_bool

    def _parse_options(self) -> None:
        cnt = ctypes.c_size_t(0)
        opts = self.lib.vyper_get_options(ctypes.byref(cnt))
        for i in range(cnt.value):
            o = opts[i]
            k = o.key.decode("utf-8")
            dv = o.default_val.decode("utf-8") if o.default_val else ""
            ch = o.choices.decode("utf-8").split("|") if o.choices else ([dv] if dv else ["false", "true"])
            self.core_options[k] = dv or ch[0]
            self.option_choices[k] = ch
            self.option_labels[k] = o.label.decode("utf-8", "replace") if o.label else k
            self.option_visible[k] = True
            if o.category:
                cat = o.category.decode("utf-8", "replace").strip()
                if cat:
                    self.option_categories[k] = cat
            if hasattr(self.lib, "vyper_get_option_description"):
                desc_b = self.lib.vyper_get_option_description(o.key)
                if desc_b:
                    self.option_descriptions[k] = desc_b.decode("utf-8", "replace")

    def _on_video(self, data, w: int, h: int, pitch: int, hw_handle: int, _user) -> None:
        raw = None
        if not hw_handle and data:
            raw = ctypes.string_at(data, pitch * h)
            if self.hw_bottom_left_origin and h > 1:
                raw = b"".join(raw[row * pitch : (row + 1) * pitch] for row in range(h - 1, -1, -1))
        self.video_frame_count = getattr(self, "video_frame_count", 0) + 1
        with self._state_lock:
            self._staged_frame = (int(w), int(h), int(pitch), int(hw_handle or 0), raw)

    def _on_audio(self, frames, count: int, _user) -> None:
        if frames and count > 0:
            self._audio_queue.append(ctypes.string_at(frames, count * 4))

    def _on_log(self, level: int, msg: bytes | None, _user) -> None:
        if not msg:
            return
        text = msg.decode("utf-8", "replace").rstrip()
        if level == 10:
            now = time.monotonic()
            with self._state_lock:
                self.osd_messages = [m for m in self.osd_messages if m["expires"] > now]
                if text == "CLEAR||":
                    self.osd_messages.clear()
                    return
                parts = text.split("|", 2)
                if len(parts) == 3:
                    try:
                        dur = float(parts[0])
                    except ValueError:
                        dur = 2.0
                    key = parts[1]
                    body = "".join(ch for ch in parts[2] if not (0xE000 <= ord(ch) <= 0xF8FF or ord(ch) >= 0xF0000)).strip()
                    if key:
                        self.osd_messages = [m for m in self.osd_messages if m["key"] != key]
                    if dur > 0.0 and body:
                        self.osd_messages.append({"key": key, "text": body, "expires": now + dur})
                        if len(self.osd_messages) > 8:
                            self.osd_messages = self.osd_messages[-8:]
            return
        print(f"[{self.core_name}] {text}", flush=True)

    def get_active_osd(self) -> list[tuple[str, float]]:
        now = time.monotonic()
        with self._state_lock:
            self.osd_messages = [m for m in self.osd_messages if m["expires"] > now]
            return [(m["text"], min(1.0, max(0.0, (m["expires"] - now) / 0.35))) for m in self.osd_messages]

    def set_core_option(self, key: str, value: str) -> None:
        self.core_options[key] = value
        self.lib.vyper_set_option(key.encode("utf-8"), value.encode("utf-8"))
        if hasattr(self.lib, "vyper_get_display_aspect"):
            self.aspect_ratio = float(self.lib.vyper_get_display_aspect())

    def load_rom(self, rom_path: str | os.PathLike[str] | None = None) -> VyperSystemAVInfo:
        if self.game_loaded:
            self.unload_rom()
        vav = VyperAVInfo()
        c_path = str(Path(rom_path).resolve()).encode("utf-8") if rom_path else None
        if not self.lib.vyper_load_game(c_path, ctypes.byref(vav)):
            raise RuntimeError(f"{self.core_name} failed to load {rom_path or 'BIOS'}")
        self.game_loaded = True
        self.frame_width, self.frame_height = vav.base_width or 640, vav.base_height or 480
        if hasattr(self.lib, "vyper_get_display_aspect"):
            self.aspect_ratio = float(self.lib.vyper_get_display_aspect())
        else:
            self.aspect_ratio = float(vav.aspect_ratio) if vav.aspect_ratio > 0 else (4.0 / 3.0)
        return VyperSystemAVInfo(
            geometry=VyperGameGeometry(self.frame_width, self.frame_height, vav.max_width or 1920, vav.max_height or 1440, self.aspect_ratio),
            timing=VyperSystemTiming(vav.fps or 59.94, vav.sample_rate or 48000.0),
        )

    def step_frame(self) -> None:
        if not self.game_loaded:
            return
        for port in range(2):
            self.lib.vyper_set_pad(port, ctypes.byref(self._pads[port]))
        self.lib.vyper_step_frame()
        with self._state_lock:
            staged = self._staged_frame
            self._staged_frame = None
        if staged is not None:
            w, h, pitch, hw_handle, raw = staged
            self.frame_width, self.frame_height, self.frame_pitch = w, h, pitch
            if hw_handle:
                self.hw_fbo_id = hw_handle
                self.hw_frame_rendered = True
                self.frame_buffer = None
            elif raw is not None:
                self.hw_frame_rendered = False
                self.frame_buffer = raw
        self.audio_buffer.clear()
        while self._audio_queue:
            self.audio_buffer.extend(self._audio_queue.popleft())

    def set_button(self, port: int, button_id: int, pressed: bool) -> None:
        if 0 <= port < 4:
            if pressed: self._pads[port].buttons |= (1 << button_id)
            else: self._pads[port].buttons &= ~(1 << button_id)

    def set_analog(self, port: int, index: int, axis_id: int, value: int) -> None:
        if not (0 <= port < 4): return
        v = max(-32767, min(32767, int(value)))
        if index == VYPER_ANALOG_LEFT:
            if axis_id == VYPER_AXIS_X: self._pads[port].lx = v
            elif axis_id == VYPER_AXIS_Y: self._pads[port].ly = v
        elif index == VYPER_ANALOG_RIGHT:
            if axis_id == VYPER_AXIS_X: self._pads[port].rx = v
            elif axis_id == VYPER_AXIS_Y: self._pads[port].ry = v
        elif index == VYPER_ANALOG_BUTTON:
            u8 = max(0, min(255, v >> 7))
            if axis_id == VYPER_BTN_L2: self._pads[port].l2 = u8
            elif axis_id == VYPER_BTN_R2: self._pads[port].r2 = u8

    def add_mouse_motion(self, *_a) -> None: pass
    def set_mouse_button(self, *_a) -> None: pass
    def set_pointer(self, *_a) -> None: pass
    def trigger_hw_context_reset(self) -> None: pass
    def trigger_hw_context_destroy(self) -> None: pass
    def report_audio_buffer_status(self, *_a) -> None: pass
    def set_paused(self, paused: bool) -> None:
        self.lib.vyper_set_paused(bool(paused))

    def get_cartridge_title(self) -> str:
        if not self.game_loaded or not hasattr(self.lib, "vyper_get_cartridge_title"):
            return ""
        raw = self.lib.vyper_get_cartridge_title()
        return raw.decode("utf-8", "replace") if raw else ""

    def hook_register(self, bank: int, addr: int, callback) -> bool:
        if not self.game_loaded or not hasattr(self.lib, "vyper_hook_register"):
            return False
        def _wrap(pc, sp, af, bc, de, hl, _user):
            callback(pc, sp, af, bc, de, hl)
        c_cb = CB_VYPER_HOOK(_wrap)
        key = (int(bank), int(addr) & 0xFFFF)
        if not self.lib.vyper_hook_register(key[0], key[1], c_cb, None):
            return False
        self._hook_refs[key] = c_cb
        return True

    def hook_deregister(self, bank: int, addr: int) -> bool:
        key = (int(bank), int(addr) & 0xFFFF)
        self._hook_refs.pop(key, None)
        if not self.game_loaded or not hasattr(self.lib, "vyper_hook_deregister"):
            return False
        return bool(self.lib.vyper_hook_deregister(key[0], key[1]))

    def reset(self) -> None:
        if self.game_loaded: self.lib.vyper_reset()
    def unload_rom(self) -> None:
        with self._state_lock:
            self.osd_messages.clear()
        self._hook_refs.clear()
        if self.game_loaded:
            self.lib.vyper_unload_game()
            self.game_loaded = False

    def serialize_state(self, compress_level: int = 1) -> bytes | None:
        sz = self.lib.vyper_serialize_size()
        if not self.game_loaded or sz == 0: return None
        buf = ctypes.create_string_buffer(sz)
        return zlib.compress(buf.raw, level=compress_level) if self.lib.vyper_serialize(buf, sz) else None

    def deserialize_state(self, blob: bytes) -> bool:
        if not self.game_loaded or not blob: return False
        raw = zlib.decompress(blob)
        return bool(self.lib.vyper_unserialize(ctypes.create_string_buffer(raw, len(raw)), len(raw)))

    def mem_read(self, addr: int, bank: int | None = None) -> int | None:
        if not self.game_loaded or not hasattr(self.lib, "vyper_mem_read"):
            return None
        b = VYPER_BANK_NONE if bank is None else int(bank)
        out = ctypes.c_uint8(0)
        if not self.lib.vyper_mem_read(b, int(addr) & 0xFFFF, ctypes.byref(out)):
            return None
        return int(out.value)

    def mem_write(self, addr: int, val: int, bank: int | None = None) -> bool:
        if not self.game_loaded or not hasattr(self.lib, "vyper_mem_write"):
            return False
        b = VYPER_BANK_NONE if bank is None else int(bank)
        return bool(self.lib.vyper_mem_write(b, int(addr) & 0xFFFF, int(val) & 0xFF))

    def mem_read_slice(self, start_addr: int, length: int, bank: int | None = None) -> bytes | None:
        if not self.game_loaded or length <= 0 or not hasattr(self.lib, "vyper_mem_read_slice"):
            return None
        b = VYPER_BANK_NONE if bank is None else int(bank)
        n = min(int(length), 0x10000 - (int(start_addr) & 0xFFFF))
        if n <= 0:
            return None
        buf = ctypes.create_string_buffer(n)
        if not self.lib.vyper_mem_read_slice(b, int(start_addr) & 0xFFFF, n, buf):
            return None
        return buf.raw

    def reg_read(self, name: str) -> int | None:
        if not self.game_loaded or not hasattr(self.lib, "vyper_reg_read"):
            return None
        out = ctypes.c_uint64(0)
        if not self.lib.vyper_reg_read(str(name).encode("ascii"), ctypes.byref(out)):
            return None
        return int(out.value)

    def reg_write(self, name: str, val: int) -> bool:
        if not self.game_loaded or not hasattr(self.lib, "vyper_reg_write"):
            return False
        return bool(self.lib.vyper_reg_write(str(name).encode("ascii"), int(val) & 0xFFFFFFFFFFFFFFFF))

    def step_instruction(self, mode: int = 0) -> bool:
        if not self.game_loaded or not hasattr(self.lib, "vyper_step_instruction"):
            return False
        return bool(self.lib.vyper_step_instruction(int(mode)))

    def watchpoint_set(self, addr: int, mode: int = 2) -> bool:
        if not self.game_loaded or not hasattr(self.lib, "vyper_watchpoint_set"):
            return False
        return bool(self.lib.vyper_watchpoint_set(int(addr) & 0xFFFF, int(mode) & 3))

    def watchpoint_clear(self) -> None:
        if self.game_loaded and hasattr(self.lib, "vyper_watchpoint_clear"):
            self.lib.vyper_watchpoint_clear()

    def watchpoint_poll(self) -> tuple[int, int, int, int, int, int, int, int, int] | None:
        if not self.game_loaded or not hasattr(self.lib, "vyper_watchpoint_poll"):
            return None
        oa = ctypes.c_uint16(0); ov = ctypes.c_uint8(0); ot = ctypes.c_uint8(0); regs = (ctypes.c_uint16 * 6)()
        if not self.lib.vyper_watchpoint_poll(ctypes.byref(oa), ctypes.byref(ov), ctypes.byref(ot), regs):
            return None
        return (int(oa.value), int(ov.value), int(ot.value), *(int(r) for r in regs))

    @property
    def register_file(self) -> _RegisterFileProxy | None:
        if not hasattr(self.lib, "vyper_reg_read") or not hasattr(self.lib, "vyper_reg_write"):
            return None
        if not hasattr(self, "_reg_file_proxy"):
            self._reg_file_proxy = _RegisterFileProxy(self)
        return self._reg_file_proxy

    def get_memory_view(self, region: int) -> memoryview | None:
        ptr, sz = ctypes.c_void_p(), ctypes.c_size_t(0)
        if not self.game_loaded or not self.lib.vyper_get_memory(region, ctypes.byref(ptr), ctypes.byref(sz)) or not ptr.value or sz.value == 0:
            return None
        return memoryview((ctypes.c_uint8 * sz.value).from_address(ptr.value))

    def load_sram(self, p: Path) -> None:
        v = self.get_memory_view(VYPER_MEM_SAVE_RAM)
        if v is not None and p.exists():
            d = p.read_bytes(); n = min(len(v), len(d)); v.cast("B")[:n] = d[:n]

    def save_sram(self, p: Path) -> None:
        v = self.get_memory_view(VYPER_MEM_SAVE_RAM)
        if v is not None: p.write_bytes(bytes(v))

    def close(self) -> None:
        self.unload_rom()
        if getattr(self, "_initialized", False):
            self.lib.vyper_shutdown()
            self._initialized = False


# =============================================================================
# Direct SDL2 -> VyperPadState Native Controller Mapping (No Libretro RetroPad)
# =============================================================================
import json
import sdl2

NATIVE_PAD_ACTIONS: list[tuple[int, str, str]] = [
    (0,  "Cross (South)",     "Face"),
    (8,  "Circle (East)",     "Face"),
    (1,  "Square (West)",     "Face"),
    (9,  "Triangle (North)",  "Face"),
    (4,  "D-Pad Up",          "D-Pad"),
    (5,  "D-Pad Down",        "D-Pad"),
    (6,  "D-Pad Left",        "D-Pad"),
    (7,  "D-Pad Right",       "D-Pad"),
    (10, "L1 (LB)",           "Shoulder"),
    (11, "R1 (RB)",           "Shoulder"),
    (12, "L2 Digital",        "Shoulder"),
    (13, "R2 Digital",        "Shoulder"),
    (14, "L3 (Left Stick)",   "Stick"),
    (15, "R3 (Right Stick)",  "Stick"),
    (2,  "Select / Share",    "System"),
    (3,  "Start / Options",   "System"),
    (16, "PS / Guide",        "System"),
]

NATIVE_AXIS_SLOTS: list[tuple[str, str]] = [
    ("lx", "Left Stick X"),
    ("ly", "Left Stick Y"),
    ("rx", "Right Stick X"),
    ("ry", "Right Stick Y"),
    ("l2", "L2 Analog Trigger"),
    ("r2", "R2 Analog Trigger"),
]

def _sdl_axis_name(axis_id: int | None) -> str:
    if axis_id is None:
        return "Unbound"
    names = {
        sdl2.SDL_CONTROLLER_AXIS_LEFTX: "Left Stick X",
        sdl2.SDL_CONTROLLER_AXIS_LEFTY: "Left Stick Y",
        sdl2.SDL_CONTROLLER_AXIS_RIGHTX: "Right Stick X",
        sdl2.SDL_CONTROLLER_AXIS_RIGHTY: "Right Stick Y",
        sdl2.SDL_CONTROLLER_AXIS_TRIGGERLEFT: "L2 Trigger Axis",
        sdl2.SDL_CONTROLLER_AXIS_TRIGGERRIGHT: "R2 Trigger Axis",
    }
    return names.get(axis_id, f"Axis {axis_id}")

def _sdl_btn_name(btn_id: int | None) -> str:
    if btn_id is None:
        return "Unbound"
    if btn_id == -100:
        return "L2 Trigger (>25%)"
    if btn_id == -101:
        return "R2 Trigger (>25%)"
    names = {
        sdl2.SDL_CONTROLLER_BUTTON_A: "Cross / A",
        sdl2.SDL_CONTROLLER_BUTTON_B: "Circle / B",
        sdl2.SDL_CONTROLLER_BUTTON_X: "Square / X",
        sdl2.SDL_CONTROLLER_BUTTON_Y: "Triangle / Y",
        sdl2.SDL_CONTROLLER_BUTTON_BACK: "Share / Back",
        sdl2.SDL_CONTROLLER_BUTTON_GUIDE: "PS / Guide",
        sdl2.SDL_CONTROLLER_BUTTON_START: "Options / Start",
        sdl2.SDL_CONTROLLER_BUTTON_LEFTSTICK: "L3",
        sdl2.SDL_CONTROLLER_BUTTON_RIGHTSTICK: "R3",
        sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER: "L1 / LB",
        sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER: "R1 / RB",
        sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP: "D-Pad Up",
        sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN: "D-Pad Down",
        sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT: "D-Pad Left",
        sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT: "D-Pad Right",
    }
    return names.get(btn_id, f"Pad Btn {btn_id}")

def _sdl_key_name(sym: int | None) -> str:
    if sym is None:
        return "Unbound"
    raw = sdl2.SDL_GetKeyName(sym)
    return raw.decode("utf-8", errors="replace") if raw else f"Key {sym}"


class NativeControlProfile:
    def __init__(self) -> None:
        self.pad_btn_for_bit: dict[int, int] = {}
        self.key_for_bit: dict[int, int] = {}
        self.axis_map: dict[str, int] = {}
        self.left_deadzone: int = 4500
        self.right_deadzone: int = 4500
        self.trigger_threshold: int = 8000
        self.invert_lx: bool = False
        self.invert_ly: bool = False
        self.invert_rx: bool = False
        self.invert_ry: bool = False
        self.reset_defaults()

    def reset_defaults(self) -> None:
        self.pad_btn_for_bit = {
            0:  sdl2.SDL_CONTROLLER_BUTTON_A,
            8:  sdl2.SDL_CONTROLLER_BUTTON_B,
            1:  sdl2.SDL_CONTROLLER_BUTTON_X,
            9:  sdl2.SDL_CONTROLLER_BUTTON_Y,
            4:  sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP,
            5:  sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN,
            6:  sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT,
            7:  sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT,
            10: sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER,
            11: sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER,
            12: -100,
            13: -101,
            14: sdl2.SDL_CONTROLLER_BUTTON_LEFTSTICK,
            15: sdl2.SDL_CONTROLLER_BUTTON_RIGHTSTICK,
            2:  sdl2.SDL_CONTROLLER_BUTTON_BACK,
            3:  sdl2.SDL_CONTROLLER_BUTTON_START,
            16: sdl2.SDL_CONTROLLER_BUTTON_GUIDE,
        }
        self.key_for_bit = {
            0:  sdl2.SDLK_x,
            8:  sdl2.SDLK_c,
            1:  sdl2.SDLK_z,
            9:  sdl2.SDLK_s,
            4:  sdl2.SDLK_UP,
            5:  sdl2.SDLK_DOWN,
            6:  sdl2.SDLK_LEFT,
            7:  sdl2.SDLK_RIGHT,
            10: sdl2.SDLK_a,
            11: sdl2.SDLK_d,
            12: sdl2.SDLK_q,
            13: sdl2.SDLK_e,
            14: sdl2.SDLK_1,
            15: sdl2.SDLK_2,
            2:  sdl2.SDLK_RSHIFT,
            3:  sdl2.SDLK_RETURN,
            16: sdl2.SDLK_HOME,
        }
        self.axis_map = {
            "lx": sdl2.SDL_CONTROLLER_AXIS_LEFTX,
            "ly": sdl2.SDL_CONTROLLER_AXIS_LEFTY,
            "rx": sdl2.SDL_CONTROLLER_AXIS_RIGHTX,
            "ry": sdl2.SDL_CONTROLLER_AXIS_RIGHTY,
            "l2": sdl2.SDL_CONTROLLER_AXIS_TRIGGERLEFT,
            "r2": sdl2.SDL_CONTROLLER_AXIS_TRIGGERRIGHT,
        }
        self.left_deadzone = 4500
        self.right_deadzone = 4500
        self.trigger_threshold = 8000
        self.invert_lx = False
        self.invert_ly = False
        self.invert_rx = False
        self.invert_ry = False

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "pad_btn_for_bit": {str(k): int(v) for k, v in self.pad_btn_for_bit.items()},
            "key_for_bit": {str(k): int(v) for k, v in self.key_for_bit.items()},
            "axis_map": {k: int(v) for k, v in self.axis_map.items()},
            "left_deadzone": int(self.left_deadzone),
            "right_deadzone": int(self.right_deadzone),
            "trigger_threshold": int(self.trigger_threshold),
            "invert_lx": bool(self.invert_lx),
            "invert_ly": bool(self.invert_ly),
            "invert_rx": bool(self.invert_rx),
            "invert_ry": bool(self.invert_ry),
        }
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> NativeControlProfile:
        prof = cls()
        if not path.exists():
            return prof
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            if "pad_btn_for_bit" in d:
                prof.pad_btn_for_bit = {int(k): int(v) for k, v in d["pad_btn_for_bit"].items()}
            if "key_for_bit" in d:
                prof.key_for_bit = {int(k): int(v) for k, v in d["key_for_bit"].items()}
            if "axis_map" in d:
                prof.axis_map.update({str(k): int(v) for k, v in d["axis_map"].items()})
            prof.left_deadzone = int(d.get("left_deadzone", prof.left_deadzone))
            prof.right_deadzone = int(d.get("right_deadzone", prof.right_deadzone))
            prof.trigger_threshold = int(d.get("trigger_threshold", prof.trigger_threshold))
            prof.invert_lx = bool(d.get("invert_lx", False))
            prof.invert_ly = bool(d.get("invert_ly", False))
            prof.invert_rx = bool(d.get("invert_rx", False))
            prof.invert_ry = bool(d.get("invert_ry", False))
        except Exception:
            pass
        return prof


def _attach_native_input_methods() -> None:
    def _native_profile_path(self, port: int = 0) -> Path:
        slug = "".join(c.lower() if c.isalnum() else "_" for c in self.core_name).strip("_") or "native"
        suffix = "" if port == 0 else f"_p{port + 1}"
        return _vd_cfg_dir() / f"native_controls_{slug}{suffix}.json"

    def get_native_profile(self, port: int = 0) -> NativeControlProfile:
        if not hasattr(self, "_native_profiles"):
            self._native_profiles = {}
        if port not in self._native_profiles:
            self._native_profiles[port] = NativeControlProfile.load(self._native_profile_path(port))
        return self._native_profiles[port]

    def save_native_profile(self, port: int = 0) -> None:
        self.get_native_profile(port).save(self._native_profile_path(port))

    def set_native_button_bit(self, port: int, bit_idx: int, pressed: bool) -> None:
        if 0 <= port < 4 and 0 <= bit_idx < 32:
            if pressed:
                self._pads[port].buttons |= (1 << bit_idx)
            else:
                self._pads[port].buttons &= ~(1 << bit_idx)

    def set_native_axis_raw(self, port: int, sdl_axis: int, raw_val: int) -> None:
        if not (0 <= port < 4):
            return
        prof = self.get_native_profile(port)
        val = max(-32767, min(32767, int(raw_val)))
        for slot, mapped_axis in prof.axis_map.items():
            if mapped_axis != sdl_axis:
                continue
            if slot in ("lx", "ly"):
                dz = prof.left_deadzone
                inv = prof.invert_lx if slot == "lx" else prof.invert_ly
                v = 0 if abs(val) < dz else (-val if inv else val)
                setattr(self._pads[port], slot, max(-32767, min(32767, v)))
            elif slot in ("rx", "ry"):
                dz = prof.right_deadzone
                inv = prof.invert_rx if slot == "rx" else prof.invert_ry
                v = 0 if abs(val) < dz else (-val if inv else val)
                setattr(self._pads[port], slot, max(-32767, min(32767, v)))
            elif slot in ("l2", "r2"):
                trig = max(0, val)
                u8 = max(0, min(255, trig >> 7))
                setattr(self._pads[port], slot, u8)
                virt_btn = -100 if slot == "l2" else -101
                pressed = trig > prof.trigger_threshold
                for bit_idx, bound_btn in prof.pad_btn_for_bit.items():
                    if bound_btn == virt_btn:
                        self.set_native_button_bit(port, bit_idx, pressed)

    def clear_native_port(self, port: int) -> None:
        if 0 <= port < 4:
            self._pads[port] = VyperPadState()

    def get_pad_snapshot(self, port: int = 0) -> dict[str, int]:
        p = self._pads[port if 0 <= port < 4 else 0]
        return {
            "buttons": int(p.buttons),
            "lx": int(p.lx),
            "ly": int(p.ly),
            "rx": int(p.rx),
            "ry": int(p.ry),
            "l2": int(p.l2),
            "r2": int(p.r2),
        }

    VyperNativeCore._native_profile_path = _native_profile_path
    VyperNativeCore.get_native_profile = get_native_profile
    VyperNativeCore.save_native_profile = save_native_profile
    VyperNativeCore.set_native_button_bit = set_native_button_bit
    VyperNativeCore.set_native_axis_raw = set_native_axis_raw
    VyperNativeCore.clear_native_port = clear_native_port
    VyperNativeCore.get_pad_snapshot = get_pad_snapshot

_attach_native_input_methods()
