# SPDX-License-Identifier: MIT

from __future__ import annotations

import ctypes
import sys
import threading

IS_WIN = sys.platform == "win32"

import sdl2

from vyperdrive.libretro_core import (
    CB_VK_GET_SYNC_INDEX,
    CB_VK_GET_SYNC_INDEX_MASK,
    CB_VK_LOCK_QUEUE,
    CB_VK_SET_COMMAND_BUFFERS,
    CB_VK_SET_IMAGE,
    CB_VK_SET_SIGNAL_SEMAPHORE,
    CB_VK_UNLOCK_QUEUE,
    CB_VK_WAIT_SYNC_INDEX,
    RETRO_HW_RENDER_INTERFACE_VULKAN,
    RETRO_HW_RENDER_INTERFACE_VULKAN_VERSION,
    CB_VK_CREATE_INSTANCE_WRAPPER,
    CB_VK_CREATE_DEVICE_WRAPPER,
    RetroHWRenderContextNegotiationInterfaceVulkan,
    RetroHWRenderInterfaceVulkan,
)

# Vulkan constants
VK_SUCCESS = 0
VK_STRUCTURE_TYPE_APPLICATION_INFO = 0
VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO = 1
VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO = 2
VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO = 3
VK_STRUCTURE_TYPE_SUBMIT_INFO = 4
VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO = 5
VK_STRUCTURE_TYPE_FENCE_CREATE_INFO = 8
VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO = 9
VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO = 14
VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO = 15
VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO = 39
VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO = 40
VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO = 42
VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER = 45
VK_STRUCTURE_TYPE_EXPORT_MEMORY_ALLOCATE_INFO = 1000072002
VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_IMAGE_CREATE_INFO = 1000072001
VK_STRUCTURE_TYPE_MEMORY_GET_FD_INFO_KHR = 1000074002

VK_QUEUE_GRAPHICS_BIT = 0x00000001
VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT = 0x00000002
VK_COMMAND_BUFFER_LEVEL_PRIMARY = 0
VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT = 0x00000001

VK_IMAGE_TYPE_2D = 1
VK_FORMAT_B8G8R8A8_UNORM = 44
VK_FORMAT_R8G8B8A8_UNORM = 37
VK_IMAGE_TILING_OPTIMAL = 0
VK_IMAGE_USAGE_TRANSFER_SRC_BIT = 0x00000001
VK_IMAGE_USAGE_TRANSFER_DST_BIT = 0x00000002
VK_IMAGE_USAGE_SAMPLED_BIT = 0x00000004
VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT = 0x00000010
VK_SHARING_MODE_EXCLUSIVE = 0
VK_SAMPLE_COUNT_1_BIT = 1
VK_IMAGE_LAYOUT_UNDEFINED = 0
VK_IMAGE_LAYOUT_GENERAL = 1
VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL = 6
VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL = 7
VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL = 5
VK_IMAGE_ASPECT_COLOR_BIT = 0x00000001
VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT = 0x00000002
VK_MEMORY_PROPERTY_HOST_COHERENT_BIT = 0x00000004
GL_RGBA = 0x1908
GL_UNSIGNED_BYTE = 0x1401
GL_UNPACK_ROW_LENGTH = 0x0CF2

class VkImageSubresource(ctypes.Structure):
    _fields_ = [
        ("aspectMask", ctypes.c_uint32),
        ("mipLevel", ctypes.c_uint32),
        ("arrayLayer", ctypes.c_uint32),
    ]

class VkSubresourceLayout(ctypes.Structure):
    _fields_ = [
        ("offset", ctypes.c_uint64),
        ("size", ctypes.c_uint64),
        ("rowPitch", ctypes.c_uint64),
        ("arrayPitch", ctypes.c_uint64),
        ("depthPitch", ctypes.c_uint64),
    ]
VK_FILTER_NEAREST = 0
VK_FILTER_LINEAR = 1

VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT = 0x00000001
VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_FD_BIT = 0x00000001
VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT = 0x00000001
VK_PIPELINE_STAGE_TRANSFER_BIT = 0x00001000
VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT = 0x00002000
VK_ACCESS_TRANSFER_READ_BIT = 0x00000800
VK_ACCESS_TRANSFER_WRITE_BIT = 0x00001000

VK_IMAGE_TILING_OPTIMAL = 0
VK_IMAGE_TILING_LINEAR = 1


# OpenGL interop constants
GL_TEXTURE_2D = 0x0DE1
GL_RGBA8 = 0x8058
GL_HANDLE_TYPE_OPAQUE_FD_EXT = 0x9586
GL_TEXTURE_TILING_EXT = 0x9580
GL_OPTIMAL_TILING_EXT = 0x9584
GL_LINEAR_TILING_EXT = 0x9585
GL_TEXTURE_MIN_FILTER = 0x2801
GL_TEXTURE_MAG_FILTER = 0x2800
GL_LINEAR = 0x2601


class VkApplicationInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_int),
        ("pNext", ctypes.c_void_p),
        ("pApplicationName", ctypes.c_char_p),
        ("applicationVersion", ctypes.c_uint32),
        ("pEngineName", ctypes.c_char_p),
        ("engineVersion", ctypes.c_uint32),
        ("apiVersion", ctypes.c_uint32),
    ]


class VkInstanceCreateInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_int),
        ("pNext", ctypes.c_void_p),
        ("flags", ctypes.c_uint32),
        ("pApplicationInfo", ctypes.c_void_p),
        ("enabledLayerCount", ctypes.c_uint32),
        ("ppEnabledLayerNames", ctypes.POINTER(ctypes.c_char_p)),
        ("enabledExtensionCount", ctypes.c_uint32),
        ("ppEnabledExtensionNames", ctypes.POINTER(ctypes.c_char_p)),
    ]


class VkDeviceQueueCreateInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_int),
        ("pNext", ctypes.c_void_p),
        ("flags", ctypes.c_uint32),
        ("queueFamilyIndex", ctypes.c_uint32),
        ("queueCount", ctypes.c_uint32),
        ("pQueuePriorities", ctypes.POINTER(ctypes.c_float)),
    ]


class VkDeviceCreateInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_int),
        ("pNext", ctypes.c_void_p),
        ("flags", ctypes.c_uint32),
        ("queueCreateInfoCount", ctypes.c_uint32),
        ("pQueueCreateInfos", ctypes.POINTER(VkDeviceQueueCreateInfo)),
        ("enabledLayerCount", ctypes.c_uint32),
        ("ppEnabledLayerNames", ctypes.POINTER(ctypes.c_char_p)),
        ("enabledExtensionCount", ctypes.c_uint32),
        ("ppEnabledExtensionNames", ctypes.POINTER(ctypes.c_char_p)),
        ("pEnabledFeatures", ctypes.c_void_p),
    ]


class RetroVulkanContext(ctypes.Structure):
    """Output struct populated by retro_vulkan_context_negotiation_interface_v1::create_device."""

    _fields_ = [
        ("gpu", ctypes.c_void_p),
        ("device", ctypes.c_void_p),
        ("queue", ctypes.c_void_p),
        ("queue_family_index", ctypes.c_uint32),
        ("presentation_queue", ctypes.c_void_p),
        ("presentation_queue_family_index", ctypes.c_uint32),
    ]


class VkExternalMemoryImageCreateInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_int),
        ("pNext", ctypes.c_void_p),
        ("handleTypes", ctypes.c_uint32),
    ]


class VkExtent3D(ctypes.Structure):
    _fields_ = [("width", ctypes.c_uint32), ("height", ctypes.c_uint32), ("depth", ctypes.c_uint32)]


class VkImageCreateInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_int),
        ("pNext", ctypes.c_void_p),
        ("flags", ctypes.c_uint32),
        ("imageType", ctypes.c_int),
        ("format", ctypes.c_int),
        ("extent", VkExtent3D),
        ("mipLevels", ctypes.c_uint32),
        ("arrayLayers", ctypes.c_uint32),
        ("samples", ctypes.c_int),
        ("tiling", ctypes.c_int),
        ("usage", ctypes.c_uint32),
        ("sharingMode", ctypes.c_int),
        ("queueFamilyIndexCount", ctypes.c_uint32),
        ("pQueueFamilyIndices", ctypes.POINTER(ctypes.c_uint32)),
        ("initialLayout", ctypes.c_int),
    ]


class VkMemoryRequirements(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint64),
        ("alignment", ctypes.c_uint64),
        ("memoryTypeBits", ctypes.c_uint32),
    ]


class VkExportMemoryAllocateInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_int),
        ("pNext", ctypes.c_void_p),
        ("handleTypes", ctypes.c_uint32),
    ]


class VkMemoryAllocateInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_int),
        ("pNext", ctypes.c_void_p),
        ("allocationSize", ctypes.c_uint64),
        ("memoryTypeIndex", ctypes.c_uint32),
    ]


class VkMemoryGetFdInfoKHR(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_int),
        ("pNext", ctypes.c_void_p),
        ("memory", ctypes.c_uint64),
        ("handleType", ctypes.c_int),
    ]


class VkMemoryType(ctypes.Structure):
    _fields_ = [("propertyFlags", ctypes.c_uint32), ("heapIndex", ctypes.c_uint32)]


class VkPhysicalDeviceMemoryProperties(ctypes.Structure):
    _fields_ = [
        ("memoryTypeCount", ctypes.c_uint32),
        ("memoryTypes", VkMemoryType * 32),
        ("memoryHeapCount", ctypes.c_uint32),
        ("memoryHeaps", ctypes.c_uint64 * 32),
    ]


class VkCommandPoolCreateInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_int),
        ("pNext", ctypes.c_void_p),
        ("flags", ctypes.c_uint32),
        ("queueFamilyIndex", ctypes.c_uint32),
    ]


class VkCommandBufferAllocateInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_int),
        ("pNext", ctypes.c_void_p),
        ("commandPool", ctypes.c_void_p),
        ("level", ctypes.c_int),
        ("commandBufferCount", ctypes.c_uint32),
    ]


class VkCommandBufferBeginInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_int),
        ("pNext", ctypes.c_void_p),
        ("flags", ctypes.c_uint32),
        ("pInheritanceInfo", ctypes.c_void_p),
    ]


class VkSubmitInfo(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_int),
        ("pNext", ctypes.c_void_p),
        ("waitSemaphoreCount", ctypes.c_uint32),
        ("pWaitSemaphores", ctypes.POINTER(ctypes.c_uint64)),
        ("pWaitDstStageMask", ctypes.POINTER(ctypes.c_uint32)),
        ("commandBufferCount", ctypes.c_uint32),
        ("pCommandBuffers", ctypes.POINTER(ctypes.c_void_p)),
        ("signalSemaphoreCount", ctypes.c_uint32),
        ("pSignalSemaphores", ctypes.POINTER(ctypes.c_uint64)),
    ]


class VkFenceCreateInfo(ctypes.Structure):
    _fields_ = [("sType", ctypes.c_int), ("pNext", ctypes.c_void_p), ("flags", ctypes.c_uint32)]


class VkImageSubresourceRange(ctypes.Structure):
    _fields_ = [
        ("aspectMask", ctypes.c_uint32),
        ("baseMipLevel", ctypes.c_uint32),
        ("levelCount", ctypes.c_uint32),
        ("baseArrayLayer", ctypes.c_uint32),
        ("layerCount", ctypes.c_uint32),
    ]


class VkImageMemoryBarrier(ctypes.Structure):
    _fields_ = [
        ("sType", ctypes.c_int),
        ("pNext", ctypes.c_void_p),
        ("srcAccessMask", ctypes.c_uint32),
        ("dstAccessMask", ctypes.c_uint32),
        ("oldLayout", ctypes.c_int),
        ("newLayout", ctypes.c_int),
        ("srcQueueFamilyIndex", ctypes.c_uint32),
        ("dstQueueFamilyIndex", ctypes.c_uint32),
        ("image", ctypes.c_uint64),
        ("subresourceRange", VkImageSubresourceRange),
    ]


class VkImageSubresourceLayers(ctypes.Structure):
    _fields_ = [
        ("aspectMask", ctypes.c_uint32),
        ("mipLevel", ctypes.c_uint32),
        ("baseArrayLayer", ctypes.c_uint32),
        ("layerCount", ctypes.c_uint32),
    ]


class VkOffset3D(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32), ("z", ctypes.c_int32)]


class VkImageBlit(ctypes.Structure):
    _fields_ = [
        ("srcSubresource", VkImageSubresourceLayers),
        ("srcOffsets", VkOffset3D * 2),
        ("dstSubresource", VkImageSubresourceLayers),
        ("dstOffsets", VkOffset3D * 2),
    ]


def _gl_proc(name: bytes, restype, *argtypes):
    addr = sdl2.SDL_GL_GetProcAddress(name)
    if not addr:
        raise RuntimeError(f"Missing OpenGL interop function: {name.decode()}")
    return ctypes.CFUNCTYPE(restype, *argtypes)(addr)


def _merge_cstr_array(existing_ptr, existing_count: int, required: tuple[bytes, ...]):
    items: list[bytes] = []
    seen: set[bytes] = set()
    if existing_ptr and existing_count > 0:
        for i in range(existing_count):
            raw = existing_ptr[i]
            if raw and raw not in seen:
                items.append(raw)
                seen.add(raw)
    for req in required:
        if req not in seen:
            items.append(req)
            seen.add(req)
    if not items:
        return None, 0, []
    return (ctypes.c_char_p * len(items))(*items), len(items), items


class VulkanHWContext:
    """Zero-copy Vulkan-to-OpenGL interop host for libretro Vulkan cores."""

    NUM_SYNC_INDICES = 2

    def __init__(self, negotiation: RetroHWRenderContextNegotiationInterfaceVulkan | None = None):
        if IS_WIN:
            self.libvk = ctypes.WinDLL("vulkan-1.dll")
            k32 = ctypes.windll.kernel32
            k32.GetProcAddress.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            k32.GetProcAddress.restype = ctypes.c_void_p
            raw_inst_addr = k32.GetProcAddress(self.libvk._handle, b"vkGetInstanceProcAddr")
            raw_dev_addr = k32.GetProcAddress(self.libvk._handle, b"vkGetDeviceProcAddr")
        else:
            self.libvk = ctypes.CDLL("libvulkan.so.1")
            libdl = ctypes.CDLL(None)
            libdl.dlsym.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            libdl.dlsym.restype = ctypes.c_void_p
            raw_inst_addr = libdl.dlsym(self.libvk._handle, b"vkGetInstanceProcAddr")
            raw_dev_addr = libdl.dlsym(self.libvk._handle, b"vkGetDeviceProcAddr")
        self._raw_vkGetInstanceProcAddr = ctypes.c_void_p(raw_inst_addr)
        self._raw_vkGetDeviceProcAddr = ctypes.c_void_p(raw_dev_addr)

        self._vkGetInstanceProcAddr = ctypes.CFUNCTYPE(
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p
        )(raw_inst_addr)
        self._vkGetDeviceProcAddr = ctypes.CFUNCTYPE(
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p
        )(raw_dev_addr)

        self.instance = ctypes.c_void_p()
        self.gpu = ctypes.c_void_p()
        self.device = ctypes.c_void_p()
        self.queue = ctypes.c_void_p()
        self.queue_index = 0
        self.core_created_device = False
        self.negotiation = negotiation

        self._queue_lock = threading.Lock()
        self._sync_index = 0
        self._fences: list[int] = []
        self._cmd_pool = ctypes.c_void_p()
        self._blit_cmd_buf = ctypes.c_void_p()

        # Per-frame submission state from core
        self._pending_cmd_bufs: list[int] = []
        self._signal_sem: int = 0
        self._current_image_view: int = 0
        self._current_vk_image: int = 0
        self._current_image_layout: int = 0
        self._current_create_info_ptr: int = 0
        self._wait_sems: list[int] = []

        # Shared Vulkan <-> OpenGL texture state
        self.shared_width = 0
        self.shared_height = 0
        self.vk_shared_image = 0
        self.vk_shared_mem = 0
        self.gl_mem_obj = 0
        self.gl_tex = 0
        self._mapped_ptr: int = 0
        self._mapped_row_pixels: int = 0

        self._init_vulkan()
        self._init_gl_interop()
        self._build_interface()

    def _inst_fn(self, name: bytes, restype, *argtypes):
        ptr = self._vkGetInstanceProcAddr(self.instance, name)
        if not ptr:
            raise RuntimeError(f"Failed to load Vulkan instance proc: {name.decode()}")
        return ctypes.CFUNCTYPE(restype, *argtypes)(ptr)

    def _dev_fn(self, name: bytes, restype, *argtypes):
        ptr = self._vkGetDeviceProcAddr(self.device, name)
        if not ptr:
            raise RuntimeError(f"Failed to load Vulkan device proc: {name.decode()}")
        return ctypes.CFUNCTYPE(restype, *argtypes)(ptr)

    def _init_vulkan(self) -> None:
        vkCreateInstance = ctypes.CFUNCTYPE(
            ctypes.c_int,
            ctypes.POINTER(VkInstanceCreateInfo),
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )(self._vkGetInstanceProcAddr(None, b"vkCreateInstance"))

        default_app = VkApplicationInfo(
            sType=VK_STRUCTURE_TYPE_APPLICATION_INFO,
            pApplicationName=b"VyperDrive",
            applicationVersion=1,
            pEngineName=b"VyperDrive",
            engineVersion=1,
            apiVersion=(1 << 22) | (2 << 12),
        )
        app_info_ptr = None
        if self.negotiation and self.negotiation.get_application_info:
            app_info_ptr = self.negotiation.get_application_info()
        if not app_info_ptr:
            app_info_ptr = ctypes.addressof(default_app)

        req_inst_exts_tuple = () if IS_WIN else (b"VK_KHR_external_memory_capabilities", b"VK_KHR_external_semaphore_capabilities")
        if self.negotiation and self.negotiation.interface_version >= 2 and self.negotiation.create_instance:
            def _inst_wrapper(_opaque, ci_ptr):
                if not ci_ptr:
                    return None
                src = VkInstanceCreateInfo.from_address(ci_ptr)
                ext_arr, ext_cnt, _keep = _merge_cstr_array(src.ppEnabledExtensionNames, src.enabledExtensionCount, req_inst_exts_tuple)
                new_ci = VkInstanceCreateInfo(
                    sType=src.sType,
                    pNext=src.pNext,
                    flags=src.flags,
                    pApplicationInfo=src.pApplicationInfo,
                    enabledLayerCount=src.enabledLayerCount,
                    ppEnabledLayerNames=src.ppEnabledLayerNames,
                    enabledExtensionCount=ext_cnt,
                    ppEnabledExtensionNames=ext_arr,
                )
                out_inst = ctypes.c_void_p(0)
                r = vkCreateInstance(ctypes.byref(new_ci), None, ctypes.byref(out_inst))
                if r != VK_SUCCESS:
                    print(f"[VK] create_instance wrapper failed: {r}", flush=True)
                    return None
                return out_inst.value

            self._cb_inst_wrapper = CB_VK_CREATE_INSTANCE_WRAPPER(_inst_wrapper)
            cb_inst_wrapper = self._cb_inst_wrapper
            inst_val = self.negotiation.create_instance(self._raw_vkGetInstanceProcAddr, app_info_ptr, cb_inst_wrapper, None)
            if inst_val:
                self.instance = ctypes.c_void_p(inst_val)
            else:
                print("[VK] create_instance returned NULL, falling back to v1", flush=True)

        if not self.instance:
            if IS_WIN:
                inst_ci = VkInstanceCreateInfo(
                    sType=VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,
                    pApplicationInfo=app_info_ptr,
                    enabledExtensionCount=0,
                    ppEnabledExtensionNames=None,
                )
            else:
                inst_exts = (ctypes.c_char_p * 2)(
                    b"VK_KHR_external_memory_capabilities",
                    b"VK_KHR_external_semaphore_capabilities",
                )
                inst_ci = VkInstanceCreateInfo(
                    sType=VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,
                    pApplicationInfo=app_info_ptr,
                    enabledExtensionCount=2,
                    ppEnabledExtensionNames=inst_exts,
                )
            res = vkCreateInstance(ctypes.byref(inst_ci), None, ctypes.byref(self.instance))
            if res != VK_SUCCESS:
                raise RuntimeError(f"vkCreateInstance failed: {res}")

        vkEnumeratePhysicalDevices = self._inst_fn(
            b"vkEnumeratePhysicalDevices",
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_void_p),
        )
        count = ctypes.c_uint32(0)
        vkEnumeratePhysicalDevices(self.instance, ctypes.byref(count), None)
        if count.value == 0:
            raise RuntimeError("No Vulkan physical devices found")
        gpus = (ctypes.c_void_p * count.value)()
        vkEnumeratePhysicalDevices(self.instance, ctypes.byref(count), gpus)
        self.gpu = ctypes.c_void_p(gpus[0])

        req_dev_exts = (
            None
            if IS_WIN
            else (ctypes.c_char_p * 2)(
                b"VK_KHR_external_memory",
                b"VK_KHR_external_memory_fd",
            )
        )
        req_dev_ext_count = 0 if IS_WIN else 2

        req_dev_exts_tuple = () if IS_WIN else (b"VK_KHR_external_memory", b"VK_KHR_external_memory_fd")
        if self.negotiation and self.negotiation.interface_version >= 2 and self.negotiation.create_device2:
            ctx_out = RetroVulkanContext()
            def _dev_wrapper(gpu_arg, _opaque, ci_ptr):
                if not ci_ptr:
                    return None
                src = VkDeviceCreateInfo.from_address(ci_ptr)
                ext_arr, ext_cnt, _keep = _merge_cstr_array(src.ppEnabledExtensionNames, src.enabledExtensionCount, req_dev_exts_tuple)
                new_ci = VkDeviceCreateInfo(
                    sType=src.sType,
                    pNext=src.pNext,
                    flags=src.flags,
                    queueCreateInfoCount=src.queueCreateInfoCount,
                    pQueueCreateInfos=src.pQueueCreateInfos,
                    enabledLayerCount=src.enabledLayerCount,
                    ppEnabledLayerNames=src.ppEnabledLayerNames,
                    enabledExtensionCount=ext_cnt,
                    ppEnabledExtensionNames=ext_arr,
                    pEnabledFeatures=src.pEnabledFeatures,
                )
                out_dev = ctypes.c_void_p(0)
                vk_cd = self._inst_fn(
                    b"vkCreateDevice",
                    ctypes.c_int,
                    ctypes.c_void_p,
                    ctypes.POINTER(VkDeviceCreateInfo),
                    ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_void_p),
                )
                r = vk_cd(ctypes.c_void_p(gpu_arg), ctypes.byref(new_ci), None, ctypes.byref(out_dev))
                if r != VK_SUCCESS:
                    print(f"[VK] create_device2 wrapper failed: {r}", flush=True)
                    return None
                return out_dev.value

            self._cb_dev_wrapper = CB_VK_CREATE_DEVICE_WRAPPER(_dev_wrapper)
            cb_dev_wrapper = self._cb_dev_wrapper
            ok = self.negotiation.create_device2(
                ctypes.byref(ctx_out),
                self.instance,
                self.gpu,
                None,
                self._raw_vkGetInstanceProcAddr,
                cb_dev_wrapper,
                None,
            )
            if ok and ctx_out.device:
                self.gpu = ctypes.c_void_p(ctx_out.gpu) if ctx_out.gpu else self.gpu
                self.device = ctypes.c_void_p(ctx_out.device)
                self.queue = ctypes.c_void_p(ctx_out.queue)
                self.queue_index = int(ctx_out.queue_family_index)
                self.core_created_device = True
            else:
                print("[VK] create_device2 failed, falling back to v1", flush=True)

        if not self.device and self.negotiation and self.negotiation.create_device:
            ctx_out = RetroVulkanContext()
            ok = self.negotiation.create_device(
                ctypes.byref(ctx_out),
                self.instance,
                self.gpu,
                None,
                self._raw_vkGetInstanceProcAddr,
                req_dev_exts,
                req_dev_ext_count,
                None,
                0,
                None,
            )
            if ok and ctx_out.device:
                self.gpu = ctypes.c_void_p(ctx_out.gpu) if ctx_out.gpu else self.gpu
                self.device = ctypes.c_void_p(ctx_out.device)
                self.queue = ctypes.c_void_p(ctx_out.queue)
                self.queue_index = int(ctx_out.queue_family_index)
                self.core_created_device = True

        if not self.device:
            prio = (ctypes.c_float * 1)(1.0)
            q_ci = VkDeviceQueueCreateInfo(
                sType=VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,
                queueFamilyIndex=0,
                queueCount=1,
                pQueuePriorities=prio,
            )
            dev_ci = VkDeviceCreateInfo(
                sType=VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,
                queueCreateInfoCount=1,
                pQueueCreateInfos=ctypes.pointer(q_ci),
                enabledExtensionCount=req_dev_ext_count,
                ppEnabledExtensionNames=req_dev_exts,
            )
            vkCreateDevice = self._inst_fn(
                b"vkCreateDevice",
                ctypes.c_int,
                ctypes.c_void_p,
                ctypes.POINTER(VkDeviceCreateInfo),
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            )
            res = vkCreateDevice(self.gpu, ctypes.byref(dev_ci), None, ctypes.byref(self.device))
            if res != VK_SUCCESS:
                raise RuntimeError(f"vkCreateDevice failed: {res}")
            vkGetDeviceQueue = self._dev_fn(
                b"vkGetDeviceQueue",
                None,
                ctypes.c_void_p,
                ctypes.c_uint32,
                ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_void_p),
            )
            vkGetDeviceQueue(self.device, 0, 0, ctypes.byref(self.queue))
            self.queue_index = 0

        # Resolve device functions
        self._vkQueueSubmit = self._dev_fn(
            b"vkQueueSubmit",
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(VkSubmitInfo),
            ctypes.c_uint64,
        )
        self._vkQueueWaitIdle = self._dev_fn(b"vkQueueWaitIdle", ctypes.c_int, ctypes.c_void_p)
        self._vkDeviceWaitIdle = self._dev_fn(b"vkDeviceWaitIdle", ctypes.c_int, ctypes.c_void_p)
        self._vkCreateFence = self._dev_fn(
            b"vkCreateFence",
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(VkFenceCreateInfo),
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint64),
        )
        self._vkDestroyFence = self._dev_fn(
            b"vkDestroyFence", None, ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p
        )
        self._vkWaitForFences = self._dev_fn(
            b"vkWaitForFences",
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint64),
            ctypes.c_uint32,
            ctypes.c_uint64,
        )
        self._vkResetFences = self._dev_fn(
            b"vkResetFences",
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint64),
        )
        self._vkCreateImage = self._dev_fn(
            b"vkCreateImage",
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(VkImageCreateInfo),
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint64),
        )
        self._vkDestroyImage = self._dev_fn(
            b"vkDestroyImage", None, ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p
        )
        self._vkGetImageMemoryRequirements = self._dev_fn(
            b"vkGetImageMemoryRequirements",
            None,
            ctypes.c_void_p,
            ctypes.c_uint64,
            ctypes.POINTER(VkMemoryRequirements),
        )
        self._vkAllocateMemory = self._dev_fn(
            b"vkAllocateMemory",
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(VkMemoryAllocateInfo),
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint64),
        )
        self._vkFreeMemory = self._dev_fn(
            b"vkFreeMemory", None, ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p
        )
        self._vkBindImageMemory = self._dev_fn(
            b"vkBindImageMemory",
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint64,
            ctypes.c_uint64,
            ctypes.c_uint64,
        )
        if IS_WIN:
            self._vkGetMemoryFdKHR = None
            self._vkMapMemory = self._dev_fn(
                b"vkMapMemory", ctypes.c_int, ctypes.c_void_p,
                ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64,
                ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p),
            )
            self._vkUnmapMemory = self._dev_fn(
                b"vkUnmapMemory", None, ctypes.c_void_p, ctypes.c_uint64
            )
            self._vkGetImageSubresourceLayout = self._dev_fn(
                b"vkGetImageSubresourceLayout", None, ctypes.c_void_p,
                ctypes.c_uint64, ctypes.POINTER(VkImageSubresource),
                ctypes.POINTER(VkSubresourceLayout),
            )
        else:
            self._vkGetMemoryFdKHR = self._dev_fn(
                b"vkGetMemoryFdKHR", ctypes.c_int, ctypes.c_void_p,
                ctypes.POINTER(VkMemoryGetFdInfoKHR), ctypes.POINTER(ctypes.c_int),
            )
        self._vkCreateCommandPool = self._dev_fn(
            b"vkCreateCommandPool",
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(VkCommandPoolCreateInfo),
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        )
        self._vkDestroyCommandPool = self._dev_fn(
            b"vkDestroyCommandPool", None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
        )
        self._vkAllocateCommandBuffers = self._dev_fn(
            b"vkAllocateCommandBuffers",
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(VkCommandBufferAllocateInfo),
            ctypes.POINTER(ctypes.c_void_p),
        )
        self._vkBeginCommandBuffer = self._dev_fn(
            b"vkBeginCommandBuffer",
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(VkCommandBufferBeginInfo),
        )
        self._vkEndCommandBuffer = self._dev_fn(
            b"vkEndCommandBuffer", ctypes.c_int, ctypes.c_void_p
        )
        self._vkCmdPipelineBarrier = self._dev_fn(
            b"vkCmdPipelineBarrier",
            None,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(VkImageMemoryBarrier),
        )
        self._vkCmdBlitImage = self._dev_fn(
            b"vkCmdBlitImage",
            None,
            ctypes.c_void_p,
            ctypes.c_uint64,
            ctypes.c_int,
            ctypes.c_uint64,
            ctypes.c_int,
            ctypes.c_uint32,
            ctypes.POINTER(VkImageBlit),
            ctypes.c_int,
        )

        # Create sync fences + blit command buffer
        for _ in range(self.NUM_SYNC_INDICES):
            fence = ctypes.c_uint64(0)
            f_ci = VkFenceCreateInfo(sType=VK_STRUCTURE_TYPE_FENCE_CREATE_INFO, flags=1)
            self._vkCreateFence(self.device, ctypes.byref(f_ci), None, ctypes.byref(fence))
            self._fences.append(fence.value)

        pool_ci = VkCommandPoolCreateInfo(
            sType=VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
            flags=VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT,
            queueFamilyIndex=self.queue_index,
        )
        self._vkCreateCommandPool(
            self.device, ctypes.byref(pool_ci), None, ctypes.byref(self._cmd_pool)
        )
        alloc_ci = VkCommandBufferAllocateInfo(
            sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,
            commandPool=self._cmd_pool,
            level=VK_COMMAND_BUFFER_LEVEL_PRIMARY,
            commandBufferCount=1,
        )
        self._vkAllocateCommandBuffers(
            self.device, ctypes.byref(alloc_ci), ctypes.byref(self._blit_cmd_buf)
        )

    def _init_gl_interop(self) -> None:
        if IS_WIN:
            self._glTexImage2D = _gl_proc(
                b"glTexImage2D", None, ctypes.c_uint, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
                ctypes.c_uint, ctypes.c_void_p,
            )
            self._glTexSubImage2D = _gl_proc(
                b"glTexSubImage2D", None, ctypes.c_uint, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
                ctypes.c_uint, ctypes.c_void_p,
            )
            self._glPixelStorei = _gl_proc(b"glPixelStorei", None, ctypes.c_uint, ctypes.c_int)
            self._glGenTextures = _gl_proc(b"glGenTextures", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint))
            self._glDeleteTextures = _gl_proc(b"glDeleteTextures", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint))
            self._glBindTexture = _gl_proc(b"glBindTexture", None, ctypes.c_uint, ctypes.c_uint)
            self._glTexParameteri = _gl_proc(b"glTexParameteri", None, ctypes.c_uint, ctypes.c_uint, ctypes.c_int)
            self._glFinish = _gl_proc(b"glFinish", None)
            return
        self._glCreateMemoryObjectsEXT = _gl_proc(
            b"glCreateMemoryObjectsEXT", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
        )
        self._glDeleteMemoryObjectsEXT = _gl_proc(
            b"glDeleteMemoryObjectsEXT", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
        )
        self._glImportMemoryFdEXT = _gl_proc(
            b"glImportMemoryFdEXT",
            None,
            ctypes.c_uint,
            ctypes.c_uint64,
            ctypes.c_uint,
            ctypes.c_int,
        )
        self._glTexStorageMem2DEXT = _gl_proc(
            b"glTexStorageMem2DEXT",
            None,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_uint64,
        )
        self._glGenTextures = _gl_proc(
            b"glGenTextures", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
        )
        self._glDeleteTextures = _gl_proc(
            b"glDeleteTextures", None, ctypes.c_int, ctypes.POINTER(ctypes.c_uint)
        )
        self._glBindTexture = _gl_proc(b"glBindTexture", None, ctypes.c_uint, ctypes.c_uint)
        self._glTexParameteri = _gl_proc(
            b"glTexParameteri", None, ctypes.c_uint, ctypes.c_uint, ctypes.c_int
        )
        self._glFinish = _gl_proc(b"glFinish", None)

    def _find_mem_type(self, type_bits: int, props: int) -> int:
        vkGetPhysicalDeviceMemoryProperties = self._inst_fn(
            b"vkGetPhysicalDeviceMemoryProperties",
            None,
            ctypes.c_void_p,
            ctypes.POINTER(VkPhysicalDeviceMemoryProperties),
        )
        mem_props = VkPhysicalDeviceMemoryProperties()
        vkGetPhysicalDeviceMemoryProperties(self.gpu, ctypes.byref(mem_props))
        for i in range(mem_props.memoryTypeCount):
            if (type_bits & (1 << i)) and (mem_props.memoryTypes[i].propertyFlags & props) == props:
                return i
        raise RuntimeError("No matching Vulkan memory type found")

    def _ensure_shared_texture(self, width: int, height: int) -> None:
        if width == self.shared_width and height == self.shared_height and self.gl_tex:
            return
        self._destroy_shared_texture()

        if IS_WIN:
            img_ci = VkImageCreateInfo(
                sType=VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,
                imageType=VK_IMAGE_TYPE_2D,
                format=VK_FORMAT_R8G8B8A8_UNORM,
                extent=VkExtent3D(width, height, 1),
                mipLevels=1,
                arrayLayers=1,
                samples=VK_SAMPLE_COUNT_1_BIT,
                tiling=VK_IMAGE_TILING_LINEAR,
                usage=VK_IMAGE_USAGE_TRANSFER_DST_BIT,
                sharingMode=VK_SHARING_MODE_EXCLUSIVE,
                initialLayout=VK_IMAGE_LAYOUT_UNDEFINED,
            )
            vk_img = ctypes.c_uint64(0)
            res = self._vkCreateImage(self.device, ctypes.byref(img_ci), None, ctypes.byref(vk_img))
            if res != VK_SUCCESS:
                raise RuntimeError(f"vkCreateImage (win32 staging) failed: {res}")
            self.vk_shared_image = vk_img.value

            mem_req = VkMemoryRequirements()
            self._vkGetImageMemoryRequirements(self.device, self.vk_shared_image, ctypes.byref(mem_req))

            alloc_info = VkMemoryAllocateInfo(
                sType=VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
                allocationSize=mem_req.size,
                memoryTypeIndex=self._find_mem_type(
                    mem_req.memoryTypeBits,
                    VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT,
                ),
            )
            vk_mem = ctypes.c_uint64(0)
            res = self._vkAllocateMemory(self.device, ctypes.byref(alloc_info), None, ctypes.byref(vk_mem))
            if res != VK_SUCCESS:
                raise RuntimeError(f"vkAllocateMemory (win32 staging) failed: {res}")
            self.vk_shared_mem = vk_mem.value
            self._vkBindImageMemory(self.device, self.vk_shared_image, self.vk_shared_mem, 0)

            subres = VkImageSubresource(aspectMask=VK_IMAGE_ASPECT_COLOR_BIT, mipLevel=0, arrayLayer=0)
            layout = VkSubresourceLayout()
            self._vkGetImageSubresourceLayout(
                self.device, self.vk_shared_image, ctypes.byref(subres), ctypes.byref(layout)
            )
            self._mapped_row_pixels = max(width, int(layout.rowPitch // 4))

            mapped = ctypes.c_void_p()
            res = self._vkMapMemory(self.device, self.vk_shared_mem, 0, mem_req.size, 0, ctypes.byref(mapped))
            if res != VK_SUCCESS or not mapped.value:
                raise RuntimeError(f"vkMapMemory (win32 staging) failed: {res}")
            self._mapped_ptr = int(mapped.value) + int(layout.offset)

            tex = ctypes.c_uint(0)
            self._glGenTextures(1, ctypes.byref(tex))
            self.gl_tex = tex.value
            self._glBindTexture(GL_TEXTURE_2D, self.gl_tex)
            self._glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
            self._glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
            self._glTexImage2D(
                GL_TEXTURE_2D, 0, GL_RGBA8, width, height, 0, GL_RGBA, GL_UNSIGNED_BYTE, None
            )
            self._glBindTexture(GL_TEXTURE_2D, 0)

            self.shared_width = width
            self.shared_height = height
            return

        ext_img_ci = VkExternalMemoryImageCreateInfo(
            sType=VK_STRUCTURE_TYPE_EXTERNAL_MEMORY_IMAGE_CREATE_INFO,
            handleTypes=VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_FD_BIT,
        )
        img_ci = VkImageCreateInfo(
            sType=VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,
            pNext=ctypes.addressof(ext_img_ci),
            imageType=VK_IMAGE_TYPE_2D,
            format=VK_FORMAT_R8G8B8A8_UNORM,
            extent=VkExtent3D(width, height, 1),
            mipLevels=1,
            arrayLayers=1,
            samples=VK_SAMPLE_COUNT_1_BIT,
            tiling=VK_IMAGE_TILING_LINEAR,
            usage=VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_SAMPLED_BIT,
            sharingMode=VK_SHARING_MODE_EXCLUSIVE,
            initialLayout=VK_IMAGE_LAYOUT_UNDEFINED,
        )
        vk_img = ctypes.c_uint64(0)
        res = self._vkCreateImage(self.device, ctypes.byref(img_ci), None, ctypes.byref(vk_img))
        if res != VK_SUCCESS:
            raise RuntimeError(f"vkCreateImage (shared) failed: {res}")
        self.vk_shared_image = vk_img.value

        mem_req = VkMemoryRequirements()
        self._vkGetImageMemoryRequirements(self.device, self.vk_shared_image, ctypes.byref(mem_req))

        export_info = VkExportMemoryAllocateInfo(
            sType=VK_STRUCTURE_TYPE_EXPORT_MEMORY_ALLOCATE_INFO,
            handleTypes=VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_FD_BIT,
        )
        alloc_info = VkMemoryAllocateInfo(
            sType=VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
            pNext=ctypes.addressof(export_info),
            allocationSize=mem_req.size,
            memoryTypeIndex=self._find_mem_type(
                mem_req.memoryTypeBits, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT
            ),
        )
        vk_mem = ctypes.c_uint64(0)
        res = self._vkAllocateMemory(
            self.device, ctypes.byref(alloc_info), None, ctypes.byref(vk_mem)
        )
        if res != VK_SUCCESS:
            raise RuntimeError(f"vkAllocateMemory (shared) failed: {res}")
        self.vk_shared_mem = vk_mem.value
        self._vkBindImageMemory(self.device, self.vk_shared_image, self.vk_shared_mem, 0)

        fd_info = VkMemoryGetFdInfoKHR(
            sType=VK_STRUCTURE_TYPE_MEMORY_GET_FD_INFO_KHR,
            memory=self.vk_shared_mem,
            handleType=VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_FD_BIT,
        )
        fd = ctypes.c_int(-1)
        res = self._vkGetMemoryFdKHR(self.device, ctypes.byref(fd_info), ctypes.byref(fd))
        if res != VK_SUCCESS or fd.value < 0:
            raise RuntimeError(f"vkGetMemoryFdKHR failed: {res}")

        mem_obj = ctypes.c_uint(0)
        self._glCreateMemoryObjectsEXT(1, ctypes.byref(mem_obj))
        self.gl_mem_obj = mem_obj.value
        self._glImportMemoryFdEXT(
            self.gl_mem_obj, mem_req.size, GL_HANDLE_TYPE_OPAQUE_FD_EXT, fd.value
        )

        tex = ctypes.c_uint(0)
        self._glGenTextures(1, ctypes.byref(tex))
        self.gl_tex = tex.value
        self._glBindTexture(GL_TEXTURE_2D, self.gl_tex)
        self._glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_TILING_EXT, GL_LINEAR_TILING_EXT)
        self._glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
        self._glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        self._glTexStorageMem2DEXT(GL_TEXTURE_2D, 1, GL_RGBA8, width, height, self.gl_mem_obj, 0)
        self._glBindTexture(GL_TEXTURE_2D, 0)

        self.shared_width = width
        self.shared_height = height

    def _destroy_shared_texture(self) -> None:
        if self.gl_tex:
            t = ctypes.c_uint(self.gl_tex)
            self._glDeleteTextures(1, ctypes.byref(t))
            self.gl_tex = 0
        if self.gl_mem_obj:
            m = ctypes.c_uint(self.gl_mem_obj)
            self._glDeleteMemoryObjectsEXT(1, ctypes.byref(m))
            self.gl_mem_obj = 0
        if self.vk_shared_image:
            self._vkDestroyImage(self.device, self.vk_shared_image, None)
            self.vk_shared_image = 0
        if self._mapped_ptr and self.vk_shared_mem:
            self._vkUnmapMemory(self.device, self.vk_shared_mem)
            self._mapped_ptr = 0
            self._mapped_row_pixels = 0
        if self.vk_shared_mem:
            self._vkFreeMemory(self.device, self.vk_shared_mem, None)
            self.vk_shared_mem = 0
        self.shared_width = 0
        self.shared_height = 0

    # --- Libretro Vulkan Interface Callbacks ---
    def _cb_set_image(self, handle, image_ptr, num_semaphores, semaphores_ptr, src_queue_family):
        try:
            if image_ptr:
                img = image_ptr.contents
                self._current_image_view = int(img.image_view or 0)
                self._current_image_layout = int(img.image_layout or 0)
                self._current_vk_image = int(img.image or 0)
            else:
                self._current_image_view = 0
                self._current_vk_image = 0
            self._wait_sems = (
                [int(semaphores_ptr[i]) for i in range(num_semaphores) if semaphores_ptr[i]]
                if (semaphores_ptr and num_semaphores > 0)
                else []
            )
        except Exception as exc:
            print(f"[VK] set_image error: {exc}", flush=True)

    def _cb_get_sync_index(self, handle) -> int:
        return int(self._sync_index)

    def _cb_get_sync_index_mask(self, handle) -> int:
        return (1 << self.NUM_SYNC_INDICES) - 1

    def _cb_set_command_buffers(self, handle, num_cmd, cmd_bufs_ptr):
        try:
            if cmd_bufs_ptr and num_cmd > 0:
                for i in range(num_cmd):
                    cb = cmd_bufs_ptr[i]
                    if cb:
                        self._pending_cmd_bufs.append(int(cb))
        except Exception as exc:
            print(f"[VK] set_command_buffers error: {exc}", flush=True)

    def _cb_wait_sync_index(self, handle):
        try:
            if not self.device or not self._fences:
                return
            fence = ctypes.c_uint64(self._fences[self._sync_index])
            res = self._vkWaitForFences(self.device, 1, ctypes.byref(fence), 1, 2000000000)
            if res != VK_SUCCESS:
                print(f"[VK] wait_sync_index timeout/err: {res}", flush=True)
            self._vkResetFences(self.device, 1, ctypes.byref(fence))
        except Exception as exc:
            print(f"[VK] wait_sync_index error: {exc}", flush=True)

    def _cb_lock_queue(self, handle):
        self._queue_lock.acquire()

    def _cb_unlock_queue(self, handle):
        if self._queue_lock.locked():
            self._queue_lock.release()

    def _cb_set_signal_semaphore(self, handle, semaphore: int):
        self._signal_sem = int(semaphore or 0)

    def _build_interface(self) -> None:
        self._fn_set_image = CB_VK_SET_IMAGE(self._cb_set_image)
        self._fn_get_sync_index = CB_VK_GET_SYNC_INDEX(self._cb_get_sync_index)
        self._fn_get_sync_index_mask = CB_VK_GET_SYNC_INDEX_MASK(self._cb_get_sync_index_mask)
        self._fn_set_command_buffers = CB_VK_SET_COMMAND_BUFFERS(self._cb_set_command_buffers)
        self._fn_wait_sync_index = CB_VK_WAIT_SYNC_INDEX(self._cb_wait_sync_index)
        self._fn_lock_queue = CB_VK_LOCK_QUEUE(self._cb_lock_queue)
        self._fn_unlock_queue = CB_VK_UNLOCK_QUEUE(self._cb_unlock_queue)
        self._fn_set_signal_semaphore = CB_VK_SET_SIGNAL_SEMAPHORE(self._cb_set_signal_semaphore)

        self.interface = RetroHWRenderInterfaceVulkan(
            interface_type=RETRO_HW_RENDER_INTERFACE_VULKAN,
            interface_version=RETRO_HW_RENDER_INTERFACE_VULKAN_VERSION,
            handle=None,
            instance=self.instance,
            gpu=self.gpu,
            device=self.device,
            get_device_proc_addr=self._raw_vkGetDeviceProcAddr,
            get_instance_proc_addr=self._raw_vkGetInstanceProcAddr,
            queue=self.queue,
            queue_index=self.queue_index,
            set_image=self._fn_set_image,
            get_sync_index=self._fn_get_sync_index,
            get_sync_index_mask=self._fn_get_sync_index_mask,
            set_command_buffers=self._fn_set_command_buffers,
            wait_sync_index=self._fn_wait_sync_index,
            lock_queue=self._fn_lock_queue,
            unlock_queue=self._fn_unlock_queue,
            set_signal_semaphore=self._fn_set_signal_semaphore,
        )

    def submit_and_blit_to_gl_tex(self, width: int, height: int) -> int:
        """Submits core command buffers, blits core's VkImage to our shared GL texture, and returns gl_tex."""
        if width <= 0 or height <= 0:
            return self.gl_tex
        self._ensure_shared_texture(width, height)

        # Extract core's VkImage handle from VkImageViewCreateInfo passed in RetroVulkanImage.create_info
        src_vk_image = self._current_vk_image

        with self._queue_lock:
            if self._pending_cmd_bufs:
                n_cmd = len(self._pending_cmd_bufs)
                cmd_arr = (ctypes.c_void_p * n_cmd)(*self._pending_cmd_bufs)
                n_wait = len(self._wait_sems)
                wait_arr = (ctypes.c_uint64 * n_wait)(*self._wait_sems) if n_wait else None
                stage_arr = (
                    (ctypes.c_uint32 * n_wait)(*([VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT] * n_wait))
                    if n_wait
                    else None
                )
                sig_arr = (ctypes.c_uint64 * 1)(self._signal_sem) if self._signal_sem else None

                sub = VkSubmitInfo(
                    sType=VK_STRUCTURE_TYPE_SUBMIT_INFO,
                    waitSemaphoreCount=n_wait,
                    pWaitSemaphores=wait_arr,
                    pWaitDstStageMask=stage_arr,
                    commandBufferCount=n_cmd,
                    pCommandBuffers=cmd_arr,
                    signalSemaphoreCount=1 if self._signal_sem else 0,
                    pSignalSemaphores=sig_arr,
                )
                self._vkQueueSubmit(self.queue, 1, ctypes.byref(sub), 0)
                self._pending_cmd_bufs.clear()
                self._wait_sems.clear()
                self._signal_sem = 0

            if src_vk_image:
                begin_info = VkCommandBufferBeginInfo(
                    sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
                    flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT,
                )
                self._vkBeginCommandBuffer(self._blit_cmd_buf, ctypes.byref(begin_info))

                sub_range = VkImageSubresourceRange(VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1)
                barriers = (VkImageMemoryBarrier * 2)(
                    VkImageMemoryBarrier(
                        sType=VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
                        srcAccessMask=0,
                        dstAccessMask=VK_ACCESS_TRANSFER_READ_BIT,
                        oldLayout=self._current_image_layout,
                        newLayout=VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                        srcQueueFamilyIndex=0xFFFFFFFF,
                        dstQueueFamilyIndex=0xFFFFFFFF,
                        image=src_vk_image,
                        subresourceRange=sub_range,
                    ),
                    VkImageMemoryBarrier(
                        sType=VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
                        srcAccessMask=0,
                        dstAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT,
                        oldLayout=VK_IMAGE_LAYOUT_UNDEFINED,
                        newLayout=VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                        srcQueueFamilyIndex=0xFFFFFFFF,
                        dstQueueFamilyIndex=0xFFFFFFFF,
                        image=self.vk_shared_image,
                        subresourceRange=sub_range,
                    ),
                )
                self._vkCmdPipelineBarrier(
                    self._blit_cmd_buf,
                    VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT,
                    VK_PIPELINE_STAGE_TRANSFER_BIT,
                    0,
                    0,
                    None,
                    0,
                    None,
                    2,
                    barriers,
                )

                layers = VkImageSubresourceLayers(VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1)
                region = VkImageBlit(
                    srcSubresource=layers,
                    srcOffsets=(VkOffset3D * 2)(VkOffset3D(0, 0, 0), VkOffset3D(width, height, 1)),
                    dstSubresource=layers,
                    dstOffsets=(VkOffset3D * 2)(VkOffset3D(0, 0, 0), VkOffset3D(width, height, 1)),
                )
                self._vkCmdBlitImage(
                    self._blit_cmd_buf,
                    src_vk_image,
                    VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                    self.vk_shared_image,
                    VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                    1,
                    ctypes.byref(region),
                    VK_FILTER_NEAREST,
                )

                restore_barriers = (VkImageMemoryBarrier * 2)(
                    VkImageMemoryBarrier(
                        sType=VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
                        srcAccessMask=VK_ACCESS_TRANSFER_READ_BIT,
                        dstAccessMask=0,
                        oldLayout=VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                        newLayout=self._current_image_layout,
                        srcQueueFamilyIndex=0xFFFFFFFF,
                        dstQueueFamilyIndex=0xFFFFFFFF,
                        image=src_vk_image,
                        subresourceRange=sub_range,
                    ),
                    VkImageMemoryBarrier(
                        sType=VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
                        srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT,
                        dstAccessMask=0,
                        oldLayout=VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                        newLayout=VK_IMAGE_LAYOUT_GENERAL,
                        srcQueueFamilyIndex=0xFFFFFFFF,
                        dstQueueFamilyIndex=0xFFFFFFFF,
                        image=self.vk_shared_image,
                        subresourceRange=sub_range,
                    ),
                )
                self._vkCmdPipelineBarrier(
                    self._blit_cmd_buf,
                    VK_PIPELINE_STAGE_TRANSFER_BIT,
                    VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT,
                    0,
                    0,
                    None,
                    0,
                    None,
                    2,
                    restore_barriers,
                )
                self._vkEndCommandBuffer(self._blit_cmd_buf)

                cmd_ptr = ctypes.c_void_p(self._blit_cmd_buf.value)
                blit_sub = VkSubmitInfo(
                    sType=VK_STRUCTURE_TYPE_SUBMIT_INFO,
                    commandBufferCount=1,
                    pCommandBuffers=ctypes.pointer(cmd_ptr),
                )
                fence = ctypes.c_uint64(self._fences[self._sync_index])
                self._vkQueueSubmit(self.queue, 1, ctypes.byref(blit_sub), fence.value)
                self._vkWaitForFences(self.device, 1, ctypes.byref(fence), 1, 0xFFFFFFFFFFFFFFFF)
            else:
                fence = ctypes.c_uint64(self._fences[self._sync_index])
                empty_sub = VkSubmitInfo(sType=VK_STRUCTURE_TYPE_SUBMIT_INFO)
                self._vkQueueSubmit(self.queue, 1, ctypes.byref(empty_sub), fence.value)
                if IS_WIN and self._mapped_ptr and self.gl_tex:
                    self._glBindTexture(GL_TEXTURE_2D, self.gl_tex)
                    self._glPixelStorei(GL_UNPACK_ROW_LENGTH, self._mapped_row_pixels)
                    self._glTexSubImage2D(
                        GL_TEXTURE_2D, 0, 0, 0, width, height,
                        GL_RGBA, GL_UNSIGNED_BYTE, ctypes.c_void_p(self._mapped_ptr),
                    )
                    self._glPixelStorei(GL_UNPACK_ROW_LENGTH, 0)
                    self._glBindTexture(GL_TEXTURE_2D, 0)

        self._sync_index = (self._sync_index + 1) % self.NUM_SYNC_INDICES
        return self.gl_tex

    def destroy(self) -> None:
        if self.device:
            self._vkDeviceWaitIdle(self.device)
        self._destroy_shared_texture()
        for f in self._fences:
            if f:
                self._vkDestroyFence(self.device, f, None)
        self._fences.clear()
        if self._cmd_pool:
            self._vkDestroyCommandPool(self.device, self._cmd_pool, None)
            self._cmd_pool = ctypes.c_void_p()
        if self.core_created_device and self.negotiation and self.negotiation.destroy_device:
            self.negotiation.destroy_device()
        elif self.device:
            vkDestroyDevice = self._dev_fn(
                b"vkDestroyDevice", None, ctypes.c_void_p, ctypes.c_void_p
            )
            vkDestroyDevice(self.device, None)
        self.device = ctypes.c_void_p()
        if self.instance:
            vkDestroyInstance = self._inst_fn(
                b"vkDestroyInstance", None, ctypes.c_void_p, ctypes.c_void_p
            )
            vkDestroyInstance(self.instance, None)
            self.instance = ctypes.c_void_p()
