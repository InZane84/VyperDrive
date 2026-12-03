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

import ctypes
import os
import zlib
from pathlib import Path

RETRO_ENVIRONMENT_SET_ROTATION = 1
RETRO_ENVIRONMENT_GET_OVERSCAN = 2
RETRO_ENVIRONMENT_GET_CAN_DUPE = 3
RETRO_ENVIRONMENT_SET_MESSAGE = 6
RETRO_ENVIRONMENT_SHUTDOWN = 7
RETRO_ENVIRONMENT_SET_PERFORMANCE_LEVEL = 8
RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY = 9
RETRO_ENVIRONMENT_SET_PIXEL_FORMAT = 10
RETRO_ENVIRONMENT_SET_INPUT_DESCRIPTORS = 11
RETRO_ENVIRONMENT_SET_KEYBOARD_CALLBACK = 12
RETRO_ENVIRONMENT_GET_VARIABLE = 15
RETRO_ENVIRONMENT_SET_VARIABLES = 16
RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE = 17
RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY = 31
RETRO_ENVIRONMENT_SET_CONTROLLER_INFO = 35
RETRO_ENVIRONMENT_SET_GEOMETRY = 37
RETRO_ENVIRONMENT_GET_LOG_INTERFACE = 27
RETRO_ENVIRONMENT_GET_CORE_OPTIONS_VERSION = 52
RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2 = 67

RETRO_PIXEL_FORMAT_0RGB1555 = 0
RETRO_PIXEL_FORMAT_XRGB8888 = 1
RETRO_PIXEL_FORMAT_RGB565 = 2

RETRO_DEVICE_JOYPAD = 1

RETRO_DEVICE_ID_JOYPAD_B = 0
RETRO_DEVICE_ID_JOYPAD_Y = 1
RETRO_DEVICE_ID_JOYPAD_SELECT = 2
RETRO_DEVICE_ID_JOYPAD_START = 3
RETRO_DEVICE_ID_JOYPAD_UP = 4
RETRO_DEVICE_ID_JOYPAD_DOWN = 5
RETRO_DEVICE_ID_JOYPAD_LEFT = 6
RETRO_DEVICE_ID_JOYPAD_RIGHT = 7
RETRO_DEVICE_ID_JOYPAD_A = 8
RETRO_DEVICE_ID_JOYPAD_X = 9
RETRO_DEVICE_ID_JOYPAD_L = 10
RETRO_DEVICE_ID_JOYPAD_R = 11

RETRO_MEMORY_SAVE_RAM = 0
RETRO_MEMORY_RTC = 1
RETRO_MEMORY_SYSTEM_RAM = 2
RETRO_MEMORY_VIDEO_RAM = 3


class RetroGameInfo(ctypes.Structure):
    _fields_ = [
        ("path", ctypes.c_char_p),
        ("data", ctypes.c_void_p),
        ("size", ctypes.c_size_t),
        ("meta", ctypes.c_char_p),
    ]


class RetroGameGeometry(ctypes.Structure):
    _fields_ = [
        ("base_width", ctypes.c_uint),
        ("base_height", ctypes.c_uint),
        ("max_width", ctypes.c_uint),
        ("max_height", ctypes.c_uint),
        ("aspect_ratio", ctypes.c_float),
    ]


class RetroSystemTiming(ctypes.Structure):
    _fields_ = [
        ("fps", ctypes.c_double),
        ("sample_rate", ctypes.c_double),
    ]


class RetroSystemAVInfo(ctypes.Structure):
    _fields_ = [
        ("geometry", RetroGameGeometry),
        ("timing", RetroSystemTiming),
    ]

class RetroVariable(ctypes.Structure):
    _fields_ = [
        ("key", ctypes.c_char_p),
        ("value", ctypes.c_char_p)
    ]


CB_ENVIRONMENT = ctypes.CFUNCTYPE(ctypes.c_bool,
                                  ctypes.c_uint,
                                  ctypes.c_void_p)
CB_VIDEO_REFRESH = ctypes.CFUNCTYPE(None,
                                    ctypes.c_void_p,
                                    ctypes.c_uint,
                                    ctypes.c_uint,
                                    ctypes.c_size_t)
CB_AUDIO_SAMPLE = ctypes.CFUNCTYPE(None,
                                   ctypes.c_int16,
                                   ctypes.c_int16)
CB_AUDIO_SAMPLE_BATCH = ctypes.CFUNCTYPE(ctypes.c_size_t,
                                         ctypes.POINTER(ctypes.c_int16),
                                         ctypes.c_size_t)
CB_INPUT_POLL = ctypes.CFUNCTYPE(None)
CB_INPUT_STATE = ctypes.CFUNCTYPE(ctypes.c_int16,
                                  ctypes.c_uint,
                                  ctypes.c_uint,
                                  ctypes.c_uint,
                                  ctypes.c_uint)


class GenesisPlusGXCore:
    def __init__(self, core_path: str,
                 system_dir: str = "./system",
                 save_dir: str = "./saves"):
        
        self.core_path = str(Path(core_path).resolve())
        self.system_dir = str(Path(system_dir).resolve())
        self.save_dir = str(Path(save_dir).resolve())
        os.makedirs(self.system_dir, exist_ok=True)
        os.makedirs(self.save_dir, exist_ok=True)

        
        self._sys_dir_bytes = self.system_dir.encode("utf-8")
        self._save_dir_bytes = self.save_dir.encode("utf-8")

        
        self.pixel_format = RETRO_PIXEL_FORMAT_RGB565
        self.frame_width = 320
        self.frame_height = 224
        self.frame_pitch = 640
        self.frame_buffer = None  # Raw bytes of current frame
        self.audio_buffer = bytearray()

        # Input state: dict mapping (port, button_id) -> 1 or 0
        self.buttons: dict[tuple[int, int], int] = {}
        self.game_loaded = False

        self.lib = ctypes.CDLL(self.core_path)
        self._setup_signatures()
        self._register_callbacks()
        self.lib.retro_init()

        self.core_options: dict[str, str] = {
            "genesis_plus_gx_no_sprite_limit": "enabled",
            "genesis_plus_gx_overclock": "100%",
            "genesis_plus_gx_audio_filter": "disabled",
            "genesis_plus_gx_ym2612": "mame (ym2612)",
        }
        self._options_dirty = True
        self._var_val_bufs: dict[str, bytes] = {}

    def set_core_option(self, key: str, value: str) -> None:
        if self.core_options.get(key) != value:
            self.core_options[key] = value
            self._options_dirty = True


    def _setup_signatures(self):
        self.lib.retro_init.restype = None
        self.lib.retro_deinit.restype = None
        self.lib.retro_run.restype = None
        self.lib.retro_reset.restype = None
        
        self.lib.retro_load_game.argtypes = [ctypes.POINTER(RetroGameInfo)]
        self.lib.retro_load_game.restype = ctypes.c_bool
        self.lib.retro_unload_game.restype = None

        self.lib.retro_get_system_av_info.argtypes = [ctypes.POINTER(RetroSystemAVInfo)]
        self.lib.retro_get_system_av_info.restype = None

        self.lib.retro_serialize_size.restype = ctypes.c_size_t
        self.lib.retro_serialize.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        self.lib.retro_serialize.restype = ctypes.c_bool
        self.lib.retro_unserialize.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        self.lib.retro_unserialize.restype = ctypes.c_bool

        self.lib.retro_get_memory_data.argtypes = [ctypes.c_uint]
        self.lib.retro_get_memory_data.restype = ctypes.c_void_p
        self.lib.retro_get_memory_size.argtypes = [ctypes.c_uint]
        self.lib.retro_get_memory_size.restype = ctypes.c_size_t

        self.lib.retro_set_environment.argtypes = [CB_ENVIRONMENT]
        self.lib.retro_set_video_refresh.argtypes = [CB_VIDEO_REFRESH]
        self.lib.retro_set_audio_sample.argtypes = [CB_AUDIO_SAMPLE]
        self.lib.retro_set_audio_sample_batch.argtypes = [CB_AUDIO_SAMPLE_BATCH]
        self.lib.retro_set_input_poll.argtypes = [CB_INPUT_POLL]
        self.lib.retro_set_input_state.argtypes = [CB_INPUT_STATE]

    def _register_callbacks(self):
        
        self._cb_env = CB_ENVIRONMENT(self._on_environment)
        self._cb_video = CB_VIDEO_REFRESH(self._on_video_refresh)
        self._cb_audio = CB_AUDIO_SAMPLE(self._on_audio_sample)
        self._cb_audio_batch = CB_AUDIO_SAMPLE_BATCH(self._on_audio_sample_batch)
        self._cb_input_poll = CB_INPUT_POLL(self._on_input_poll)
        self._cb_input_state = CB_INPUT_STATE(self._on_input_state)

        self.lib.retro_set_environment(self._cb_env)
        self.lib.retro_set_video_refresh(self._cb_video)
        self.lib.retro_set_audio_sample(self._cb_audio)
        self.lib.retro_set_audio_sample_batch(self._cb_audio_batch)
        self.lib.retro_set_input_poll(self._cb_input_poll)
        self.lib.retro_set_input_state(self._cb_input_state)

    
    def _on_environment(self, cmd: int, data: int) -> bool:
        if cmd == RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:
            fmt = ctypes.cast(data, ctypes.POINTER(ctypes.c_int)).contents.value
            self.pixel_format = fmt
            return True

        elif cmd == RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
            ptr = ctypes.cast(data, ctypes.POINTER(ctypes.c_char_p))
            ptr.contents.value = self._sys_dir_bytes
            return True

        elif cmd == RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
            ptr = ctypes.cast(data, ctypes.POINTER(ctypes.c_char_p))
            ptr.contents.value = self._save_dir_bytes
            return True

        elif cmd == RETRO_ENVIRONMENT_GET_CAN_DUPE:
            ptr = ctypes.cast(data, ctypes.POINTER(ctypes.c_bool))
            ptr.contents.value = True
            return True

        elif cmd == RETRO_ENVIRONMENT_GET_OVERSCAN:
            ptr = ctypes.cast(data, ctypes.POINTER(ctypes.c_bool))
            ptr.contents.value = False
            return True

        elif cmd == RETRO_ENVIRONMENT_SET_GEOMETRY:
            geom = ctypes.cast(data, ctypes.POINTER(RetroGameGeometry)).contents
            self.frame_width = geom.base_width
            self.frame_height = geom.base_height
            return True

        elif cmd == RETRO_ENVIRONMENT_GET_VARIABLE:
            var = ctypes.cast(data, ctypes.POINTER(RetroVariable)).contents
            if var.key:
                key_str = var.key.decode("utf-8")
                if key_str in self.core_options:
                    encoded = self.core_options[key_str].encode("utf-8")
                    self._var_val_bufs[key_str] = encoded
                    var.value = encoded
                    return True
            return False

        elif cmd == RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
            ptr = ctypes.cast(data, ctypes.POINTER(ctypes.c_bool))
            ptr.contents.value = self._options_dirty
            self._options_dirty = False
            return True

        return False

    def _on_video_refresh(self, data, width: int, height: int, pitch: int):
        
        if not data:
            return  # Duplicate frame (can_dupe)
        
        self.frame_width = width
        self.frame_height = height
        self.frame_pitch = pitch
        self.frame_buffer = ctypes.string_at(data, pitch * height)

    def _on_audio_sample(self, left: int, right: int):
        
        self.audio_buffer.extend(left.to_bytes(2, "little", signed=True))
        self.audio_buffer.extend(right.to_bytes(2, "little", signed=True))

    def _on_audio_sample_batch(self, data, frames: int) -> int:
        
        self.audio_buffer.extend(ctypes.string_at(data, frames * 4))
        
        return frames

    def _on_input_poll(self):
        
        pass  # Frontend updates self.buttons before calling step_frame()

    def _on_input_state(self, port: int, device: int, index: int, button_id: int) -> int:
        
        if device == RETRO_DEVICE_JOYPAD:
            return self.buttons.get((port, button_id), 0)
        return 0

    
    
    
    # api
    def load_rom(self, rom_path: str) -> RetroSystemAVInfo:

        if self.game_loaded:
            self.lib.retro_unload_game()
            self.game_loaded = False

        
        rom_path_abs = str(Path(rom_path).resolve())
        with open(rom_path_abs, "rb") as f:
            self._rom_data = f.read()

        self._rom_path_bytes = rom_path_abs.encode("utf-8")
        self._rom_buf = ctypes.create_string_buffer(self._rom_data)

        game_info = RetroGameInfo(
            path=self._rom_path_bytes,
            data=ctypes.cast(self._rom_buf, ctypes.c_void_p),
            size=len(self._rom_data),
            meta=None,
        )

        if not self.lib.retro_load_game(ctypes.byref(game_info)):
            raise RuntimeError(f"Genesis Plus GX failed to load ROM: {rom_path}")

        self.game_loaded = True
        av_info = RetroSystemAVInfo()
        self.lib.retro_get_system_av_info(ctypes.byref(av_info))
        self.frame_width = av_info.geometry.base_width
        self.frame_height = av_info.geometry.base_height
        
        return av_info

    def unload_rom(self):
        if self.game_loaded:
            self.lib.retro_unload_game()
            self.game_loaded = False
            self.frame_buffer = None
            self.audio_buffer.clear()


    def reset(self):
        if self.game_loaded:
            self.lib.retro_reset()

    def set_button(self, port: int, button_id: int, pressed: bool):
        
        self.buttons[(port, button_id)] = 1 if pressed else 0

    def apply_vyper_pad_mask(self, pad_mask: int, port: int = 0):
        """Translates VyperDrive active-low 8-bit pad_state into Libretro Joypad buttons."""
        self.buttons[(port, RETRO_DEVICE_ID_JOYPAD_UP)] = 0 if (pad_mask & 0x01) else 1
        self.buttons[(port, RETRO_DEVICE_ID_JOYPAD_DOWN)] = 0 if (pad_mask & 0x02) else 1
        self.buttons[(port, RETRO_DEVICE_ID_JOYPAD_LEFT)] = 0 if (pad_mask & 0x04) else 1
        self.buttons[(port, RETRO_DEVICE_ID_JOYPAD_RIGHT)] = 0 if (pad_mask & 0x08) else 1
        self.buttons[(port, RETRO_DEVICE_ID_JOYPAD_B)] = 0 if (pad_mask & 0x10) else 1
        self.buttons[(port, RETRO_DEVICE_ID_JOYPAD_A)] = 0 if (pad_mask & 0x20) else 1
        self.buttons[(port, RETRO_DEVICE_ID_JOYPAD_Y)] = 0 if (pad_mask & 0x40) else 1
        self.buttons[(port, RETRO_DEVICE_ID_JOYPAD_START)] = 0 if (pad_mask & 0x80) else 1

    def step_frame(self):

        if not self.game_loaded:
            return
        
        self.audio_buffer.clear()
        self.lib.retro_run()

    def serialize_state(self, compress_level: int = 1) -> bytes | None:
        if not self.game_loaded:
            return None
        size = self.lib.retro_serialize_size()
        if size == 0:
            return None
        buf = ctypes.create_string_buffer(size)
        if not self.lib.retro_serialize(buf, size):
            return None
        return zlib.compress(buf.raw, level=compress_level)

    def deserialize_state(self, blob: bytes) -> bool:
        if not self.game_loaded or not blob:
            return False
        raw = zlib.decompress(blob)
        buf = ctypes.create_string_buffer(raw, len(raw))
        return bool(self.lib.retro_unserialize(buf, len(raw)))

    def load_sram(self, srm_path: Path) -> None:
        if not self.game_loaded or not srm_path.exists():
            return
        size = self.lib.retro_get_memory_size(RETRO_MEMORY_SAVE_RAM)
        ptr = self.lib.retro_get_memory_data(RETRO_MEMORY_SAVE_RAM)
        if ptr and size > 0:
            data = srm_path.read_bytes()
            copy_len = min(len(data), size)
            ctypes.memmove(ptr, data[:copy_len], copy_len)

    def save_sram(self, srm_path: Path) -> None:
        if not self.game_loaded:
            return
        size = self.lib.retro_get_memory_size(RETRO_MEMORY_SAVE_RAM)
        ptr = self.lib.retro_get_memory_data(RETRO_MEMORY_SAVE_RAM)
        if ptr and size > 0:
            raw = ctypes.string_at(ptr, size)
            if any(b not in (0x00, 0xFF) for b in raw):
                srm_path.write_bytes(raw)

    def get_memory_view(self, region: int) -> memoryview | None:
        if not self.game_loaded:
            return None
        size = self.lib.retro_get_memory_size(region)
        ptr = self.lib.retro_get_memory_data(region)
        if not ptr or size == 0:
            return None
        arr_type = ctypes.c_uint8 * size

        return memoryview(arr_type.from_address(ptr))

    def close(self):
        if self.game_loaded:
            self.lib.retro_unload_game()
            self.game_loaded = False
            self.lib.retro_deinit()