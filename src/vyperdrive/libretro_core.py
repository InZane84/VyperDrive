from vyperdrive.paths import config_dir as _vd_cfg_dir, data_dir as _vd_data_dir
# SPDX-License-Identifier: MIT

import ctypes
import sys
import logging
import os
import zlib
from pathlib import Path

logger = logging.getLogger(__name__)

# Environment commands (libretro.h)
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
RETRO_ENVIRONMENT_SET_HW_RENDER = 14
RETRO_ENVIRONMENT_GET_VARIABLE = 15
RETRO_ENVIRONMENT_SET_VARIABLES = 16
RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE = 17
RETRO_ENVIRONMENT_SET_SUPPORT_NO_GAME = 18
RETRO_ENVIRONMENT_GET_LOG_INTERFACE = 27
RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY = 31
RETRO_ENVIRONMENT_SET_SYSTEM_AV_INFO = 32
RETRO_ENVIRONMENT_SET_CONTROLLER_INFO = 35
RETRO_ENVIRONMENT_SET_GEOMETRY = 37
RETRO_ENVIRONMENT_EXPERIMENTAL = 0x10000
RETRO_ENVIRONMENT_GET_HW_RENDER_INTERFACE = 41 | RETRO_ENVIRONMENT_EXPERIMENTAL
RETRO_ENVIRONMENT_SET_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE = 43 | RETRO_ENVIRONMENT_EXPERIMENTAL
RETRO_ENVIRONMENT_GET_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_SUPPORT = 73 | RETRO_ENVIRONMENT_EXPERIMENTAL
RETRO_ENVIRONMENT_GET_CORE_OPTIONS_VERSION = 52
RETRO_ENVIRONMENT_SET_CORE_OPTIONS = 53
RETRO_ENVIRONMENT_SET_CORE_OPTIONS_INTL = 54
RETRO_ENVIRONMENT_SET_CORE_OPTIONS_DISPLAY = 55
RETRO_ENVIRONMENT_GET_PREFERRED_HW_RENDER = 56
RETRO_ENVIRONMENT_SET_AUDIO_BUFFER_STATUS_CALLBACK = 62
RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2 = 67
RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2_INTL = 68
RETRO_ENVIRONMENT_SET_CORE_OPTIONS_UPDATE_DISPLAY_CALLBACK = 69


RETRO_HW_CONTEXT_VULKAN = 6
RETRO_HW_RENDER_INTERFACE_VULKAN = 0
RETRO_HW_RENDER_INTERFACE_VULKAN_VERSION = 5
RETRO_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_VULKAN = 0
RETRO_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_VULKAN_VERSION = 2

# Pixel formats
RETRO_PIXEL_FORMAT_0RGB1555 = 0
RETRO_PIXEL_FORMAT_XRGB8888 = 1
RETRO_PIXEL_FORMAT_RGB565 = 2

# Devices & Joypad IDs
RETRO_DEVICE_NONE = 0
RETRO_DEVICE_JOYPAD = 1
RETRO_DEVICE_MOUSE = 2
RETRO_DEVICE_KEYBOARD = 3
RETRO_DEVICE_LIGHTGUN = 4
RETRO_DEVICE_ANALOG = 5
RETRO_DEVICE_POINTER = 6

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

RETRO_DEVICE_ID_JOYPAD_L2 = 12
RETRO_DEVICE_ID_JOYPAD_R2 = 13
RETRO_DEVICE_ID_JOYPAD_L3 = 14
RETRO_DEVICE_ID_JOYPAD_R3 = 15

RETRO_DEVICE_INDEX_ANALOG_LEFT = 0
RETRO_DEVICE_INDEX_ANALOG_RIGHT = 1
RETRO_DEVICE_INDEX_ANALOG_BUTTON = 2
RETRO_DEVICE_ID_ANALOG_X = 0
RETRO_DEVICE_ID_ANALOG_Y = 1

RETRO_DEVICE_ID_MOUSE_X = 0
RETRO_DEVICE_ID_MOUSE_Y = 1
RETRO_DEVICE_ID_MOUSE_LEFT = 2
RETRO_DEVICE_ID_MOUSE_RIGHT = 3
RETRO_DEVICE_ID_MOUSE_WHEELUP = 4
RETRO_DEVICE_ID_MOUSE_WHEELDOWN = 5
RETRO_DEVICE_ID_MOUSE_MIDDLE = 6
RETRO_DEVICE_ID_MOUSE_HORIZ_WHEELUP = 7
RETRO_DEVICE_ID_MOUSE_HORIZ_WHEELDOWN = 8
RETRO_DEVICE_ID_MOUSE_BUTTON_4 = 9
RETRO_DEVICE_ID_MOUSE_BUTTON_5 = 10
RETRO_DEVICE_ID_POINTER_X = 0
RETRO_DEVICE_ID_POINTER_Y = 1
RETRO_DEVICE_ID_POINTER_PRESSED = 2


# Memory regions
RETRO_MEMORY_SAVE_RAM = 0
RETRO_MEMORY_RTC = 1
RETRO_MEMORY_SYSTEM_RAM = 2
RETRO_MEMORY_VIDEO_RAM = 3

# Log levels (enum retro_log_level)
RETRO_LOG_DEBUG = 0
RETRO_LOG_INFO = 1
RETRO_LOG_WARN = 2
RETRO_LOG_ERROR = 3


class RetroSystemInfo(ctypes.Structure):
    _fields_ = [
        ("library_name", ctypes.c_char_p),
        ("library_version", ctypes.c_char_p),
        ("valid_extensions", ctypes.c_char_p),
        ("need_fullpath", ctypes.c_bool),
        ("block_extract", ctypes.c_bool),
    ]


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


class RetroAudioBufferStatusCallback(ctypes.Structure):
    _fields_ = [("callback", ctypes.c_void_p)]


class RetroInputDescriptor(ctypes.Structure):
    _fields_ = [
        ("port", ctypes.c_uint),
        ("device", ctypes.c_uint),
        ("index", ctypes.c_uint),
        ("id", ctypes.c_uint),
        ("description", ctypes.c_char_p),
    ]


class RetroVariable(ctypes.Structure):
    _fields_ = [
        ("key", ctypes.c_char_p),
        ("value", ctypes.c_char_p),
    ]

RETRO_NUM_CORE_OPTION_VALUES_MAX = 128

class RetroCoreOptionValue(ctypes.Structure):
    _fields_ = [
        ("value", ctypes.c_char_p),
        ("label", ctypes.c_char_p),
    ]

class RetroCoreOptionDefinition(ctypes.Structure):
    _fields_ = [
        ("key", ctypes.c_char_p),
        ("desc", ctypes.c_char_p),
        ("info", ctypes.c_char_p),
        ("values", RetroCoreOptionValue * RETRO_NUM_CORE_OPTION_VALUES_MAX),
        ("default_value", ctypes.c_char_p),
    ]

class RetroCoreOptionsIntl(ctypes.Structure):
    _fields_ = [
        ("us", ctypes.POINTER(RetroCoreOptionDefinition)),
        ("local", ctypes.POINTER(RetroCoreOptionDefinition)),
    ]

class RetroCoreOptionV2Category(ctypes.Structure):
    _fields_ = [
        ("key", ctypes.c_char_p),
        ("desc", ctypes.c_char_p),
        ("info", ctypes.c_char_p),
    ]

class RetroCoreOptionV2Definition(ctypes.Structure):
    _fields_ = [
        ("key", ctypes.c_char_p),
        ("desc", ctypes.c_char_p),
        ("desc_categorized", ctypes.c_char_p),
        ("info", ctypes.c_char_p),
        ("info_categorized", ctypes.c_char_p),
        ("category_key", ctypes.c_char_p),
        ("values", RetroCoreOptionValue * RETRO_NUM_CORE_OPTION_VALUES_MAX),
        ("default_value", ctypes.c_char_p),
    ]

class RetroCoreOptionsV2(ctypes.Structure):
    _fields_ = [
        ("categories", ctypes.POINTER(RetroCoreOptionV2Category)),
        ("definitions", ctypes.POINTER(RetroCoreOptionV2Definition)),
    ]

class RetroCoreOptionsV2Intl(ctypes.Structure):
    _fields_ = [
        ("us", ctypes.POINTER(RetroCoreOptionsV2)),
        ("local", ctypes.POINTER(RetroCoreOptionsV2)),
    ]

class RetroCoreOptionDisplay(ctypes.Structure):
    _fields_ = [
        ("key", ctypes.c_char_p),
        ("visible", ctypes.c_bool),
    ]


RETRO_NUM_CORE_OPTION_VALUES_MAX = 128
class RetroCoreOptionValue(ctypes.Structure):
    _fields_ = [("value", ctypes.c_char_p), ("label", ctypes.c_char_p)]
class RetroCoreOptionDefinition(ctypes.Structure):
    _fields_ = [("key", ctypes.c_char_p), ("desc", ctypes.c_char_p), ("info", ctypes.c_char_p), ("values", RetroCoreOptionValue * 128), ("default_value", ctypes.c_char_p)]
class RetroCoreOptionsIntl(ctypes.Structure):
    _fields_ = [("us", ctypes.POINTER(RetroCoreOptionDefinition)), ("local", ctypes.POINTER(RetroCoreOptionDefinition))]
class RetroCoreOptionV2Category(ctypes.Structure):
    _fields_ = [("key", ctypes.c_char_p), ("desc", ctypes.c_char_p), ("info", ctypes.c_char_p)]
class RetroCoreOptionV2Definition(ctypes.Structure):
    _fields_ = [("key", ctypes.c_char_p), ("desc", ctypes.c_char_p), ("desc_categorized", ctypes.c_char_p), ("info", ctypes.c_char_p), ("info_categorized", ctypes.c_char_p), ("category_key", ctypes.c_char_p), ("values", RetroCoreOptionValue * 128), ("default_value", ctypes.c_char_p)]
class RetroCoreOptionsV2(ctypes.Structure):
    _fields_ = [("categories", ctypes.POINTER(RetroCoreOptionV2Category)), ("definitions", ctypes.POINTER(RetroCoreOptionV2Definition))]
class RetroCoreOptionsV2Intl(ctypes.Structure):
    _fields_ = [("us", ctypes.POINTER(RetroCoreOptionsV2)), ("local", ctypes.POINTER(RetroCoreOptionsV2))]
class RetroCoreOptionDisplay(ctypes.Structure):
    _fields_ = [("key", ctypes.c_char_p), ("visible", ctypes.c_bool)]
CB_CORE_OPTIONS_UPDATE_DISPLAY = ctypes.CFUNCTYPE(ctypes.c_bool)
class RetroCoreOptionsUpdateDisplayCallback(ctypes.Structure):
    _fields_ = [("callback", CB_CORE_OPTIONS_UPDATE_DISPLAY)]
class RetroMessage(ctypes.Structure):
    _fields_ = [
        ("msg", ctypes.c_char_p),
        ("frames", ctypes.c_uint),
    ]


# Callback types
CB_ENVIRONMENT = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_uint, ctypes.c_void_p)

CB_VIDEO_REFRESH = ctypes.CFUNCTYPE(
    None, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_size_t
)

CB_AUDIO_SAMPLE = ctypes.CFUNCTYPE(None, ctypes.c_int16, ctypes.c_int16)

CB_AUDIO_SAMPLE_BATCH = ctypes.CFUNCTYPE(
    ctypes.c_size_t, ctypes.POINTER(ctypes.c_int16), ctypes.c_size_t
)

CB_AUDIO_BUFFER_STATUS = ctypes.CFUNCTYPE(None, ctypes.c_bool, ctypes.c_uint, ctypes.c_bool)

CB_INPUT_POLL = ctypes.CFUNCTYPE(None)

CB_INPUT_STATE = ctypes.CFUNCTYPE(
    ctypes.c_int16, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint
)

CB_LOG_PRINTF = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p)


class RetroLogCallback(ctypes.Structure):
    _fields_ = [("log", ctypes.c_void_p)]


RETRO_ENVIRONMENT_SET_HW_RENDER = 14
RETRO_HW_FRAME_BUFFER_VALID = ctypes.c_void_p(-1).value

# enum retro_hw_context_type
RETRO_HW_CONTEXT_NONE = 0
RETRO_HW_CONTEXT_OPENGL = 1
RETRO_HW_CONTEXT_OPENGLES2 = 2
RETRO_HW_CONTEXT_OPENGL_CORE = 3
RETRO_HW_CONTEXT_OPENGLES3 = 4

CB_HW_CONTEXT_RESET = ctypes.CFUNCTYPE(None)
CB_HW_GET_CURRENT_FRAMEBUFFER = ctypes.CFUNCTYPE(ctypes.c_size_t)
CB_HW_GET_PROC_ADDRESS = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_char_p)


class RetroHWRenderCallback(ctypes.Structure):
    _fields_ = [
        ("context_type", ctypes.c_int),
        ("context_reset", ctypes.c_void_p),
        ("get_current_framebuffer", ctypes.c_void_p),
        ("get_proc_address", ctypes.c_void_p),
        ("depth", ctypes.c_bool),
        ("stencil", ctypes.c_bool),
        ("bottom_left_origin", ctypes.c_bool),
        ("version_major", ctypes.c_uint),
        ("version_minor", ctypes.c_uint),
        ("cache_context", ctypes.c_bool),
        ("context_destroy", ctypes.c_void_p),
        ("debug_context", ctypes.c_bool),
    ]


class RetroVulkanImage(ctypes.Structure):
    _fields_ = [
        ("image_view", ctypes.c_uint64),
        ("image_layout", ctypes.c_int),
        ("_pad0", ctypes.c_uint32),
        # VkImageViewCreateInfo embedded by value (80 bytes on 64-bit):
        ("ci_sType", ctypes.c_int),
        ("_pad1", ctypes.c_uint32),
        ("ci_pNext", ctypes.c_void_p),
        ("ci_flags", ctypes.c_uint32),
        ("_pad2", ctypes.c_uint32),
        ("image", ctypes.c_uint64),
        ("viewType", ctypes.c_int),
        ("format", ctypes.c_int),
        ("components", ctypes.c_uint32 * 4),
        ("subresourceRange", ctypes.c_uint32 * 5),
    ]


CB_VK_SET_IMAGE = ctypes.CFUNCTYPE(
    None,
    ctypes.c_void_p,
    ctypes.POINTER(RetroVulkanImage),
    ctypes.c_uint32,
    ctypes.POINTER(ctypes.c_uint64),
    ctypes.c_uint32,
)
CB_VK_GET_SYNC_INDEX = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)
CB_VK_GET_SYNC_INDEX_MASK = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)
CB_VK_SET_COMMAND_BUFFERS = ctypes.CFUNCTYPE(
    None, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)
)
CB_VK_WAIT_SYNC_INDEX = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
CB_VK_LOCK_QUEUE = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
CB_VK_UNLOCK_QUEUE = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
CB_VK_SET_SIGNAL_SEMAPHORE = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint64)


class RetroHWRenderInterfaceVulkan(ctypes.Structure):
    _fields_ = [
        ("interface_type", ctypes.c_int),
        ("interface_version", ctypes.c_uint),
        ("handle", ctypes.c_void_p),
        ("instance", ctypes.c_void_p),
        ("gpu", ctypes.c_void_p),
        ("device", ctypes.c_void_p),
        ("get_device_proc_addr", ctypes.c_void_p),
        ("get_instance_proc_addr", ctypes.c_void_p),
        ("queue", ctypes.c_void_p),
        ("queue_index", ctypes.c_uint),
        ("set_image", CB_VK_SET_IMAGE),
        ("get_sync_index", CB_VK_GET_SYNC_INDEX),
        ("get_sync_index_mask", CB_VK_GET_SYNC_INDEX_MASK),
        ("set_command_buffers", CB_VK_SET_COMMAND_BUFFERS),
        ("wait_sync_index", CB_VK_WAIT_SYNC_INDEX),
        ("lock_queue", CB_VK_LOCK_QUEUE),
        ("unlock_queue", CB_VK_UNLOCK_QUEUE),
        ("set_signal_semaphore", CB_VK_SET_SIGNAL_SEMAPHORE),
    ]


class RetroHWRenderContextNegotiationInterface(ctypes.Structure):
    _fields_ = [
        ("interface_type", ctypes.c_int),
        ("interface_version", ctypes.c_uint),
    ]


CB_VK_GET_APPLICATION_INFO = ctypes.CFUNCTYPE(ctypes.c_void_p)
CB_VK_CREATE_DEVICE = ctypes.CFUNCTYPE(
    ctypes.c_bool,
    ctypes.c_void_p,  # retro_vulkan_context *context
    ctypes.c_void_p,  # VkInstance instance
    ctypes.c_void_p,  # VkPhysicalDevice gpu
    ctypes.c_void_p,  # VkSurfaceKHR surface
    ctypes.c_void_p,  # PFN_vkGetInstanceProcAddr get_instance_proc_addr
    ctypes.POINTER(ctypes.c_char_p),  # required_device_extensions
    ctypes.c_uint,  # num_required_device_extensions
    ctypes.POINTER(ctypes.c_char_p),  # required_device_layers
    ctypes.c_uint,  # num_required_device_layers
    ctypes.c_void_p,  # const VkPhysicalDeviceFeatures *required_features
)
CB_VK_DESTROY_DEVICE = ctypes.CFUNCTYPE(None)
CB_VK_CREATE_INSTANCE_WRAPPER = ctypes.CFUNCTYPE(
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
)
CB_VK_CREATE_INSTANCE = ctypes.CFUNCTYPE(
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
    CB_VK_CREATE_INSTANCE_WRAPPER,
    ctypes.c_void_p,
)
CB_VK_CREATE_DEVICE_WRAPPER = ctypes.CFUNCTYPE(
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
)
CB_VK_CREATE_DEVICE2 = ctypes.CFUNCTYPE(
    ctypes.c_bool,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
    CB_VK_CREATE_DEVICE_WRAPPER,
    ctypes.c_void_p,
)


class RetroHWRenderContextNegotiationInterfaceVulkanV1(ctypes.Structure):
    _fields_ = [
        ("interface_type", ctypes.c_int),
        ("interface_version", ctypes.c_uint),
        ("get_application_info", CB_VK_GET_APPLICATION_INFO),
        ("create_device", CB_VK_CREATE_DEVICE),
        ("destroy_device", CB_VK_DESTROY_DEVICE),
    ]


class RetroHWRenderContextNegotiationInterfaceVulkan(ctypes.Structure):
    _fields_ = [
        ("interface_type", ctypes.c_int),
        ("interface_version", ctypes.c_uint),
        ("get_application_info", CB_VK_GET_APPLICATION_INFO),
        ("create_device", CB_VK_CREATE_DEVICE),
        ("destroy_device", CB_VK_DESTROY_DEVICE),
        ("create_instance", CB_VK_CREATE_INSTANCE),
        ("create_device2", CB_VK_CREATE_DEVICE2),
    ]


class LibretroCore:
    """Generic ctypes frontend host for libretro cores."""

    def __init__(
        self,
        core_path: str,
        system_dir: str | Path | None = None,
        save_dir: str | Path | None = None,
        core_options: dict[str, str] | None = None,
    ):
        # self.core_options: dict[str, str] = dict(core_options) if core_options else {}
        # self.default_options: dict[str, str] = {}
        self.option_choices: dict[str, list[str]] = {}
        self.option_labels: dict[str, str] = {}
        self.option_descriptions: dict[str, str] = {}
        self.option_categories: dict[str, str] = {}
        self.option_visible: dict[str, bool] = {}
        # self._options_dirty = bool(self.core_options)
        # self._var_val_bufs: dict[str, bytes] = {}

        base_data_dir = _vd_data_dir()
        env_sys = os.environ.get("VYPERDRIVE_SYSTEM_DIR")
        resolved_sys = Path(env_sys) if env_sys else (Path(system_dir) if system_dir is not None else (base_data_dir / "system"))
        resolved_save = Path(save_dir) if save_dir is not None else (base_data_dir / "saves")

        self.core_path = str(Path(core_path).resolve())
        self.system_dir = str(resolved_sys.expanduser().resolve())
        self.save_dir = str(resolved_save.expanduser().resolve())
        os.makedirs(self.system_dir, exist_ok=True)
        os.makedirs(self.save_dir, exist_ok=True)

        self._sys_dir_bytes = self.system_dir.encode("utf-8")
        self._save_dir_bytes = self.save_dir.encode("utf-8")

        self._sys_dir_cstr = ctypes.c_char_p(self._sys_dir_bytes)
        self._save_dir_cstr = ctypes.c_char_p(self._save_dir_bytes)

        # Video / Audio state
        self.pixel_format = RETRO_PIXEL_FORMAT_RGB565
        self.rotation = 0
        self.frame_width = 320
        self.frame_height = 224
        self.frame_pitch = 640
        self.aspect_ratio: float = 0.0
        self.frame_buffer: bytes | None = None
        self.audio_buffer = bytearray()
        self._audio_buffer_status_cb = None

        # Input & Core state
        self.buttons: dict[tuple[int, int], int] = {}
        self.analogs: dict[tuple[int, int, int], int] = {}
        self.mouse_rel_x: dict[int, int] = {}
        self.mouse_rel_y: dict[int, int] = {}
        self.mouse_buttons: dict[tuple[int, int], int] = {}
        self.input_descriptors: dict[tuple[int, int], str] = {}
        self.pointer_x: dict[int, int] = {}
        self.pointer_y: dict[int, int] = {}
        self.pointer_pressed: dict[int, int] = {}

        self.game_loaded = False
        self.shutdown_requested = False
        self.supports_no_game = False
        self.last_message: str | None = None

        # init the hardware opengl renderer state
        self.hw_render_enabled = False
        self.hw_context_type = RETRO_HW_CONTEXT_NONE
        self.hw_version_major = 3
        self.hw_version_minor = 3
        self.hw_depth = True
        self.hw_stencil = False
        self.hw_bottom_left_origin = True
        self.hw_fbo_id: int = 0
        self.hw_frame_rendered = False
        self.hw_proc_resolver = None
        self._hw_context_reset_cb = None
        self._hw_context_destroy_cb = None
        self.vk_context = None
        self.vk_negotiation: RetroHWRenderContextNegotiationInterfaceVulkan | None = None
        self._cb_hw_get_fbo = CB_HW_GET_CURRENT_FRAMEBUFFER(lambda: self.hw_fbo_id)
        self._cb_hw_get_proc = CB_HW_GET_PROC_ADDRESS(self._on_hw_get_proc_address)
        self._cb_hw_get_fbo_ptr = ctypes.cast(self._cb_hw_get_fbo, ctypes.c_void_p)
        self._cb_hw_get_proc_ptr = ctypes.cast(self._cb_hw_get_proc, ctypes.c_void_p)

        # Core options (v1 variable storage)
        self.core_options: dict[str, str] = dict(core_options) if core_options else {}
        self.default_options: dict[str, str] = {}
        self._options_dirty = bool(self.core_options)
        self._var_val_bufs: dict[str, bytes] = {}

        # Load shared library & inspect system info
        self.lib = ctypes.CDLL(self.core_path, winmode=0) if sys.platform == "win32" else ctypes.CDLL(self.core_path)
        self._setup_signatures()

        sys_info = RetroSystemInfo()
        self.lib.retro_get_system_info(ctypes.byref(sys_info))
        self.core_name = (
            sys_info.library_name.decode("utf-8", errors="replace")
            if sys_info.library_name
            else Path(core_path).stem
        )
        self.core_version = (
            sys_info.library_version.decode("utf-8", errors="replace")
            if sys_info.library_version
            else "unknown"
        )
        self.valid_extensions = (
            sys_info.valid_extensions.decode("utf-8").split("|")
            if sys_info.valid_extensions
            else []
        )
        self.need_fullpath = bool(sys_info.need_fullpath)

        # Register callbacks & initialize core
        self._register_callbacks()
        self.lib.retro_init()
        self._initialized = True

    def __enter__(self) -> "LibretroCore":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def set_core_option(self, key: str, value: str) -> None:
        if self.core_options.get(key) != value:
            self.core_options[key] = value
            self._options_dirty = True
            if getattr(self, "_update_display_cb", None) is not None and getattr(self, "game_loaded", False):
                self._update_display_pending = True

    def _parse_core_options_v1(self, defs_ptr) -> None:
        if not defs_ptr:
            return
        idx = 0
        while defs_ptr[idx].key:
            d = defs_ptr[idx]
            key = d.key.decode("utf-8")
            label = d.desc.decode("utf-8", errors="replace").strip() if d.desc else key
            info = d.info.decode("utf-8", errors="replace").strip() if d.info else ""
            choices = [
                d.values[v].value.decode("utf-8")
                for v in range(RETRO_NUM_CORE_OPTION_VALUES_MAX)
                if d.values[v].value
            ]
            if choices:
                default_val = d.default_value.decode("utf-8") if d.default_value else choices[0]
                if default_val not in choices:
                    default_val = choices[0]
                self.option_labels[key] = label or key
                if info:
                    self.option_descriptions[key] = info
                self.option_choices[key] = choices
                self.default_options[key] = default_val
                self.core_options.setdefault(key, default_val)
                self.option_visible.setdefault(key, True)
            idx += 1

    def _parse_core_options_v2(self, v2_ptr) -> None:
        if not v2_ptr:
            return
        v2 = v2_ptr.contents
        cat_names: dict[str, str] = {}
        if v2.categories:
            c_idx = 0
            while v2.categories[c_idx].key:
                c = v2.categories[c_idx]
                ckey = c.key.decode("utf-8")
                cat_names[ckey] = c.desc.decode("utf-8", errors="replace").strip() if c.desc else ckey
                c_idx += 1
        if not v2.definitions:
            return
        idx = 0
        while v2.definitions[idx].key:
            d = v2.definitions[idx]
            key = d.key.decode("utf-8")
            ckey = d.category_key.decode("utf-8") if d.category_key else ""
            cat_label = cat_names.get(ckey, "")
            raw_desc = d.desc_categorized or d.desc
            label = raw_desc.decode("utf-8", errors="replace").strip() if raw_desc else key
            if cat_label:
                label = f"[{cat_label}] {label}"
                self.option_categories[key] = cat_label
            raw_info = d.info_categorized or d.info
            info = raw_info.decode("utf-8", errors="replace").strip() if raw_info else ""
            choices = [
                d.values[v].value.decode("utf-8")
                for v in range(RETRO_NUM_CORE_OPTION_VALUES_MAX)
                if d.values[v].value
            ]
            if choices:
                default_val = d.default_value.decode("utf-8") if d.default_value else choices[0]
                if default_val not in choices:
                    default_val = choices[0]
                self.option_labels[key] = label or key
                if info:
                    self.option_descriptions[key] = info
                self.option_choices[key] = choices
                self.default_options[key] = default_val
                self.core_options.setdefault(key, default_val)
                self.option_visible.setdefault(key, True)
            idx += 1

    def _setup_signatures(self) -> None:
        self.lib.retro_init.restype = None
        self.lib.retro_deinit.restype = None
        self.lib.retro_run.restype = None
        self.lib.retro_reset.restype = None

        self.lib.retro_get_system_info.argtypes = [ctypes.POINTER(RetroSystemInfo)]
        self.lib.retro_get_system_info.restype = None

        self.lib.retro_get_system_av_info.argtypes = [ctypes.POINTER(RetroSystemAVInfo)]
        self.lib.retro_get_system_av_info.restype = None

        self.lib.retro_load_game.argtypes = [ctypes.POINTER(RetroGameInfo)]
        self.lib.retro_load_game.restype = ctypes.c_bool
        self.lib.retro_unload_game.restype = None

        self.lib.retro_set_controller_port_device.argtypes = [ctypes.c_uint, ctypes.c_uint]
        self.lib.retro_set_controller_port_device.restype = None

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

    def _register_callbacks(self) -> None:
        self._cb_env = CB_ENVIRONMENT(self._on_environment)
        self._cb_video = CB_VIDEO_REFRESH(self._on_video_refresh)
        self._cb_audio = CB_AUDIO_SAMPLE(self._on_audio_sample)
        self._cb_audio_batch = CB_AUDIO_SAMPLE_BATCH(self._on_audio_sample_batch)
        self._cb_input_poll = CB_INPUT_POLL(self._on_input_poll)
        self._cb_input_state = CB_INPUT_STATE(self._on_input_state)
        self._cb_log = CB_LOG_PRINTF(self._on_log)

        self.lib.retro_set_environment(self._cb_env)
        self.lib.retro_set_video_refresh(self._cb_video)
        self.lib.retro_set_audio_sample(self._cb_audio)
        self.lib.retro_set_audio_sample_batch(self._cb_audio_batch)
        self.lib.retro_set_input_poll(self._cb_input_poll)
        self.lib.retro_set_input_state(self._cb_input_state)

    # hw opengl renderer helpers
    def _on_hw_get_proc_address(self, sym: bytes | None) -> int | None:
        if not sym or self.hw_proc_resolver is None:
            return None
        return self.hw_proc_resolver(sym)

    def trigger_hw_context_reset(self) -> None:
        if self._hw_context_reset_cb:
            self._hw_context_reset_cb()

    def trigger_hw_context_destroy(self) -> None:
        cb = self._hw_context_destroy_cb
        self._hw_context_destroy_cb = None
        if cb:
            cb()

    # ==============================================================================

    def _on_log(self, level: int, fmt: bytes | None) -> None:
        if not fmt:
            return
        text = fmt.decode("utf-8", errors="replace").rstrip("\n")
        prefix = f"[{self.core_name}] "
        if level == RETRO_LOG_DEBUG:
            logger.debug("%s%s", prefix, text)
        elif level == RETRO_LOG_INFO:
            logger.info("%s%s", prefix, text)
        elif level == RETRO_LOG_WARN:
            print(f"[WARN] {prefix}{text}", flush=True)
        else:
            print(f"[ERR] {prefix}{text}", flush=True)

    def _on_environment(self, cmd: int, data: int) -> bool:

        if cmd == RETRO_ENVIRONMENT_SHUTDOWN:
            print(f"[ENV] {self.core_name} requested SHUTDOWN", flush=True)
            self.shutdown_requested = True
        if cmd == RETRO_ENVIRONMENT_GET_VARIABLE:
            if not data:
                return True  # Core is probing whether GET_VARIABLE is supported
            var = RetroVariable.from_address(data)
            if var.key:
                key_str = var.key.decode("utf-8")
                ptr_size = ctypes.sizeof(ctypes.c_void_p)
                if key_str in self.core_options:
                    encoded = self.core_options[key_str].encode("utf-8")
                    cstr = ctypes.c_char_p(encoded)
                    self._var_val_bufs[key_str] = (encoded, cstr)
                    ctypes.c_void_p.from_address(data + ptr_size).value = ctypes.cast(
                        cstr, ctypes.c_void_p
                    ).value
                else:
                    ctypes.c_void_p.from_address(data + ptr_size).value = None
            return True
        if not data:
            return False
        if (cmd & ~0x10000) == 36:  # RETRO_ENVIRONMENT_SET_MEMORY_MAPS
            class _RetroMemoryDescriptor(ctypes.Structure):
                _fields_ = [
                    ("flags", ctypes.c_uint64),
                    ("ptr", ctypes.c_void_p),
                    ("offset", ctypes.c_size_t),
                    ("start", ctypes.c_size_t),
                    ("select", ctypes.c_size_t),
                    ("disconnect", ctypes.c_size_t),
                    ("len", ctypes.c_size_t),
                    ("addrspace", ctypes.c_char_p),
                ]
            class _RetroMemoryMap(ctypes.Structure):
                _fields_ = [
                    ("descriptors", ctypes.POINTER(_RetroMemoryDescriptor)),
                    ("num_descriptors", ctypes.c_uint),
                ]
            mmap = ctypes.cast(data, ctypes.POINTER(_RetroMemoryMap)).contents
            descs = []
            for i in range(mmap.num_descriptors):
                d = mmap.descriptors[i]
                if d.ptr and d.len > 0:
                    descs.append({
                        "flags": int(d.flags),
                        "ptr": int(d.ptr) + int(d.offset),
                        "start": int(d.start),
                        "len": int(d.len),
                        "addrspace": d.addrspace.decode("utf-8", "ignore") if d.addrspace else "",
                    })
            self._memory_maps = descs
            return True

        # if cmd not in (RETRO_ENVIRONMENT_GET_VARIABLE, RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE):
        #    print(f"[ENV] cmd={cmd} (base={cmd & 0xFFFF}, flags=0x{cmd & ~0xFFFF:X})")

        if cmd == RETRO_ENVIRONMENT_SET_ROTATION:
            self.rotation = ctypes.c_uint.from_address(data).value
            return True
        elif cmd == RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:
            self.pixel_format = ctypes.c_int.from_address(data).value
            return True
        elif cmd == RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
            ctypes.c_void_p.from_address(data).value = ctypes.cast(
                self._sys_dir_cstr, ctypes.c_void_p
            ).value
            return True
        elif cmd == RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
            ctypes.c_void_p.from_address(data).value = ctypes.cast(
                self._save_dir_cstr, ctypes.c_void_p
            ).value
            return True
        elif cmd == RETRO_ENVIRONMENT_GET_CAN_DUPE:
            ctypes.c_bool.from_address(data).value = True
            return True
        elif cmd == RETRO_ENVIRONMENT_GET_OVERSCAN:
            ctypes.c_bool.from_address(data).value = False
            return True

        elif cmd == RETRO_ENVIRONMENT_GET_LOG_INTERFACE:
            if not any(
                k in self.core_name.lower() for k in ("mupen", "parallel", "flycast", "pcee")
            ):
                return False
            ctypes.c_void_p.from_address(data).value = ctypes.cast(
                self._cb_log, ctypes.c_void_p
            ).value
            return True

        elif cmd == RETRO_ENVIRONMENT_SET_MESSAGE:
            msg = RetroMessage.from_address(data)
            if msg.msg:
                self.last_message = msg.msg.decode("utf-8", errors="replace")
                logger.info("[%s OSD] %s", self.core_name, self.last_message)
            return True
        elif cmd == RETRO_ENVIRONMENT_SET_SUPPORT_NO_GAME:
            self.supports_no_game = ctypes.c_bool.from_address(data).value
            return True
        elif cmd == RETRO_ENVIRONMENT_SET_GEOMETRY:
            geom = RetroGameGeometry.from_address(data)
            self.frame_width = geom.base_width
            self.frame_height = geom.base_height
            if geom.aspect_ratio > 0.0:
                self.aspect_ratio = float(geom.aspect_ratio)
            return True
        elif cmd == RETRO_ENVIRONMENT_SET_SYSTEM_AV_INFO:
            av = RetroSystemAVInfo.from_address(data)
            self.frame_width = av.geometry.base_width
            self.frame_height = av.geometry.base_height
            if av.geometry.aspect_ratio > 0.0:
                self.aspect_ratio = float(av.geometry.aspect_ratio)
            return True
        elif cmd == RETRO_ENVIRONMENT_SET_INPUT_DESCRIPTORS:
            self.input_descriptors.clear()
            descs = ctypes.cast(data, ctypes.POINTER(RetroInputDescriptor))
            idx = 0
            while descs[idx].description:
                if descs[idx].device == RETRO_DEVICE_JOYPAD:
                    label = descs[idx].description.decode("utf-8", errors="replace")
                    self.input_descriptors[(descs[idx].port, descs[idx].id)] = label
                idx += 1
            return True
        elif cmd == RETRO_ENVIRONMENT_GET_CORE_OPTIONS_VERSION:
            ctypes.c_uint.from_address(data).value = 2
            return True
        elif cmd == RETRO_ENVIRONMENT_SET_CORE_OPTIONS:
            self._parse_core_options_v1(ctypes.cast(data, ctypes.POINTER(RetroCoreOptionDefinition)))
            return True
        elif cmd == RETRO_ENVIRONMENT_SET_CORE_OPTIONS_INTL:
            self._parse_core_options_v1(RetroCoreOptionsIntl.from_address(data).us)
            return True
        elif cmd == RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2:
            self._parse_core_options_v2(ctypes.cast(data, ctypes.POINTER(RetroCoreOptionsV2)))
            return True
        elif cmd == RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2_INTL:
            self._parse_core_options_v2(RetroCoreOptionsV2Intl.from_address(data).us)
            return True
        elif cmd == RETRO_ENVIRONMENT_SET_CORE_OPTIONS_DISPLAY:
            disp = RetroCoreOptionDisplay.from_address(data)
            if disp.key:
                self.option_visible[disp.key.decode("utf-8")] = bool(disp.visible)
                self._option_vis_dirty = True
            return True
        elif cmd == RETRO_ENVIRONMENT_SET_CORE_OPTIONS_UPDATE_DISPLAY_CALLBACK:
            fn_addr = ctypes.c_void_p.from_address(data).value if data else None
            self._update_display_cb = CB_CORE_OPTIONS_UPDATE_DISPLAY(fn_addr) if fn_addr else None
            return True
        elif cmd == RETRO_ENVIRONMENT_SET_VARIABLES:
            vars_ptr = ctypes.cast(data, ctypes.POINTER(RetroVariable))
            idx = 0
            while vars_ptr[idx].key:
                key = vars_ptr[idx].key.decode("utf-8")
                desc = (
                    vars_ptr[idx].value.decode("utf-8", errors="replace")
                    if vars_ptr[idx].value
                    else ""
                )
                if "; " in desc:
                    label, choices_str = desc.split("; ", 1)
                    choices = choices_str.split("|")
                    if choices:
                        self.option_labels[key] = label.strip() or key
                        self.option_choices[key] = choices
                        self.default_options[key] = choices[0]
                        self.core_options.setdefault(key, choices[0])
                idx += 1
            return True
        elif cmd == RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
            ctypes.c_bool.from_address(data).value = self._options_dirty
            self._options_dirty = False
            return True

        elif cmd == RETRO_ENVIRONMENT_SET_AUDIO_BUFFER_STATUS_CALLBACK:
            cb_struct = RetroAudioBufferStatusCallback.from_address(data)
            self._audio_buffer_status_cb = (
                CB_AUDIO_BUFFER_STATUS(cb_struct.callback) if cb_struct.callback else None
            )
            return True

        elif cmd == RETRO_ENVIRONMENT_GET_PREFERRED_HW_RENDER:
            prefer = (
                RETRO_HW_CONTEXT_VULKAN
                if any(
                    k in self.core_name.lower()
                    for k in (
                        "pcee", "pcsx2", "lrps2", "parallel", "dolphin", "ppsspp",
                        "azahar", "citra", "xemu", "mupen", "swanstation", "duckstation",
                        "flycast", "mednafen_psx", "beetle_psx", "melonds",
                    )
                )
                else RETRO_HW_CONTEXT_OPENGL_CORE
            )

            ctypes.c_uint.from_address(data).value = prefer
            return True

        # set that hw renderer
        elif cmd == RETRO_ENVIRONMENT_SET_HW_RENDER:
            hw = RetroHWRenderCallback.from_address(data)
            if hw.context_type not in (
                RETRO_HW_CONTEXT_OPENGL,
                RETRO_HW_CONTEXT_OPENGL_CORE,
                RETRO_HW_CONTEXT_OPENGLES2,
                RETRO_HW_CONTEXT_OPENGLES3,
                RETRO_HW_CONTEXT_VULKAN,
            ):
                return False
            self.hw_render_enabled = True
            self.hw_context_type = hw.context_type
            self.hw_version_major = hw.version_major or 3
            self.hw_version_minor = hw.version_minor or 3
            self.hw_depth = bool(hw.depth)
            self.hw_stencil = bool(hw.stencil)
            self.hw_bottom_left_origin = bool(hw.bottom_left_origin)
            self._hw_context_reset_cb = (
                CB_HW_CONTEXT_RESET(hw.context_reset) if hw.context_reset else None
            )
            self._hw_context_destroy_cb = (
                CB_HW_CONTEXT_RESET(hw.context_destroy) if hw.context_destroy else None
            )
            hw.get_current_framebuffer = self._cb_hw_get_fbo_ptr.value
            hw.get_proc_address = self._cb_hw_get_proc_ptr.value
            return True

        elif cmd == RETRO_ENVIRONMENT_GET_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_SUPPORT:
            neg = RetroHWRenderContextNegotiationInterface.from_address(data)
            if neg.interface_type == RETRO_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_VULKAN:
                neg.interface_version = RETRO_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_VULKAN_VERSION
                return True
            return False

        elif cmd == RETRO_ENVIRONMENT_SET_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE:
            neg = RetroHWRenderContextNegotiationInterface.from_address(data)
            if neg.interface_type == RETRO_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_VULKAN:
                if neg.interface_version >= 2:
                    vneg = RetroHWRenderContextNegotiationInterfaceVulkan.from_address(data)
                    self.vk_negotiation = RetroHWRenderContextNegotiationInterfaceVulkan(
                        interface_type=vneg.interface_type,
                        interface_version=vneg.interface_version,
                        get_application_info=vneg.get_application_info,
                        create_device=vneg.create_device,
                        destroy_device=vneg.destroy_device,
                        create_instance=vneg.create_instance,
                        create_device2=vneg.create_device2,
                    )
                else:
                    vneg = RetroHWRenderContextNegotiationInterfaceVulkanV1.from_address(data)
                    self.vk_negotiation = RetroHWRenderContextNegotiationInterfaceVulkan(
                        interface_type=vneg.interface_type,
                        interface_version=vneg.interface_version,
                        get_application_info=vneg.get_application_info,
                        create_device=vneg.create_device,
                        destroy_device=vneg.destroy_device,
                        create_instance=CB_VK_CREATE_INSTANCE(),
                        create_device2=CB_VK_CREATE_DEVICE2(),
                    )
                return True
            return False

        elif cmd == RETRO_ENVIRONMENT_GET_HW_RENDER_INTERFACE:
            try:
                if self.vk_context is None:
                    from vyperdrive.vulkan_hw import VulkanHWContext

                    self.vk_context = VulkanHWContext(self.vk_negotiation)
                ctypes.c_void_p.from_address(data).value = ctypes.addressof(
                    self.vk_context.interface
                )
                return True
            except Exception:
                import traceback

                traceback.print_exc()
                return False

        return False

    def _on_video_refresh(self, data, width: int, height: int, pitch: int) -> None:
        if not data:
            return  # Duplicate frame (can_dupe)
        self.video_frame_count = getattr(self, "video_frame_count", 0) + 1
        self.frame_width = width
        self.frame_height = height
        self.frame_pitch = pitch
        if data == RETRO_HW_FRAME_BUFFER_VALID:
            self.hw_frame_rendered = True
            self.frame_buffer = None
        else:
            self.hw_frame_rendered = False
            self.frame_buffer = ctypes.string_at(data, pitch * height)
        # self.frame_buffer = ctypes.string_at(data, pitch * height)

    def _on_audio_sample(self, left: int, right: int) -> None:
        self.audio_buffer.extend(left.to_bytes(2, "little", signed=True))
        self.audio_buffer.extend(right.to_bytes(2, "little", signed=True))

    def _on_audio_sample_batch(self, data, frames: int) -> int:
        self.audio_buffer.extend(ctypes.string_at(data, frames * 4))
        return frames

    def _on_input_poll(self) -> None:
        pass

    def _on_input_state(self, port: int, device: int, index: int, button_id: int) -> int:
        if device == RETRO_DEVICE_JOYPAD:
            if button_id == 256:
                mask = 0
                for bid in range(16):
                    if self.buttons.get((port, bid), 0):
                        mask |= 1 << bid
                return mask
            return self.buttons.get((port, button_id), 0)
        if device == RETRO_DEVICE_ANALOG:
            if index == RETRO_DEVICE_INDEX_ANALOG_BUTTON:
                val = self.analogs.get((port, index, button_id), 0)
                if val:
                    return val
                return 32767 if self.buttons.get((port, button_id), 0) else 0
            return self.analogs.get((port, index, button_id), 0)
        if device == RETRO_DEVICE_MOUSE:
            if button_id == RETRO_DEVICE_ID_MOUSE_X:
                return max(-32768, min(32767, self.mouse_rel_x.get(port, 0)))
            if button_id == RETRO_DEVICE_ID_MOUSE_Y:
                return max(-32768, min(32767, self.mouse_rel_y.get(port, 0)))
            return self.mouse_buttons.get((port, button_id), 0)
        if device == RETRO_DEVICE_POINTER:
            if button_id == RETRO_DEVICE_ID_POINTER_X:
                return self.pointer_x.get(port, 0)
            if button_id == RETRO_DEVICE_ID_POINTER_Y:
                return self.pointer_y.get(port, 0)
            if button_id == RETRO_DEVICE_ID_POINTER_PRESSED:
                return self.pointer_pressed.get(port, 0)
            return 0
        return 0

    def load_rom(self, rom_path: str | os.PathLike[str] | None = None) -> RetroSystemAVInfo:
        if self.game_loaded:
            self.unload_rom()

        if rom_path is None:
            if not self.supports_no_game:
                raise ValueError(f"{self.core_name} requires a ROM path.")
            ok = self.lib.retro_load_game(None)
        else:
            rom_path_abs = str(Path(rom_path).resolve())
            self._rom_path_bytes = rom_path_abs.encode("utf-8")

            if self.need_fullpath:
                self._rom_data = None
                self._rom_buf = None
                game_info = RetroGameInfo(
                    path=self._rom_path_bytes,
                    data=None,
                    size=0,
                    meta=None,
                )
            else:
                with open(rom_path_abs, "rb") as f:
                    self._rom_data = f.read()
                self._rom_buf = ctypes.create_string_buffer(self._rom_data)
                game_info = RetroGameInfo(
                    path=self._rom_path_bytes,
                    data=ctypes.cast(self._rom_buf, ctypes.c_void_p),
                    size=len(self._rom_data),
                    meta=None,
                )

            ok = self.lib.retro_load_game(ctypes.byref(game_info))

        if not ok:
            raise RuntimeError(f"{self.core_name} failed to load ROM: {rom_path}")

        self.game_loaded = True
        self.shutdown_requested = False
        self.set_controller_port_device(0, RETRO_DEVICE_JOYPAD)
        self.set_controller_port_device(1, RETRO_DEVICE_JOYPAD)
        av_info = RetroSystemAVInfo()
        self.lib.retro_get_system_av_info(ctypes.byref(av_info))
        self.frame_width = av_info.geometry.base_width
        self.frame_height = av_info.geometry.base_height
        self.aspect_ratio = float(av_info.geometry.aspect_ratio)
        return av_info

    def unload_rom(self) -> None:
        if self.game_loaded:
            if self.hw_render_enabled:
                self.trigger_hw_context_destroy()
            self.lib.retro_unload_game()
            self.game_loaded = False
            self.frame_buffer = None
            self.audio_buffer.clear()
            self.mouse_rel_x.clear()
            self.mouse_rel_y.clear()
            self.mouse_buttons.clear()
            self.pointer_x.clear()
            self.pointer_y.clear()
            self.pointer_pressed.clear()
            self._rom_data = None
            self._rom_buf = None
            self.hw_render_enabled = False
            self.hw_frame_rendered = False
            self._hw_context_reset_cb = None
            self._hw_context_destroy_cb = None
            self._audio_buffer_status_cb = None
            self.vk_negotiation = None

    def reset(self) -> None:
        if self.game_loaded:
            self.lib.retro_reset()

    def set_button(self, port: int, button_id: int, pressed: bool) -> None:
        self.buttons[(port, button_id)] = 1 if pressed else 0

    def set_analog(self, port: int, index: int, axis_id: int, value: int) -> None:
        # Libretro expects signed 16-bit [-32767, 32767]
        self.analogs[(port, index, axis_id)] = max(-32767, min(32767, int(value)))

    def set_controller_port_device(self, port: int, device: int) -> None:
        if hasattr(self.lib, "retro_set_controller_port_device"):
            self.lib.retro_set_controller_port_device(port, device)

    def add_mouse_motion(self, port: int, dx: int, dy: int) -> None:
        self.mouse_rel_x[port] = self.mouse_rel_x.get(port, 0) + int(dx)
        self.mouse_rel_y[port] = self.mouse_rel_y.get(port, 0) + int(dy)

    def set_mouse_button(self, port: int, button_id: int, pressed: bool) -> None:
        self.mouse_buttons[(port, button_id)] = 1 if pressed else 0

    def set_pointer(self, port: int, norm_x: int, norm_y: int, pressed: bool) -> None:
        self.pointer_x[port] = max(-32767, min(32767, int(norm_x)))
        self.pointer_y[port] = max(-32767, min(32767, int(norm_y)))
        self.pointer_pressed[port] = 1 if pressed else 0

    def step_frame(self) -> None:
        if not self.game_loaded:
            return
        self.audio_buffer.clear()
        self.lib.retro_run()
        self.mouse_rel_x.clear()
        self.mouse_rel_y.clear()

    def report_audio_buffer_status(
        self, active: bool, occupancy: int, underrun_likely: bool
    ) -> None:
        if self._audio_buffer_status_cb is not None:
            self._audio_buffer_status_cb(active, max(0, min(100, int(occupancy))), underrun_likely)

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
            if not any(b not in (0x00, 0xFF) for b in raw):
                return
            if srm_path.exists() and srm_path.read_bytes() == raw:
                return
            srm_path.write_bytes(raw)

    def get_memory_view(self, region: int) -> memoryview | None:
        if not self.game_loaded:
            return None
        size = self.lib.retro_get_memory_size(region)
        ptr = self.lib.retro_get_memory_data(region)
        if ptr and size > 0:
            arr_type = ctypes.c_uint8 * size
            return memoryview(arr_type.from_address(ptr))
        # Fallback to memory_maps published via RETRO_ENVIRONMENT_SET_MEMORY_MAPS (36)
        if region == RETRO_MEMORY_SYSTEM_RAM:
            for desc in getattr(self, "_memory_maps", ()):
                if desc.get("ptr") and desc.get("len", 0) >= 0x2000 and desc.get("start") in (0x7E0000, 0x000000, 0xFF0000, 0x02000000):
                    arr_type = ctypes.c_uint8 * desc["len"]
                    return memoryview(arr_type.from_address(desc["ptr"]))
        return None

    def read_wram(self) -> bytes:
        view = self.get_memory_view(RETRO_MEMORY_SYSTEM_RAM)
        return bytes(view) if view is not None else b""

    def write_wram(self, data: bytes) -> None:
        view = self.get_memory_view(RETRO_MEMORY_SYSTEM_RAM)
        if view is not None and data:
            bview = view.cast("B")
            n = min(len(bview), len(data))
            bview[:n] = data[:n]

    def close(self) -> None:
        self.unload_rom()
        if getattr(self, "_initialized", False):
            self.lib.retro_deinit()
            self._initialized = False
        if getattr(self, "lib", None) is not None:
            handle = self.lib._handle
            core_lower = self.core_name.lower()
            self.lib = None
            if not any(k in core_lower for k in ("pcee", "pcsx2", "lrps2", "parallel", "azahar", "citra")):
                try:
                    if sys.platform == "win32":
                        k32 = ctypes.windll.kernel32
                        k32.FreeLibrary.argtypes = [ctypes.c_void_p]
                        k32.FreeLibrary.restype = ctypes.c_int
                        while k32.FreeLibrary(handle):
                            pass
                    else:
                        libdl = ctypes.CDLL(None)
                        libdl.dlclose.argtypes = [ctypes.c_void_p]
                        libdl.dlclose.restype = ctypes.c_int
                        while libdl.dlclose(handle) == 0:
                            pass
                except Exception:
                    pass
