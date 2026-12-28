// SPDX-License-Identifier: MIT
// Copyright (c) 2026 InZane84

#include "vyper_core.h"

#include "pcsx2/Achievements.h"
#include "pcsx2/Config.h"
#include "pcsx2/GS/GS.h"
#include "pcsx2/GS/Renderers/Common/GSDevice.h"
#include "pcsx2/GS/Renderers/Common/GSTexture.h"
#include "pcsx2/Host.h"
#include "pcsx2/ImGui/FullscreenUI.h"
#include "pcsx2/ImGui/ImGuiManager.h"
#include "pcsx2/Input/InputManager.h"
#include "pcsx2/Memory.h"
#include "pcsx2/MTGS.h"
#include <deque>
#include "pcsx2/SIO/Pad/Pad.h"
#include "pcsx2/VMManager.h"
#include "common/Error.h"
#include "common/Console.h"
#include "common/CrashHandler.h"
#include "common/MemorySettingsInterface.h"
#include "common/ProgressCallback.h"
#include "common/WindowInfo.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <cstring>
#include <memory>
#include <condition_variable>
#include <mutex>
#include <thread>
#include <string>
#include <filesystem>
#include <fstream>
#include <future>
#include <vector>

static VyperHostCallbacks g_cbs{};
static VyperInitConfig g_cfg{};
static std::string g_system_dir;
static std::string g_save_dir;
static MemorySettingsInterface g_base_settings;
static MemorySettingsInterface g_secrets_settings;
static std::atomic<bool> g_running{false};
static std::atomic<float> g_display_aspect{4.0f / 3.0f};
static std::thread g_cpu_thread;
static std::mutex g_frame_mtx;
static std::condition_variable g_frame_cv;
static uint64_t g_frame_seq = 0;
static std::vector<u32> g_frame_staging;
static std::array<int, 24> g_ds2_binds{};

static const VyperOptionDesc g_options[] = {
    // Emulation
    {"pcsx2_nominal_speed", "Normal Speed", "Emulation::Speed Control", "100% [60 FPS (NTSC) / 50 FPS (PAL)]", "50%|75%|100% [60 FPS (NTSC) / 50 FPS (PAL)]|125%|150%|200%", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_turbo_speed", "Fast-Forward Speed", "Emulation::Speed Control", "200% [120 FPS (NTSC) / 100 FPS (PAL)]", "150%|200% [120 FPS (NTSC) / 100 FPS (PAL)]|300%|400%|Unlimited", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_slomo_speed", "Slow-Motion Speed", "Emulation::Speed Control", "50% [30 FPS (NTSC) / 25 FPS (PAL)]", "25%|50% [30 FPS (NTSC) / 25 FPS (PAL)]|75%", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_ee_rate", "EE Cycle Rate", "Emulation::System Settings", "100% (Normal Speed)", "50% (-3)|60% (-2)|75% (-1)|100% (Normal Speed)|130% (+1)|180% (+2)|300% (+3)", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_ee_skip", "EE Cycle Skipping", "Emulation::System Settings", "Disabled", "Disabled|Mild|Moderate|Maximum", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_fast_boot", "Fast Boot (Skip BIOS Intro)", "Emulation::System Settings", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_mtvu", "Enable Multithreaded VU1 (MTVU)", "Emulation::System Settings", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_thread_pinning", "Enable Thread Pinning", "Emulation::System Settings", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_cheats", "Enable Cheats", "Emulation::System Settings", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_hostfs", "Enable Host Filesystem", "Emulation::System Settings", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_fast_cdvd", "Enable Fast CDVD", "Emulation::System Settings", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_cdvd_precache", "Enable CDVD Precaching", "Emulation::System Settings", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_vsync_queue", "Maximum Frame Latency", "Emulation::Frame Pacing / Latency Control", "2 Frames", "0 (Optimal Frame Pacing)|1 Frame|2 Frames|3 Frames|4 Frames", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_vsync", "Vertical Sync (VSync)", "Emulation::Frame Pacing / Latency Control", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_sync_refresh", "Sync to Host Refresh Rate", "Emulation::Frame Pacing / Latency Control", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_use_vsync_timing", "Use Host VSync Timing", "Emulation::Frame Pacing / Latency Control", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_skip_dup", "Skip Presenting Duplicate Frames", "Emulation::Frame Pacing / Latency Control", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_adv_frame_disp", "Advanced Frame Display", "Emulation::Frame Pacing / Latency Control", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},

    // Graphics (top header + sub-tabs)
    {"pcsx2_renderer", "Graphics API", "Graphics", "OpenGL", "OpenGL|Vulkan|Software|Auto", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_aspect", "Aspect Ratio", "Graphics|Display", "Auto 4:3/3:2", "Stretch|Auto 4:3/3:2|4:3|16:9|10:7", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_fmv_aspect", "FMV Aspect Ratio Override", "Graphics|Display", "Off", "Off|Auto 4:3/3:2|4:3|16:9|10:7", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_deinterlace", "Deinterlacing", "Graphics|Display", "Automatic", "Automatic|None|Weave tff|Weave bff|Bob tff|Bob bff|Blend tff|Blend bff|Adaptive tff|Adaptive bff", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_linear_present", "Bilinear Filtering", "Graphics|Display", "Bilinear (Smooth)", "None|Bilinear (Smooth)|Bilinear (Sharp)", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_stretch_y", "Vertical Stretch (%)", "Graphics|Display", "100", "80|90|95|100|105|110|120", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_crop_left", "Crop Left (px)", "Graphics|Display::Crop", "0", "0|2|4|8|16|24|32", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_crop_top", "Crop Top (px)", "Graphics|Display::Crop", "0", "0|2|4|8|16|24|32", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_crop_right", "Crop Right (px)", "Graphics|Display::Crop", "0", "0|2|4|8|16|24|32", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_crop_bottom", "Crop Bottom (px)", "Graphics|Display::Crop", "0", "0|2|4|8|16|24|32", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_widescreen", "Apply Widescreen Patches", "Graphics|Display", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_no_interlace", "Apply No-Interlacing Patches", "Graphics|Display", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_antiblur", "Anti-Blur", "Graphics|Display", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_integer_scaling", "Integer Scaling", "Graphics|Display", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_screen_offsets", "Screen Offsets", "Graphics|Display", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_disable_interlace_offset", "Disable Interlace Offset", "Graphics|Display", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_overscan", "Show Overscan", "Graphics|Display", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},

    {"pcsx2_upscale", "Internal Resolution", "Graphics|Rendering", "2", "1|2|3|4|5|6|8", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_bilinear", "Texture Filtering", "Graphics|Rendering", "Bilinear (PS2)", "Nearest|Bilinear (Forced)|Bilinear (PS2)|Bilinear (Forced excluding sprite)", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_trilinear", "Trilinear Filtering", "Graphics|Rendering", "Automatic", "Automatic|Off|PS2|Forced", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_aniso", "Anisotropic Filtering", "Graphics|Rendering", "4", "1|2|4|8|16", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_dithering", "Dithering", "Graphics|Rendering", "Unscaled", "Off|Unscaled|Scaled", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_blending", "Blending Accuracy", "Graphics|Rendering", "Basic", "Minimum|Basic|Medium|High|Full|Maximum", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_mipmap", "Mipmapping", "Graphics|Rendering", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_accurate_alpha", "Accurate Alpha Test", "Graphics|Rendering", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_aa1", "AA1", "Graphics|Rendering", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_rov", "Rasterizer Ordered View (ROV)", "Graphics|Rendering", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_sw_threads", "Software Rendering Threads", "Graphics|Rendering::Software Renderer", "3", "0|1|2|3|4|6|8", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_sw_autoflush", "Software Auto Flush", "Graphics|Rendering::Software Renderer", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},

    {"pcsx2_tex_load", "Load Textures", "Graphics|Texture Replacement::Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_tex_async", "Asynchronous Texture Loading", "Graphics|Texture Replacement::Options", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_tex_precache", "Precache Textures", "Graphics|Texture Replacement::Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_tex_dump", "Dump Textures", "Graphics|Texture Replacement::Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_tex_dump_mip", "Dump Mipmaps", "Graphics|Texture Replacement::Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_tex_dump_fmv", "Dump FMV Textures", "Graphics|Texture Replacement::Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},

    {"pcsx2_tex_preload", "Texture Preloading", "Graphics|Advanced::Advanced Options", "Full", "Off|Partial|Full", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_hw_download", "GS Download Mode", "Graphics|Advanced::Advanced Options", "Accurate", "Accurate|Accurate (Force Full)|Disable Readbacks|Unsynchronized|Disabled", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_depth_feedback", "Depth Feedback Mode", "Graphics|Advanced::Advanced Options", "Auto", "None|Auto|Depth|DepthAsRT", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_rov_barriers_vk", "ROV Barriers Vulkan", "Graphics|Advanced::Advanced Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_ext_upscale", "Extended Upscaling Multipliers", "Graphics|Advanced::Advanced Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_spin_gpu", "Spin GPU During Readbacks", "Graphics|Advanced::Advanced Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_spin_cpu", "Spin CPU During Readbacks", "Graphics|Advanced::Advanced Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_blit_swap", "Use Blit Swap Chain", "Graphics|Advanced::Advanced Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_disable_mailbox", "Disable Mailbox Presentation", "Graphics|Advanced::Advanced Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_ntsc_fps", "NTSC Frame Rate (Hz)", "Graphics|Advanced::Frame Rate Options", "59.94", "59.82|59.94|60.00", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_pal_fps", "PAL Frame Rate (Hz)", "Graphics|Advanced::Frame Rate Options", "50.00", "49.90|50.00|60.00", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_override_tex_barriers", "Override Texture Barriers", "Graphics|Advanced::Debugging Options", "Automatic", "Automatic|Disabled|Enabled", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_debug_device", "Use Debug Device", "Graphics|Advanced::Debugging Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_disable_fb_fetch", "Disable Framebuffer Fetch", "Graphics|Advanced::Debugging Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_disable_shader_cache", "Disable Shader Cache", "Graphics|Advanced::Debugging Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_disable_vs_expand", "Disable Vertex Shader Expand", "Graphics|Advanced::Debugging Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_debug_blend", "Use Debug Blend", "Graphics|Advanced::Debugging Options", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},

    // On-Screen Display
    {"pcsx2_osd_scale", "OSD Scale (%)", "On-Screen Display", "100", "50|75|100|125|150|200", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_osd_margin", "OSD Margin (px)", "On-Screen Display", "10", "0|5|10|20|30", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_osd_bold", "Bold OSD Text", "On-Screen Display", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_osd_frametimes", "Show Frame Times", "On-Screen Display::Performance Stats", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_osd_speed", "Show Speed Percentages", "On-Screen Display::Performance Stats", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_osd_fps", "Show FPS", "On-Screen Display::Performance Stats", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_osd_vps", "Show VPS", "On-Screen Display::Performance Stats", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_osd_res", "Show Resolution", "On-Screen Display::Performance Stats", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_osd_gs_stats", "Show GS Statistics", "On-Screen Display::Performance Stats", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_osd_cpu", "Show CPU Usage", "On-Screen Display::Performance Stats", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_osd_gpu", "Show GPU Usage", "On-Screen Display::Performance Stats", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_osd_indicators", "Show Status Indicators", "On-Screen Display::Performance Stats", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_osd_hw_info", "Show Hardware Info", "On-Screen Display::System Information", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_osd_version", "Show PCSX2 Version", "On-Screen Display::System Information", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_osd_settings", "Show Settings", "On-Screen Display::Settings & Inputs", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_osd_patches", "Show Patches", "On-Screen Display::Settings & Inputs", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_osd", "On-Screen Messages", "On-Screen Display::Messages", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_osd_unsafe", "Warn About Unsafe Settings", "On-Screen Display::Messages", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},

    // Audio
    {"pcsx2_audio_backend", "Backend", "Audio::Configuration", "SDL", "SDL|Cubeb", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_audio_expansion", "Expansion Mode", "Audio::Configuration", "Disabled", "Disabled|StereoLFE|Quadraphonic|Surround51|Surround71", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_audio_sync", "Synchronization", "Audio::Configuration", "TimeStretch", "TimeStretch|AsyncMix|None", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_audio_buffer_ms", "Buffer Size (ms)", "Audio::Configuration", "50", "20|35|50|75|100|150", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_audio_latency_ms", "Output Latency (ms)", "Audio::Configuration", "20", "10|20|35|50|75|100", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_audio_min_latency", "Minimal Output Latency", "Audio::Configuration", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_audio_vol", "Standard Volume (%)", "Audio::Controls", "100", "0|25|50|75|90|100", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_audio_ff_vol", "Fast Forward Volume (%)", "Audio::Controls", "100", "0|25|50|75|100", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_audio_muted", "Mute All Sound", "Audio::Controls", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},

    // Memory Cards
    {"pcsx2_mc1_enable", "Slot 1 Enabled", "Memory Cards::Memory Card Slots", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_mc1_file", "Slot 1 Memory Card", "Memory Cards::Memory Card Slots", "Mcd001.ps2", "Mcd001.ps2|Mcd002.ps2", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_mc2_enable", "Slot 2 Enabled", "Memory Cards::Memory Card Slots", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_mc2_file", "Slot 2 Memory Card", "Memory Cards::Memory Card Slots", "Mcd002.ps2", "Mcd001.ps2|Mcd002.ps2", VYPER_OPT_ENUM, 0, 0, 1},

    // Advanced
    {"pcsx2_ee_round", "Rounding Mode", "Advanced::EmotionEngine (MIPS-IV)", "Chop/Zero", "Nearest|Negative|Positive|Chop/Zero", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_ee_div_round", "Division Rounding Mode", "Advanced::EmotionEngine (MIPS-IV)", "Nearest", "Nearest|Negative|Positive|Chop/Zero", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_ee_clamp", "Clamping Mode", "Advanced::EmotionEngine (MIPS-IV)", "Normal", "None|Normal|Extra + Preserve Sign|Full", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_ee_recompiler", "Enable Recompiler", "Advanced::EmotionEngine (MIPS-IV)", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_ee_cache", "Enable Cache (Slow)", "Advanced::EmotionEngine (MIPS-IV)", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_ee_waitloop", "Wait Loop Detection", "Advanced::EmotionEngine (MIPS-IV)", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_ee_intc", "INTC Spin Detection", "Advanced::EmotionEngine (MIPS-IV)", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_ee_fastmem", "Enable Fast Memory Access", "Advanced::EmotionEngine (MIPS-IV)", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_ee_tlb_miss", "Pause On TLB Miss", "Advanced::EmotionEngine (MIPS-IV)", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_extra_mem", "Enable Extended RAM (Dev Console)", "Advanced::EmotionEngine (MIPS-IV)", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_vu0_round", "VU0 Rounding Mode", "Advanced::Vector Units (VU)", "Chop/Zero", "Nearest|Negative|Positive|Chop/Zero", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_vu0_clamp", "VU0 Clamping Mode", "Advanced::Vector Units (VU)", "Normal", "None|Normal|Extra|Extra + Preserve Sign", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_vu1_round", "VU1 Rounding Mode", "Advanced::Vector Units (VU)", "Chop/Zero", "Nearest|Negative|Positive|Chop/Zero", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_vu1_clamp", "VU1 Clamping Mode", "Advanced::Vector Units (VU)", "Normal", "None|Normal|Extra|Extra + Preserve Sign", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_vu0_recompiler", "Enable VU0 Recompiler (Micro Mode)", "Advanced::Vector Units (VU)", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_vu1_recompiler", "Enable VU1 Recompiler", "Advanced::Vector Units (VU)", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_vu_flag_hack", "mVU Flag Hack", "Advanced::Vector Units (VU)", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_instant_vu1", "Enable Instant VU1", "Advanced::Vector Units (VU)", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_iop_recompiler", "Enable Recompiler", "Advanced::I/O Processor (IOP, MIPS-I)", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_game_fixes", "Enable Game Fixes", "Advanced::Game Settings", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_patches", "Enable Compatibility Patches", "Advanced::Game Settings", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_ss_method", "Compression Method", "Advanced::Savestate Settings", "Zstandard", "Uncompressed|Deflate|Zstandard", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_ss_level", "Compression Level", "Advanced::Savestate Settings", "Medium", "Low|Medium|High|VeryHigh", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_ss_backup", "Create Save State Backups", "Advanced::Savestate Settings", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_ss_shutdown", "Save State On Shutdown", "Advanced::Savestate Settings", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_pine_enable", "Enable PINE", "Advanced::PINE Settings", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_pine_slot", "Slot", "Advanced::PINE Settings", "28011", "28011|28012|28013|28014", VYPER_OPT_ENUM, 0, 0, 1},
};

namespace InputManager {
std::optional<u32> ConvertHostKeyboardStringToCode(const std::string_view) { return std::nullopt; }
std::optional<std::string> ConvertHostKeyboardCodeToString(u32) { return std::nullopt; }
const char* ConvertHostKeyboardCodeToIcon(u32) { return nullptr; }
} // namespace InputManager

BEGIN_HOTKEY_LIST(g_host_hotkeys)
END_HOTKEY_LIST()

namespace Host {
std::string TranslatePluralToString(const char*, const char* msg, const char*, int) {
    return msg ? std::string(msg) : std::string();
}
namespace Internal {
s32 GetTranslatedStringImpl(const std::string_view, const std::string_view msg, char* tbuf, size_t tbuf_space) {
    if (!tbuf || tbuf_space == 0) return -1;
    const size_t n = std::min(msg.size(), tbuf_space - 1);
    std::memcpy(tbuf, msg.data(), n);
    tbuf[n] = '\0';
    return static_cast<s32>(n);
}
} // namespace Internal

static std::atomic<bool> g_osd_enabled{true};
static std::mutex g_osd_q_mtx;
static std::deque<std::string> g_osd_q;

void ReportInfoAsync(const std::string_view title, const std::string_view message) {
    if (title == "VYPER_OSD") {
        if (!g_osd_enabled.load() && message != "CLEAR||") return;
        std::lock_guard<std::mutex> lk(g_osd_q_mtx);
        g_osd_q.emplace_back(message);
        if (g_osd_q.size() > 32) g_osd_q.pop_front();
        return;
    }
    if (g_cbs.on_log) g_cbs.on_log(1, std::string(message).c_str(), g_cbs.user_data);
}
void ReportErrorAsync(const std::string_view, const std::string_view message) {
    fprintf(stderr, "[PCSX2-ERR] %.*s\n", (int)message.size(), message.data());
    if (g_cbs.on_log) g_cbs.on_log(3, std::string(message).c_str(), g_cbs.user_data);
}
bool InBatchMode() { return true; }
bool InNoGUIMode() { return true; }
void OpenURL(const std::string_view) {}
bool CopyTextToClipboard(const std::string_view) { return false; }
std::string GetTextFromClipboard() { return {}; }
bool RequestResetSettings(bool, bool, bool, bool, bool) { return false; }
void RequestResizeHostDisplay(s32, s32) {}
static std::mutex g_cpu_q_mtx;
static std::deque<std::function<void()>> g_cpu_q;
static std::atomic<bool> g_cpu_thread_active{false};
static std::thread::id g_cpu_thread_id{};
void RunOnCPUThread(std::function<void()> fn, bool block) {
    if (!fn) return;
    if (std::this_thread::get_id() == g_cpu_thread_id) {
        fn();
        return;
    }
    if (block && g_cpu_thread_active.load()) {
        auto prom = std::make_shared<std::promise<void>>();
        auto fut = prom->get_future();
        {
            std::lock_guard<std::mutex> lk(g_cpu_q_mtx);
            g_cpu_q.push_back([fn = std::move(fn), prom]() mutable {
                fn();
                prom->set_value();
            });
        }
        while (g_cpu_thread_active.load()) {
            if (fut.wait_for(std::chrono::milliseconds(10)) == std::future_status::ready)
                break;
        }
        return;
    }
    std::lock_guard<std::mutex> lk(g_cpu_q_mtx);
    g_cpu_q.push_back(std::move(fn));
}
void RunOnGSThread(std::function<void()> fn) {
    if (fn) MTGS::RunOnGSThread(std::move(fn));
}
void RefreshGameListAsync(bool) {}
void CancelGameListRefresh() {}
void OnGameListFavoriteChanged(const std::string&) {}
void OnGameSettingsChanged(const std::string&) {}
void RequestVMShutdown(bool, bool, bool) { g_running = false; }
void SetDefaultUISettings(SettingsInterface&) {}
std::unique_ptr<ProgressCallback> CreateHostProgressCallback() { return nullptr; }
int LocaleSensitiveCompare(std::string_view lhs, std::string_view rhs) { return lhs.compare(rhs); }
void CommitBaseSettingChanges() {}
#include <X11/Xlib.h>
static Display* g_x11_dpy = nullptr;
static Window g_x11_win = 0;

std::optional<WindowInfo> AcquireRenderWindow(bool) {
    if (!g_x11_dpy) {
        g_x11_dpy = XOpenDisplay(nullptr);
        if (g_x11_dpy) {
            int scr = DefaultScreen(g_x11_dpy);
            XSetWindowAttributes swa{};
            swa.override_redirect = True;
            g_x11_win = XCreateWindow(g_x11_dpy, RootWindow(g_x11_dpy, scr), 0, 0, 1, 1, 0,
                                      CopyFromParent, InputOutput, CopyFromParent, CWOverrideRedirect, &swa);
            XFlush(g_x11_dpy);
        }
    }
    WindowInfo wi{};
    if (g_x11_dpy && g_x11_win) {
        wi.type = WindowInfo::Type::X11;
        wi.display_connection = g_x11_dpy;
        wi.window_handle = reinterpret_cast<void*>(g_x11_win);
    } else {
        wi.type = WindowInfo::Type::Surfaceless;
    }
    wi.surface_width = 640;
    wi.surface_height = 448;
    return wi;
}
static std::unique_ptr<GSDownloadTexture> s_dl_tex;
static GSDevice* s_dl_dev = nullptr;
static u32 s_dl_w = 0;
static u32 s_dl_h = 0;
static GSTexture::Format s_dl_fmt = GSTexture::Format::Invalid;

static void ResetCachedDownloadTexture() {
    s_dl_tex.reset();
    s_dl_dev = nullptr;
    s_dl_w = 0;
    s_dl_h = 0;
    s_dl_fmt = GSTexture::Format::Invalid;
}

void BeginPresentFrame() {
    if (!g_cbs.on_video_frame || !g_gs_device) return;
    GSTexture* tex = g_gs_device->GetCurrent();
    if (!tex) return;
    const u32 w = static_cast<u32>(tex->GetWidth());
    const u32 h = static_cast<u32>(tex->GetHeight());
    const GSTexture::Format fmt = tex->GetFormat();
    if (w == 0 || h == 0) return;

    if (!s_dl_tex || s_dl_dev != g_gs_device.get() || s_dl_w != w || s_dl_h != h || s_dl_fmt != fmt) {
        ResetCachedDownloadTexture();
        s_dl_tex = g_gs_device->CreateDownloadTexture(w, h, fmt);
        if (!s_dl_tex) return;
        s_dl_dev = g_gs_device.get();
        s_dl_w = w;
        s_dl_h = h;
        s_dl_fmt = fmt;
    }
    const GSVector4i rc(0, 0, static_cast<int>(w), static_cast<int>(h));
    s_dl_tex->CopyFromTexture(rc, tex, rc, 0, true);
    s_dl_tex->Flush();
    if (s_dl_tex->Map(rc)) {
        const u8* src_ptr = s_dl_tex->GetMapPointer();
        const u32 src_pitch = s_dl_tex->GetMapPitch();
        g_frame_staging.resize(static_cast<size_t>(w) * h);
        for (u32 y = 0; y < h; y++) {
            const u32* row_in = reinterpret_cast<const u32*>(src_ptr + static_cast<size_t>(y) * src_pitch);
            u32* row_out = g_frame_staging.data() + static_cast<size_t>(y) * w;
            for (u32 x = 0; x < w; x++) {
                const u32 rgba = row_in[x];
                row_out[x] = (rgba & 0xFF00FF00u) | ((rgba & 0x000000FFu) << 16) | ((rgba & 0x00FF0000u) >> 16);
            }
        }
        s_dl_tex->Unmap();
        static uint64_t s_dbg_frames = 0;
        if ((++s_dbg_frames % 60) == 1) fprintf(stderr, "[VYPER-PCSX2] Frame #%llu (%ux%u)\n", (unsigned long long)s_dbg_frames, w, h);
        size_t non_black = 0;
        for (size_t i = 0; i < g_frame_staging.size(); i += 16) if ((g_frame_staging[i] & 0x00FFFFFFu) != 0) ++non_black;
        static uint64_t s_flog = 0;
        if ((++s_flog % 60) == 1) fprintf(stderr, "[VYPER-FRAME] #%llu %ux%u non_black_samples=%zu\n", (unsigned long long)s_flog, w, h, non_black);
        g_cbs.on_video_frame(g_frame_staging.data(), w, h, w * 4, 0, g_cbs.user_data);
        { std::lock_guard<std::mutex> lk(g_frame_mtx); ++g_frame_seq; }
        g_frame_cv.notify_one();
    }
}
void ReleaseRenderWindow() { ResetCachedDownloadTexture(); }
bool IsFullscreen() { return false; }
void SetFullscreen(bool) {}
void OnCaptureStarted(const std::string&) {}
void OnCaptureStopped() {}

void LoadSettings(SettingsInterface&, std::unique_lock<std::mutex>&) {}
void CheckForSettingsChanges(const Pcsx2Config&) {}
void OnVMStarting() { g_running = true; }
void OnVMStarted() {}
void OnVMDestroyed() { g_running = false; }
void OnVMPaused() {}
void OnVMResumed() {}
void OnPerformanceMetricsUpdated() {}
void OnSaveStateLoading(const std::string_view) {}
void OnSaveStateLoaded(const std::string_view, bool) {}
void OnSaveStateSaved(const std::string_view) {}
void OnGameChanged(const std::string&, const std::string&, const std::string&, const std::string&, u32, u32) {}
static std::mutex g_pad_mtx;
static std::array<VyperPadState, 2> g_latest_pads{};
static std::array<bool, 2> g_pad_dirty{{false, false}};

static void ApplyPadsOnCPUThread() {
    if (!VMManager::HasValidVM()) return;
    std::array<VyperPadState, 2> local_pads{};
    std::array<bool, 2> local_dirty{};
    {
        std::lock_guard<std::mutex> lk(Host::g_pad_mtx);
        local_pads = g_latest_pads;
        local_dirty = g_pad_dirty;
        g_pad_dirty = {{false, false}};
    }
    static constexpr u32 kRetroIds[16] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15};
    for (int32_t port = 0; port < 2; port++) {
        if (!local_dirty[port]) continue;
        if (!Pad::GetPad(static_cast<u8>(port)) || !Pad::HasConnectedPad(static_cast<u8>(port))) continue;
        const VyperPadState& state = local_pads[port];
        for (size_t i = 0; i < 16; i++) {
            if (g_ds2_binds[i] >= 0) {
                const float val = (state.buttons & (1u << kRetroIds[i])) ? 1.0f : 0.0f;
                Pad::SetControllerState(port, static_cast<u32>(g_ds2_binds[i]), val);
            }
        }
        const float l2_btn = (state.buttons & (1u << 12)) ? 1.0f : 0.0f;
        const float r2_btn = (state.buttons & (1u << 13)) ? 1.0f : 0.0f;
        if (g_ds2_binds[12] >= 0) Pad::SetControllerState(port, g_ds2_binds[12], std::max(l2_btn, state.l2 / 255.0f));
        if (g_ds2_binds[13] >= 0) Pad::SetControllerState(port, g_ds2_binds[13], std::max(r2_btn, state.r2 / 255.0f));
        auto set_axis = [&](int neg_idx, int pos_idx, s16 v) {
            const float f = std::clamp(v / 32767.0f, -1.0f, 1.0f);
            if (g_ds2_binds[neg_idx] >= 0) Pad::SetControllerState(port, g_ds2_binds[neg_idx], f < 0.0f ? -f : 0.0f);
            if (g_ds2_binds[pos_idx] >= 0) Pad::SetControllerState(port, g_ds2_binds[pos_idx], f > 0.0f ? f : 0.0f);
        };
        set_axis(16, 17, state.lx);
        set_axis(18, 19, state.ly);
        set_axis(20, 21, static_cast<s16>(std::clamp(-static_cast<int>(state.rx), -32767, 32767)));
        set_axis(22, 23, static_cast<s16>(std::clamp(-static_cast<int>(state.ry), -32767, 32767)));
    }
}

void PumpMessagesOnCPUThread() {
    ApplyPadsOnCPUThread();
    std::deque<std::function<void()>> q;
    {
        std::lock_guard<std::mutex> lk(g_cpu_q_mtx);
        q.swap(g_cpu_q);
    }
    while (!q.empty()) {
        auto fn = std::move(q.front());
        q.pop_front();
        if (fn) fn();
    }
}

std::optional<WindowInfo> GetTopLevelWindowInfo() { return std::nullopt; }
void OnInputDeviceConnected(const std::string_view, const std::string_view) {}
void OnInputDeviceDisconnected(const InputBindingKey, const std::string_view) {}
void SetMouseMode(bool, bool) {}
void SetMouseLock(bool) {}

void OnAchievementsLoginRequested(Achievements::LoginRequestReason) {}
void OnAchievementsLoginSuccess(const char*, u32, u32, u32) {}
void OnAchievementsRefreshed() {}
void OnAchievementsHardcoreModeChanged(bool) {}

void RequestExitApplication(bool) { g_running = false; }
void RequestExitBigPicture() {}
void OnCoverDownloaderOpenRequested() {}
void OnCreateMemoryCardOpenRequested() {}
bool LocaleCircleConfirm() { return false; }
bool ShouldPreferHostFileSelector() { return false; }
using FileSelectorCallback = std::function<void(const std::string& path)>;
using FileSelectorFilters = std::vector<std::string>;
void OpenHostFileSelectorAsync(std::string_view, bool, FileSelectorCallback, FileSelectorFilters, std::string_view) {}
void BeginTextInput() {}
void EndTextInput() {}
} // namespace Host

static void InitDualShock2BindTable() {
    g_ds2_binds.fill(-1);
    const Pad::ControllerInfo* ci = Pad::GetControllerInfo(Pad::ControllerType::DualShock2);
    if (!ci) return;
    static constexpr const char* kNames[24] = {
        "Cross", "Square", "Select", "Start", "Up", "Down", "Left", "Right",
        "Circle", "Triangle", "L1", "R1", "L2", "R2", "L3", "R3",
        "LLeft", "LRight", "LUp", "LDown", "RLeft", "RRight", "RUp", "RDown"
    };
    for (size_t i = 0; i < 24; i++) {
        if (auto idx = ci->GetBindIndex(kNames[i])) g_ds2_binds[i] = static_cast<int>(*idx);
    }
}

extern "C" {
VYPER_API void vyper_get_system_info(VyperSystemInfo *out_info) {
    if (!out_info) return;
    out_info->abi_version = VYPER_ABI_VERSION;
    out_info->core_name = "PCSX2 (VyperNative)";
    out_info->core_version = "upstream";
    out_info->extensions = "iso|chd|cso|bin|elf|gz";
    out_info->supported_gfx_apis = (1u << VYPER_GFX_GL) | (1u << VYPER_GFX_VK);
    out_info->supports_savestates = true;
    out_info->bottom_left_origin = false;
}

static const std::pair<const char*, const char*> g_opt_descs[] = {
    {"pcsx2_nominal_speed", "Sets the target emulation speed. It is not guaranteed that this speed will be reached."},
    {"pcsx2_turbo_speed", "Sets the fast-forward speed used when fast-forward is active."},
    {"pcsx2_slomo_speed", "Sets the slow-motion speed."},
    {"pcsx2_fast_boot", "Bypasses the BIOS intro logo animation and boots directly into the game."},
    {"pcsx2_ee_rate", "Higher values may increase internal framerate in games, but will increase CPU requirements substantially."},
    {"pcsx2_ee_skip", "Makes the emulated Emotion Engine skip cycles. Can improve speed at the risk of slowdown or instability."},
    {"pcsx2_mtvu", "Runs Vector Unit 1 on its own thread. Generally a speedup on CPUs with 4 or more cores."},
    {"pcsx2_thread_pinning", "Sets priorities for specific threads ignoring the system scheduler."},
    {"pcsx2_fast_cdvd", "Fast disc access and shorter loading times. May cause issues in some games."},
    {"pcsx2_cdvd_precache", "Loads the disc image into RAM before starting the virtual machine."},
    {"pcsx2_cheats", "Automatically loads and applies cheats on game start."},
    {"pcsx2_hostfs", "Allows games and homebrew to access files and folders directly on the host computer."},
    {"pcsx2_vsync_queue", "Maximum frames queued to the GS before the CPU waits. 0 enables Optimal Frame Pacing."},
    {"pcsx2_vsync", "Matches PCSX2 refresh rate with your monitor or screen."},
    {"pcsx2_sync_refresh", "Speeds up emulation so the guest refresh rate matches the host for smoother animations."},
    {"pcsx2_use_vsync_timing", "Disables PCSX2 internal frame timing and uses host VSync instead when syncing to host refresh rate."},
    {"pcsx2_skip_dup", "Detects idle frames in 25/30fps games and skips presenting duplicate frames."},
    {"pcsx2_adv_frame_disp", "Displays the newest frame immediately at the beginning of the frame."},
    {"pcsx2_renderer", "Selects the graphics renderer. Automatic chooses the best available renderer."},
    {"pcsx2_aspect", "Changes the aspect ratio used to display the console output."},
    {"pcsx2_fmv_aspect", "Overrides the full-motion video (FMV) aspect ratio."},
    {"pcsx2_deinterlace", "Determines the deinterlacing method used on interlaced PS2 video."},
    {"pcsx2_linear_present", "Enables bilinear filtering when scaling the final image to the display."},
    {"pcsx2_stretch_y", "Stretches (< 100%) or squashes (> 100%) the vertical component of the display."},
    {"pcsx2_crop_left", "Number of pixels cropped from the left side of the display."},
    {"pcsx2_crop_top", "Number of pixels cropped from the top of the display."},
    {"pcsx2_crop_right", "Number of pixels cropped from the right side of the display."},
    {"pcsx2_crop_bottom", "Number of pixels cropped from the bottom of the display."},
    {"pcsx2_widescreen", "Automatically loads and applies widescreen patches on game start."},
    {"pcsx2_no_interlace", "Automatically loads and applies no-interlacing patches on game start."},
    {"pcsx2_antiblur", "Enables internal Anti-Blur hacks. Less accurate than PS2 rendering, but makes games look sharper."},
    {"pcsx2_integer_scaling", "Adds padding so the pixel ratio between host and console is an exact integer."},
    {"pcsx2_screen_offsets", "Enables PCRTC Offsets which position the screen as the game requests."},
    {"pcsx2_disable_interlace_offset", "Disables interlacing offset which may reduce blurring in some games."},
    {"pcsx2_overscan", "Shows the overscan area on games drawing beyond the safe area of the screen."},
    {"pcsx2_upscale", "Controls the internal resolution at which 3D games are rendered."},
    {"pcsx2_bilinear", "Changes the filtering algorithm used to map textures to surfaces."},
    {"pcsx2_trilinear", "Reduces blurriness of large textures at steep angles (requires Mipmapping)."},
    {"pcsx2_aniso", "Reduces texture aliasing at extreme viewing angles."},
    {"pcsx2_dithering", "Reduces color banding and improves perceived color depth."},
    {"pcsx2_blending", "Controls the accuracy level of GS blending unit emulation."},
    {"pcsx2_mipmap", "Enables mipmapping, which some games require to render correctly."},
    {"pcsx2_accurate_alpha", "Enables accurate alpha testing required by some games at higher draw call cost."},
    {"pcsx2_aa1", "Enables AA1 (PS2 antialiasing), required by some games at heavy GPU cost."},
    {"pcsx2_rov", "Enables Rasterizer Ordered View (ROV) to execute feedback loops with fewer draw calls."},
    {"pcsx2_sw_threads", "Number of extra threads used by the software renderer."},
    {"pcsx2_sw_autoflush", "Forces a primitive flush when a framebuffer is also used as an input texture in SW mode."},
    {"pcsx2_tex_load", "Loads user-provided replacement texture packs when available."},
    {"pcsx2_tex_async", "Loads replacement textures on a worker thread to reduce stutter."},
    {"pcsx2_tex_precache", "Preloads all replacement textures into memory."},
    {"pcsx2_tex_dump", "Dumps replaceable textures to disk (reduces performance)."},
    {"pcsx2_tex_dump_mip", "Includes mipmaps when dumping replaceable textures."},
    {"pcsx2_tex_dump_fmv", "Allows texture dumping while FMVs are active."},
    {"pcsx2_hw_download", "Controls synchronization with the GS thread and GPU for GS readbacks/downloads."},
    {"pcsx2_tex_preload", "Uploads entire textures at once instead of in small pieces to reduce redundant uploads."},
    {"pcsx2_depth_feedback", "Depth feedback mode used for Accurate Alpha Test and AA1."},
    {"pcsx2_override_tex_barriers", "Forces texture barrier functionality to the specified state."},
    {"pcsx2_rov_barriers_vk", "Forces extra barriers when using ROV with Vulkan to fix graphical artifacts."},
    {"pcsx2_spin_gpu", "Submits work to the GPU during readbacks to prevent power-save clock drops."},
    {"pcsx2_spin_cpu", "Keeps the CPU active during readbacks to prevent power-save clock drops."},
    {"pcsx2_ext_upscale", "Enables very high upscaling multipliers dependent on GPU capability."},
    {"pcsx2_blit_swap", "Uses a blit presentation model instead of flipping where applicable."},
    {"pcsx2_disable_mailbox", "Forces FIFO over Mailbox presentation (double buffering instead of triple buffering)."},
    {"pcsx2_disable_fb_fetch", "Prevents usage of framebuffer fetch even when supported by the GPU."},
    {"pcsx2_disable_shader_cache", "Prevents loading and saving compiled shaders/pipelines to disk."},
    {"pcsx2_disable_vs_expand", "Falls back to the CPU for expanding sprites/lines."},
    {"pcsx2_ntsc_fps", "Determines the target frame rate for NTSC games."},
    {"pcsx2_pal_fps", "Determines the target frame rate for PAL games."},
    {"pcsx2_debug_device", "Enables graphics API validation layer / debug device."},
    {"pcsx2_debug_blend", "Forces software blending and disables several blending optimizations."},
    {"pcsx2_osd", "Enables on-screen display toast messages."},
    {"pcsx2_osd_unsafe", "Displays warnings when settings are enabled which may break games."},
    {"pcsx2_osd_patches", "Displays active patches/cheats notifications."},
    {"pcsx2_osd_settings", "Displays active settings summary in the OSD."},
    {"pcsx2_osd_indicators", "Shows status indicators for Pause, Turbo, Fast-Forward, and Slow-Motion."},
    {"pcsx2_osd_fps", "Shows internal video frames per second in PCSX2 OSD."},
    {"pcsx2_osd_vps", "Shows vsyncs per second in PCSX2 OSD."},
    {"pcsx2_osd_speed", "Shows current emulation speed percentage."},
    {"pcsx2_osd_res", "Shows the internal resolution of the game."},
    {"pcsx2_osd_frametimes", "Displays frametime statistics in PCSX2 OSD."},
    {"pcsx2_osd_cpu", "Shows host CPU utilization."},
    {"pcsx2_osd_gpu", "Shows host GPU utilization."},
    {"pcsx2_osd_gs_stats", "Shows GS primitives and draw call statistics."},
    {"pcsx2_osd_hw_info", "Shows current system CPU and GPU information."},
    {"pcsx2_osd_version", "Shows the current PCSX2 version."},
    {"pcsx2_osd_scale", "Scales the size of the onscreen OSD."},
    {"pcsx2_osd_margin", "Distance in pixels from screen edges for OSD elements."},
    {"pcsx2_osd_bold", "Draws OSD text with heavier weight for improved readability."},
    {"pcsx2_audio_backend", "Selects how audio frames are submitted to the host (SDL or Cubeb)."},
    {"pcsx2_audio_expansion", "Determines how stereo audio is expanded to surround channels."},
    {"pcsx2_audio_sync", "Adjusts audio tempo during fast-forward/slowdown to prevent crackling."},
    {"pcsx2_audio_buffer_ms", "Buffer size in milliseconds that the audio time stretcher aims to keep filled."},
    {"pcsx2_audio_latency_ms", "Target latency in milliseconds from the buffer to host audio output."},
    {"pcsx2_audio_min_latency", "Uses the minimum supported output latency for the host audio API."},
    {"pcsx2_audio_vol", "Audio volume at normal emulation speed."},
    {"pcsx2_audio_ff_vol", "Audio volume while fast-forwarding."},
    {"pcsx2_audio_muted", "Prevents the emulator from producing any audible sound."},
    {"pcsx2_mc1_enable", "Enables Memory Card Slot 1."},
    {"pcsx2_mc1_file", "Memory card file/folder inserted into Slot 1."},
    {"pcsx2_mc2_enable", "Enables Memory Card Slot 2."},
    {"pcsx2_mc2_file", "Memory card file/folder inserted into Slot 2."},
    {"pcsx2_ee_round", "Changes how PCSX2 handles floating-point rounding on the Emotion Engine."},
    {"pcsx2_ee_div_round", "Determines how floating-point division results are rounded on the EE."},
    {"pcsx2_ee_clamp", "Controls how floats are clamped in x86 range on the Emotion Engine."},
    {"pcsx2_ee_recompiler", "Performs JIT binary translation of 64-bit MIPS-IV EE code."},
    {"pcsx2_ee_cache", "Enables EE hardware cache emulation (interpreter only, very slow)."},
    {"pcsx2_ee_waitloop", "Detects idle EE wait loops for a moderate speedup with no known side effects."},
    {"pcsx2_ee_intc", "Detects INTC spin loops for a huge speedup with almost no compatibility issues."},
    {"pcsx2_ee_fastmem", "Uses backpatching to avoid register flushing on every memory access."},
    {"pcsx2_ee_tlb_miss", "Pauses the VM when a TLB miss occurs instead of ignoring it."},
    {"pcsx2_extra_mem", "Expands EE and IOP memory to 128MB and 8MB (Dev Console mode)."},
    {"pcsx2_vu0_round", "Changes floating-point rounding mode on Vector Unit 0."},
    {"pcsx2_vu1_round", "Changes floating-point rounding mode on Vector Unit 1."},
    {"pcsx2_vu0_clamp", "Controls float clamping range on Vector Unit 0."},
    {"pcsx2_vu1_clamp", "Controls float clamping range on Vector Unit 1."},
    {"pcsx2_vu0_recompiler", "Performs JIT binary translation of VU0 microprograms."},
    {"pcsx2_vu1_recompiler", "Performs JIT binary translation of VU1 microprograms."},
    {"pcsx2_vu_flag_hack", "Good speedup and high compatibility, though rare graphical issues may occur."},
    {"pcsx2_instant_vu1", "Runs VU1 instantly for a modest speed improvement in most games."},
    {"pcsx2_iop_recompiler", "Performs JIT binary translation of 32-bit MIPS-I IOP code."},
    {"pcsx2_game_fixes", "Automatically loads and applies fixes to known problematic games."},
    {"pcsx2_patches", "Automatically loads and applies compatibility patches to known problematic games."},
    {"pcsx2_ss_method", "Algorithm used when compressing PCSX2 savestates."},
    {"pcsx2_ss_level", "Compression ratio level for PCSX2 savestates."},
    {"pcsx2_ss_backup", "Creates a .backup copy before overwriting an existing savestate."},
    {"pcsx2_ss_shutdown", "Automatically saves state when powering down or exiting."},
    {"pcsx2_pine_enable", "Enables PINE IPC server for external tools to inspect/control emulation."},
    {"pcsx2_pine_slot", "Network port slot used for PINE IPC connections."},
};

VYPER_API const char* vyper_get_option_description(const char* key) {
    if (!key) return nullptr;
    const std::string_view k(key);
    for (const auto& kv : g_opt_descs) {
        if (k == kv.first) return kv.second;
    }
    return nullptr;
}

VYPER_API const VyperOptionDesc* vyper_get_options(size_t *out_count) {
    static std::vector<VyperOptionDesc> s_dyn_opts;
    static std::string s_mc_choices;
    s_dyn_opts.assign(std::begin(g_options), std::end(g_options));
    std::vector<std::string> mcs = {"Mcd001.ps2", "Mcd002.ps2"};
    const char* home = std::getenv("HOME");
    if (home) {
        std::error_code ec;
        std::filesystem::path mc_dir = std::filesystem::path(home) / ".local/share/vyperdrive/saves/pcsx2/memcards";
        if (std::filesystem::is_directory(mc_dir, ec)) {
            for (const auto& ent : std::filesystem::directory_iterator(mc_dir, ec)) {
                const auto ext = ent.path().extension().string();
                if (ext == ".ps2" || ext == ".bin") {
                    const std::string fn = ent.path().filename().string();
                    if (std::find(mcs.begin(), mcs.end(), fn) == mcs.end()) mcs.push_back(fn);
                }
            }
        }
    }
    s_mc_choices.clear();
    for (size_t i = 0; i < mcs.size(); i++) {
        if (i) s_mc_choices.push_back('|');
        s_mc_choices += mcs[i];
    }
    for (auto& o : s_dyn_opts) {
        if (std::string_view(o.key) == "pcsx2_mc1_file" || std::string_view(o.key) == "pcsx2_mc2_file") {
            o.choices = s_mc_choices.c_str();
        }
    }
    if (out_count) *out_count = s_dyn_opts.size();
    return s_dyn_opts.data();
}

static bool StartPersistentCPUThread();
VYPER_API bool vyper_init(const VyperHostCallbacks *cbs, const VyperInitConfig *cfg) {
    if (cbs) g_cbs = *cbs;
    if (cfg) {
        g_cfg = *cfg;
        g_system_dir = cfg->system_dir ? cfg->system_dir : "";
        g_save_dir = cfg->save_dir ? cfg->save_dir : "";
        g_cfg.system_dir = g_system_dir.empty() ? nullptr : g_system_dir.c_str();
        g_cfg.save_dir = g_save_dir.empty() ? nullptr : g_save_dir.c_str();
    }
    CrashHandler::Install();
    Log::SetConsoleOutputLevel(LOGLEVEL_DEV);
    Host::Internal::SetBaseSettingsLayer(&g_base_settings);
    Host::Internal::SetSecretsSettingsLayer(&g_secrets_settings);
    const std::string sys = g_cfg.system_dir ? g_cfg.system_dir : ".";
    const std::string sav = g_cfg.save_dir ? g_cfg.save_dir : ".";
    EmuFolders::AppRoot = sys + "/pcsx2";
    EmuFolders::DataRoot = sys + "/pcsx2";
    EmuFolders::Resources = sys + "/pcsx2/resources";
    VMManager::SetDefaultSettings(g_base_settings, true, true, true, false, true);
    g_base_settings.SetBoolValue("InputSources", "SDL", false);
    g_base_settings.SetBoolValue("InputSources", "Keyboard", false);
    g_base_settings.SetBoolValue("InputSources", "Mouse", false);
    g_base_settings.SetStringValue("Folders", "Bios", (sys + "/pcsx2/bios").c_str());
    g_base_settings.SetStringValue("Folders", "Patches", (sys + "/pcsx2/resources").c_str());
    g_base_settings.SetStringValue("Folders", "MemoryCards", (sav + "/pcsx2/memcards").c_str());
    g_base_settings.SetStringValue("Folders", "Savestates", (sav + "/pcsx2/sstates").c_str());
    EmuFolders::LoadConfig(g_base_settings);
    EmuFolders::EnsureFoldersExist();
    g_base_settings.SetStringValue("SPU2/Output", "Backend", "SDL");
    g_base_settings.SetIntValue("SPU2/Output", "StandardVolume", 100);
    g_base_settings.SetIntValue("SPU2/Output", "FastForwardVolume", 100);
    g_base_settings.SetBoolValue("SPU2/Output", "OutputMuted", false);
    g_base_settings.SetIntValue("EmuCore/GS", "Renderer", 12);
    g_base_settings.SetIntValue("EmuCore/GS", "upscale_multiplier", 2);
    g_base_settings.SetBoolValue("EmuCore", "EnableFastBoot", true);
    g_base_settings.SetBoolValue("EmuCore", "EnableWideScreenPatches", true);
    g_base_settings.SetBoolValue("EmuCore", "EnableNoInterlacingPatches", true);
    g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowMessages", true);
    InitDualShock2BindTable();
    static std::vector<u8> s_font_bytes;
    if (std::ifstream f(EmuFolders::Resources + "/fonts/Roboto-Regular.ttf", std::ios::binary); f) {
        s_font_bytes.assign(std::istreambuf_iterator<char>(f), std::istreambuf_iterator<char>());
        ImGuiManager::FontInfo fi{};
        fi.data = s_font_bytes;
        fi.face_name = "Roboto";
        ImGuiManager::SetFonts({fi});
    }
    return StartPersistentCPUThread();
}

static std::mutex g_vm_req_mtx;
static std::condition_variable g_vm_req_cv;
static bool g_cpu_shutdown_req = false;
static bool g_vm_boot_req = false;
static std::string g_vm_boot_rom;
static int g_cpu_init_state = 0; // 0=pending, 1=ok, -1=fail
static int g_vm_boot_result = 0; // 0=pending, 1=ok, -1=fail
static bool g_vm_active = false;

static void FlushDownloadTextureOnGSThread() {
    if (MTGS::IsOpen()) {
        MTGS::RunOnGSThread([]() { Host::ResetCachedDownloadTexture(); });
        MTGS::WaitGS();
    } else {
        Host::ResetCachedDownloadTexture();
    }
}

static bool StartPersistentCPUThread() {
    if (g_cpu_thread.joinable()) return true;
    {
        std::lock_guard<std::mutex> lk(g_vm_req_mtx);
        g_cpu_shutdown_req = false;
        g_vm_boot_req = false;
        g_cpu_init_state = 0;
        g_vm_boot_result = 0;
        g_vm_active = false;
    }
    g_cpu_thread = std::thread([]() {
        Host::g_cpu_thread_id = std::this_thread::get_id();
        Host::g_cpu_thread_active = true;
        if (!VMManager::Internal::CPUThreadInitialize()) {
            fprintf(stderr, "[VYPER-PCSX2] CPUThreadInitialize() failed\n");
            Host::g_cpu_thread_active = false;
            Host::g_cpu_thread_id = std::thread::id{};
            {
                std::lock_guard<std::mutex> lk(g_vm_req_mtx);
                g_cpu_init_state = -1;
            }
            g_vm_req_cv.notify_all();
            return;
        }
        {
            std::lock_guard<std::mutex> lk(g_vm_req_mtx);
            g_cpu_init_state = 1;
        }
        g_vm_req_cv.notify_all();

        for (;;) {
            std::string rom_str;
            {
                std::unique_lock<std::mutex> lk(g_vm_req_mtx);
                g_vm_req_cv.wait(lk, []() { return g_cpu_shutdown_req || g_vm_boot_req; });
                if (g_cpu_shutdown_req) break;
                g_vm_boot_req = false;
                rom_str = std::move(g_vm_boot_rom);
            }
            Host::PumpMessagesOnCPUThread();
            Log::SetConsoleOutputLevel(LOGLEVEL_DEV);
            const bool prev_fast_boot = g_base_settings.GetBoolValue("EmuCore", "EnableFastBoot", true);
            VMBootParameters params;
            if (!rom_str.empty()) {
                params.filename = rom_str;
            } else {
                g_base_settings.SetBoolValue("EmuCore", "EnableFastBoot", false);
            }
            fprintf(stderr, "[VYPER-PCSX2] Initializing VM: rom=%s fast_boot=%d bios=%s\n",
                rom_str.empty() ? "<BIOS>" : rom_str.c_str(),
                g_base_settings.GetBoolValue("EmuCore", "EnableFastBoot", true) ? 1 : 0,
                g_base_settings.GetStringValue("Filenames", "BIOS", "<auto>").c_str());
            Error err;
            if (VMManager::Initialize(params, &err) != VMBootResult::StartupSuccess) {
                fprintf(stderr, "[VYPER-PCSX2] VMManager::Initialize FAILED: %s\n", err.GetDescription().c_str());
                if (g_cbs.on_log) g_cbs.on_log(3, err.GetDescription().c_str(), g_cbs.user_data);
                g_base_settings.SetBoolValue("EmuCore", "EnableFastBoot", prev_fast_boot);
                Host::PumpMessagesOnCPUThread();
                {
                    std::lock_guard<std::mutex> lk(g_vm_req_mtx);
                    g_vm_boot_result = -1;
                }
                g_vm_req_cv.notify_all();
                continue;
            }
            g_base_settings.SetBoolValue("EmuCore", "EnableFastBoot", prev_fast_boot);
            Log::SetConsoleOutputLevel(LOGLEVEL_DEV);
            fprintf(stderr, "[VYPER-PCSX2] VM Running! Serial=%s Bios=%s\n",
                VMManager::GetDiscSerial().c_str(),
                g_base_settings.GetStringValue("Filenames", "BIOS", "<auto>").c_str());
            g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowMessages", true);
            FlushDownloadTextureOnGSThread();
            VMManager::ApplySettings();
            VMManager::SetState(VMState::Running);
            {
                std::lock_guard<std::mutex> lk(g_vm_req_mtx);
                g_vm_active = true;
                g_vm_boot_result = 1;
            }
            g_vm_req_cv.notify_all();

            for (;;) {
                const VMState st = VMManager::GetState();
                if (st == VMState::Running) {
                    Host::PumpMessagesOnCPUThread();
                    VMManager::Execute();
                } else if (st == VMState::Paused) {
                    Host::PumpMessagesOnCPUThread();
                    std::this_thread::sleep_for(std::chrono::milliseconds(5));
                } else if (st == VMState::Resetting) {
                    VMManager::Reset();
                } else {
                    break;
                }
            }
            Host::PumpMessagesOnCPUThread();
            FlushDownloadTextureOnGSThread();
            VMManager::Shutdown(false);
            {
                std::lock_guard<std::mutex> lk(g_vm_req_mtx);
                g_vm_active = false;
            }
            g_vm_req_cv.notify_all();
        }
        Host::PumpMessagesOnCPUThread();
        Host::g_cpu_thread_active = false;
        Host::g_cpu_thread_id = std::thread::id{};
        VMManager::Internal::CPUThreadShutdown();
    });
    std::unique_lock<std::mutex> lk(g_vm_req_mtx);
    g_vm_req_cv.wait(lk, []() { return g_cpu_init_state != 0; });
    return g_cpu_init_state > 0;
}

static void StopAndJoinVM() {
    if (VMManager::HasValidVM()) {
        VMManager::SetState(VMState::Stopping);
    }
    std::unique_lock<std::mutex> lk(g_vm_req_mtx);
    g_vm_req_cv.wait(lk, []() { return !g_vm_active; });
}

VYPER_API void vyper_shutdown(void) {
    StopAndJoinVM();
    {
        std::lock_guard<std::mutex> lk(g_vm_req_mtx);
        g_cpu_shutdown_req = true;
    }
    g_vm_req_cv.notify_all();
    if (g_cpu_thread.joinable()) {
        g_cpu_thread.join();
    }
}

VYPER_API bool vyper_load_game(const char *path, VyperAVInfo *out_av) {
    StopAndJoinVM();
    if (!StartPersistentCPUThread()) return false;
    {
        std::lock_guard<std::mutex> lk(g_vm_req_mtx);
        g_vm_boot_rom = path ? path : "";
        g_vm_boot_result = 0;
        g_vm_boot_req = true;
    }
    g_vm_req_cv.notify_all();
    {
        std::unique_lock<std::mutex> lk(g_vm_req_mtx);
        g_vm_req_cv.wait(lk, []() { return g_vm_boot_result != 0; });
        if (g_vm_boot_result < 0) return false;
    }
    if (out_av) {
        out_av->base_width = 640; out_av->base_height = 448;
        out_av->max_width = 1920; out_av->max_height = 1440;
        out_av->aspect_ratio = 4.0f / 3.0f;
        out_av->fps = 59.94; out_av->sample_rate = 48000.0;
    }
    return true;
}

VYPER_API void vyper_unload_game(void) { StopAndJoinVM(); }
VYPER_API void vyper_reset(void) { VMManager::RequestReset(); }
VYPER_API void vyper_step_frame(void) {
    {
        std::deque<std::string> osd_batch;
        {
            std::lock_guard<std::mutex> olk(Host::g_osd_q_mtx);
            osd_batch.swap(Host::g_osd_q);
        }
        if (g_cbs.on_log) {
            for (const auto& m : osd_batch) {
                g_cbs.on_log(10, m.c_str(), g_cbs.user_data);
            }
        }
    }
    std::unique_lock<std::mutex> lk(g_frame_mtx);
    const uint64_t cur = g_frame_seq;
    g_frame_cv.wait_for(lk, std::chrono::milliseconds(16), [&]() { return g_frame_seq != cur; });
}
VYPER_API void vyper_set_paused(bool paused) { VMManager::SetPaused(paused); }

VYPER_API void vyper_set_pad(int32_t port, const VyperPadState *state) {
    if (!state || port < 0 || port >= 2) return;
    std::lock_guard<std::mutex> lk(Host::g_pad_mtx);
    Host::g_latest_pads[port] = *state;
    Host::g_pad_dirty[port] = true;
}

static int ParseRoundModeVal(std::string_view v) {
    if (v == "Nearest") return static_cast<int>(FPRoundMode::Nearest);
    if (v == "Negative") return static_cast<int>(FPRoundMode::NegativeInfinity);
    if (v == "Positive") return static_cast<int>(FPRoundMode::PositiveInfinity);
    return static_cast<int>(FPRoundMode::ChopZero);
}

static void SetEEClamp(int mode) {
    g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "fpuOverflow", mode >= 1);
    g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "fpuExtraOverflow", mode >= 2);
    g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "fpuFullMode", mode >= 3);
}

static void SetVU0Clamp(int mode) {
    g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "vu0Overflow", mode >= 1);
    g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "vu0ExtraOverflow", mode >= 2);
    g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "vu0SignOverflow", mode >= 3);
}

static void SetVU1Clamp(int mode) {
    g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "vu1Overflow", mode >= 1);
    g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "vu1ExtraOverflow", mode >= 2);
    g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "vu1SignOverflow", mode >= 3);
}

VYPER_API bool vyper_set_option(const char *key, const char *value) {
    if (!key || !value) return false;
    const std::string_view k(key), v(value);
    const bool b = (v == "true");

    // Emulation
    if (k == "pcsx2_nominal_speed") {
        float sc = 1.0f;
        if (v.starts_with("50%")) sc = 0.5f; else if (v.starts_with("75%")) sc = 0.75f;
        else if (v.starts_with("125%")) sc = 1.25f; else if (v.starts_with("150%")) sc = 1.5f;
        else if (v.starts_with("200%")) sc = 2.0f; else if (!v.starts_with("100%")) sc = static_cast<float>(std::atof(value));
        g_base_settings.SetFloatValue("Framerate", "NominalScalar", sc > 0.0f ? sc : 1.0f);
    } else if (k == "pcsx2_turbo_speed") {
        float sc = 2.0f;
        if (v == "Unlimited") sc = 0.0f; else if (v.starts_with("150%")) sc = 1.5f;
        else if (v.starts_with("300%")) sc = 3.0f; else if (v.starts_with("400%")) sc = 4.0f;
        g_base_settings.SetFloatValue("Framerate", "TurboScalar", sc);
    } else if (k == "pcsx2_slomo_speed") {
        float sc = 0.5f;
        if (v.starts_with("25%")) sc = 0.25f; else if (v.starts_with("75%")) sc = 0.75f;
        g_base_settings.SetFloatValue("Framerate", "SlomoScalar", sc);
    } else if (k == "pcsx2_fast_boot") { g_base_settings.SetBoolValue("EmuCore", "EnableFastBoot", b);
    } else if (k == "pcsx2_ee_rate") {
        int r = 0;
        if (v.find("-3") != std::string_view::npos) r = -3; else if (v.find("-2") != std::string_view::npos) r = -2; else if (v.find("-1") != std::string_view::npos) r = -1;
        else if (v.find("+1") != std::string_view::npos) r = 1; else if (v.find("+2") != std::string_view::npos) r = 2; else if (v.find("+3") != std::string_view::npos) r = 3;
        else if (v.starts_with("100%")) r = 0; else r = std::atoi(value);
        g_base_settings.SetIntValue("EmuCore/Speedhacks", "EECycleRate", r);
    } else if (k == "pcsx2_ee_skip") {
        int sk = (v == "Mild") ? 1 : (v == "Moderate") ? 2 : (v == "Maximum") ? 3 : (v == "Disabled") ? 0 : std::atoi(value);
        g_base_settings.SetIntValue("EmuCore/Speedhacks", "EECycleSkip", sk);
    } else if (k == "pcsx2_mtvu") { g_base_settings.SetBoolValue("EmuCore/Speedhacks", "vuThread", b);
    } else if (k == "pcsx2_thread_pinning") { g_base_settings.SetBoolValue("EmuCore", "EnableThreadPinning", b);
    } else if (k == "pcsx2_fast_cdvd") { g_base_settings.SetBoolValue("EmuCore/Speedhacks", "fastCDVD", b);
    } else if (k == "pcsx2_cdvd_precache") { g_base_settings.SetBoolValue("EmuCore", "CdvdPrecache", b);
    } else if (k == "pcsx2_cheats") { g_base_settings.SetBoolValue("EmuCore", "EnableCheats", b);
    } else if (k == "pcsx2_hostfs") { g_base_settings.SetBoolValue("EmuCore", "HostFs", b);
    } else if (k == "pcsx2_vsync_queue") { g_base_settings.SetIntValue("EmuCore/GS", "VsyncQueueSize", std::atoi(value));
    } else if (k == "pcsx2_vsync") { g_base_settings.SetBoolValue("EmuCore/GS", "VsyncEnable", b);
    } else if (k == "pcsx2_sync_refresh") { g_base_settings.SetBoolValue("EmuCore/GS", "SyncToHostRefreshRate", b);
    } else if (k == "pcsx2_use_vsync_timing") { g_base_settings.SetBoolValue("EmuCore/GS", "UseVSyncForTiming", b);
    } else if (k == "pcsx2_skip_dup") { g_base_settings.SetBoolValue("EmuCore/GS", "SkipDuplicateFrames", b);
    } else if (k == "pcsx2_adv_frame_disp") { g_base_settings.SetBoolValue("EmuCore/GS", "AdvancedFrameDisplay", b);

    // Graphics - Display
    } else if (k == "pcsx2_renderer") { g_base_settings.SetIntValue("EmuCore/GS", "Renderer", v == "Vulkan" ? 14 : v == "Software" ? 13 : v == "Auto" ? -1 : 12);
    } else if (k == "pcsx2_aspect") { g_base_settings.SetStringValue("EmuCore/GS", "AspectRatio", v == "Stretch" ? "Stretch" : v == "4:3" ? "4:3" : v == "16:9" ? "16:9" : v == "10:7" ? "10:7" : "Auto 4:3/3:2"); g_display_aspect.store(v == "Stretch" ? -1.0f : v == "16:9" ? (16.0f / 9.0f) : v == "10:7" ? (10.0f / 7.0f) : (4.0f / 3.0f));
    } else if (k == "pcsx2_fmv_aspect") { g_base_settings.SetStringValue("EmuCore/GS", "FMVAspectRatioSwitch", v == "Auto 4:3/3:2" ? "Auto 4:3/3:2" : v == "4:3" ? "4:3" : v == "16:9" ? "16:9" : v == "10:7" ? "10:7" : "Off");
    } else if (k == "pcsx2_deinterlace") {
        static constexpr const char* kD[] = {"Automatic","None","Weave tff","Weave bff","Bob tff","Bob bff","Blend tff","Blend bff","Adaptive tff","Adaptive bff"};
        for (int i = 0; i < 10; i++) if (v == kD[i]) g_base_settings.SetIntValue("EmuCore/GS", "deinterlace_mode", i);
    } else if (k == "pcsx2_linear_present") { g_base_settings.SetIntValue("EmuCore/GS", "linear_present_mode", v == "None" ? 0 : v == "Bilinear (Sharp)" ? 2 : 1);
    } else if (k == "pcsx2_stretch_y") { g_base_settings.SetIntValue("EmuCore/GS", "StretchY", std::atoi(value));
    } else if (k == "pcsx2_crop_left") { g_base_settings.SetIntValue("EmuCore/GS", "CropLeft", std::atoi(value));
    } else if (k == "pcsx2_crop_top") { g_base_settings.SetIntValue("EmuCore/GS", "CropTop", std::atoi(value));
    } else if (k == "pcsx2_crop_right") { g_base_settings.SetIntValue("EmuCore/GS", "CropRight", std::atoi(value));
    } else if (k == "pcsx2_crop_bottom") { g_base_settings.SetIntValue("EmuCore/GS", "CropBottom", std::atoi(value));
    } else if (k == "pcsx2_widescreen") { g_base_settings.SetBoolValue("EmuCore", "EnableWideScreenPatches", b);
    } else if (k == "pcsx2_no_interlace") { g_base_settings.SetBoolValue("EmuCore", "EnableNoInterlacingPatches", b);
    } else if (k == "pcsx2_antiblur") { g_base_settings.SetBoolValue("EmuCore/GS", "pcrtc_antiblur", b);
    } else if (k == "pcsx2_integer_scaling") { g_base_settings.SetBoolValue("EmuCore/GS", "IntegerScaling", b);
    } else if (k == "pcsx2_screen_offsets") { g_base_settings.SetBoolValue("EmuCore/GS", "pcrtc_offsets", b);
    } else if (k == "pcsx2_disable_interlace_offset") { g_base_settings.SetBoolValue("EmuCore/GS", "disable_interlace_offset", b);
    } else if (k == "pcsx2_overscan") { g_base_settings.SetBoolValue("EmuCore/GS", "pcrtc_overscan", b);

    // Graphics - Rendering
    } else if (k == "pcsx2_upscale") { g_base_settings.SetIntValue("EmuCore/GS", "upscale_multiplier", std::atoi(value));
    } else if (k == "pcsx2_bilinear") {
        static constexpr const char* kF[] = {"Nearest","Bilinear (Forced)","Bilinear (PS2)","Bilinear (Forced excluding sprite)"};
        for (int i = 0; i < 4; i++) if (v == kF[i]) g_base_settings.SetIntValue("EmuCore/GS", "filter", i);
    } else if (k == "pcsx2_trilinear") { g_base_settings.SetIntValue("EmuCore/GS", "TriFilter", v == "Off" ? 0 : v == "PS2" ? 1 : v == "Forced" ? 2 : -1);
    } else if (k == "pcsx2_aniso") { g_base_settings.SetIntValue("EmuCore/GS", "MaxAnisotropy", std::atoi(value));
    } else if (k == "pcsx2_dithering") { g_base_settings.SetIntValue("EmuCore/GS", "dithering_ps2", v == "Off" ? 0 : v == "Scaled" ? 2 : 1);
    } else if (k == "pcsx2_blending") {
        static constexpr const char* kB[] = {"Minimum","Basic","Medium","High","Full","Maximum"};
        for (int i = 0; i < 6; i++) if (v == kB[i]) g_base_settings.SetIntValue("EmuCore/GS", "accurate_blending_unit", i);
    } else if (k == "pcsx2_mipmap") { g_base_settings.SetBoolValue("EmuCore/GS", "hw_mipmap", b); g_base_settings.SetBoolValue("EmuCore/GS", "mipmap", b);
    } else if (k == "pcsx2_accurate_alpha") { g_base_settings.SetBoolValue("EmuCore/GS", "HWAccurateAlphaTest", b);
    } else if (k == "pcsx2_aa1") { g_base_settings.SetBoolValue("EmuCore/GS", "HWAA1", b);
    } else if (k == "pcsx2_rov") { g_base_settings.SetBoolValue("EmuCore/GS", "HWROV", b);
    } else if (k == "pcsx2_sw_threads") { g_base_settings.SetIntValue("EmuCore/GS", "extrathreads", std::atoi(value));
    } else if (k == "pcsx2_sw_autoflush") { g_base_settings.SetBoolValue("EmuCore/GS", "autoflush_sw", b);

    // Graphics - Texture Replacement
    } else if (k == "pcsx2_tex_load") { g_base_settings.SetBoolValue("EmuCore/GS", "LoadTextureReplacements", b);
    } else if (k == "pcsx2_tex_async") { g_base_settings.SetBoolValue("EmuCore/GS", "LoadTextureReplacementsAsync", b);
    } else if (k == "pcsx2_tex_precache") { g_base_settings.SetBoolValue("EmuCore/GS", "PrecacheTextureReplacements", b);
    } else if (k == "pcsx2_tex_dump") { g_base_settings.SetBoolValue("EmuCore/GS", "DumpReplaceableTextures", b);
    } else if (k == "pcsx2_tex_dump_mip") { g_base_settings.SetBoolValue("EmuCore/GS", "DumpReplaceableMipmaps", b);
    } else if (k == "pcsx2_tex_dump_fmv") { g_base_settings.SetBoolValue("EmuCore/GS", "DumpTexturesWithFMVActive", b);

    // Graphics - Advanced
    } else if (k == "pcsx2_hw_download") {
        static constexpr const char* kH[] = {"Accurate","Accurate (Force Full)","Disable Readbacks","Unsynchronized","Disabled"};
        for (int i = 0; i < 5; i++) if (v == kH[i]) g_base_settings.SetIntValue("EmuCore/GS", "HWDownloadMode", i);
    } else if (k == "pcsx2_tex_preload") { g_base_settings.SetIntValue("EmuCore/GS", "texture_preloading", v == "Off" ? 0 : v == "Partial" ? 1 : 2);
    } else if (k == "pcsx2_depth_feedback") { g_base_settings.SetIntValue("EmuCore/GS", "DepthFeedbackMode", v == "None" ? 0 : v == "Depth" ? 2 : v == "DepthAsRT" ? 3 : 1);
    } else if (k == "pcsx2_override_tex_barriers") { g_base_settings.SetIntValue("EmuCore/GS", "OverrideTextureBarriers", v == "Disabled" ? 0 : v == "Enabled" ? 1 : -1);
    } else if (k == "pcsx2_rov_barriers_vk") { g_base_settings.SetBoolValue("EmuCore/GS", "HWROVBarriersVK", b);
    } else if (k == "pcsx2_spin_gpu") { g_base_settings.SetBoolValue("EmuCore/GS", "HWSpinGPUForReadbacks", b);
    } else if (k == "pcsx2_spin_cpu") { g_base_settings.SetBoolValue("EmuCore/GS", "HWSpinCPUForReadbacks", b);
    } else if (k == "pcsx2_ext_upscale") { g_base_settings.SetBoolValue("EmuCore/GS", "ExtendedUpscalingMultipliers", b);
    } else if (k == "pcsx2_blit_swap") { g_base_settings.SetBoolValue("EmuCore/GS", "UseBlitSwapChain", b);
    } else if (k == "pcsx2_disable_mailbox") { g_base_settings.SetBoolValue("EmuCore/GS", "DisableMailboxPresentation", b);
    } else if (k == "pcsx2_disable_fb_fetch") { g_base_settings.SetBoolValue("EmuCore/GS", "DisableFramebufferFetch", b);
    } else if (k == "pcsx2_disable_shader_cache") { g_base_settings.SetBoolValue("EmuCore/GS", "DisableShaderCache", b);
    } else if (k == "pcsx2_disable_vs_expand") { g_base_settings.SetBoolValue("EmuCore/GS", "DisableVertexShaderExpand", b);
    } else if (k == "pcsx2_ntsc_fps") { g_base_settings.SetFloatValue("EmuCore/GS", "FramerateNTSC", static_cast<float>(std::atof(value)));
    } else if (k == "pcsx2_pal_fps") { g_base_settings.SetFloatValue("EmuCore/GS", "FrameratePAL", static_cast<float>(std::atof(value)));
    } else if (k == "pcsx2_debug_device") { g_base_settings.SetBoolValue("EmuCore/GS", "UseDebugDevice", b);
    } else if (k == "pcsx2_debug_blend") { g_base_settings.SetBoolValue("EmuCore/GS", "UseDebugBlend", b);

    // On-Screen Display
    } else if (k == "pcsx2_osd") { Host::g_osd_enabled = b; g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowMessages", b);
    } else if (k == "pcsx2_osd_unsafe") { g_base_settings.SetBoolValue("EmuCore", "WarnAboutUnsafeSettings", b);
    } else if (k == "pcsx2_osd_patches") { g_base_settings.SetBoolValue("EmuCore/GS", "OsdshowPatches", b);
    } else if (k == "pcsx2_osd_settings") { g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowSettings", b);
    } else if (k == "pcsx2_osd_indicators") { g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowIndicators", b);
    } else if (k == "pcsx2_osd_fps") { g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowFPS", b);
    } else if (k == "pcsx2_osd_vps") { g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowVPS", b);
    } else if (k == "pcsx2_osd_speed") { g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowSpeed", b);
    } else if (k == "pcsx2_osd_res") { g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowResolution", b);
    } else if (k == "pcsx2_osd_frametimes") { g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowFrameTimes", b);
    } else if (k == "pcsx2_osd_cpu") { g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowCPU", b);
    } else if (k == "pcsx2_osd_gpu") { g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowGPU", b);
    } else if (k == "pcsx2_osd_gs_stats") { g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowGSStats", b);
    } else if (k == "pcsx2_osd_hw_info") { g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowHardwareInfo", b);
    } else if (k == "pcsx2_osd_version") { g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowVersion", b);
    } else if (k == "pcsx2_osd_scale") { g_base_settings.SetFloatValue("EmuCore/GS", "OsdScale", static_cast<float>(std::atof(value)));
    } else if (k == "pcsx2_osd_margin") { g_base_settings.SetFloatValue("EmuCore/GS", "OsdMargin", static_cast<float>(std::atof(value)));
    } else if (k == "pcsx2_osd_bold") { g_base_settings.SetBoolValue("EmuCore/GS", "OsdBoldText", b);

    // Audio
    } else if (k == "pcsx2_audio_backend") { g_base_settings.SetStringValue("SPU2/Output", "Backend", v == "Cubeb" ? "Cubeb" : "SDL");
    } else if (k == "pcsx2_audio_expansion") { g_base_settings.SetStringValue("SPU2/Output", "ExpansionMode", std::string(v).c_str());
    } else if (k == "pcsx2_audio_sync") { g_base_settings.SetStringValue("SPU2/Output", "SyncMode", v == "AsyncMix" ? "AsyncMix" : v == "None" ? "None" : "TimeStretch");
    } else if (k == "pcsx2_audio_buffer_ms") { g_base_settings.SetIntValue("SPU2/Output", "BufferMS", std::atoi(value));
    } else if (k == "pcsx2_audio_latency_ms") { g_base_settings.SetIntValue("SPU2/Output", "OutputLatencyMS", std::atoi(value));
    } else if (k == "pcsx2_audio_min_latency") { g_base_settings.SetBoolValue("SPU2/Output", "OutputLatencyMinimal", b);
    } else if (k == "pcsx2_audio_vol") { g_base_settings.SetIntValue("SPU2/Output", "StandardVolume", std::atoi(value));
    } else if (k == "pcsx2_audio_ff_vol") { g_base_settings.SetIntValue("SPU2/Output", "FastForwardVolume", std::atoi(value));
    } else if (k == "pcsx2_audio_muted") { g_base_settings.SetBoolValue("SPU2/Output", "OutputMuted", b);

    // Memory Cards
    } else if (k == "pcsx2_mc1_enable") { g_base_settings.SetBoolValue("MemoryCards", "Slot1_Enable", b);
    } else if (k == "pcsx2_mc1_file") { g_base_settings.SetStringValue("MemoryCards", "Slot1_Filename", std::string(v).c_str());
    } else if (k == "pcsx2_mc2_enable") { g_base_settings.SetBoolValue("MemoryCards", "Slot2_Enable", b);
    } else if (k == "pcsx2_mc2_file") { g_base_settings.SetStringValue("MemoryCards", "Slot2_Filename", std::string(v).c_str());

    // Advanced
    } else if (k == "pcsx2_ee_round") { g_base_settings.SetIntValue("EmuCore/CPU", "FPU.Roundmode", ParseRoundModeVal(v));
    } else if (k == "pcsx2_ee_div_round") { g_base_settings.SetIntValue("EmuCore/CPU", "FPUDiv.Roundmode", ParseRoundModeVal(v));
    } else if (k == "pcsx2_ee_clamp") { SetEEClamp(v == "None" ? 0 : v == "Extra + Preserve Sign" ? 2 : v == "Full" ? 3 : 1);
    } else if (k == "pcsx2_ee_recompiler") { g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "EnableEE", b);
    } else if (k == "pcsx2_ee_cache") { g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "EnableEECache", b);
    } else if (k == "pcsx2_ee_waitloop") { g_base_settings.SetBoolValue("EmuCore/Speedhacks", "WaitLoop", b);
    } else if (k == "pcsx2_ee_intc") { g_base_settings.SetBoolValue("EmuCore/Speedhacks", "IntcStat", b);
    } else if (k == "pcsx2_ee_fastmem") { g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "EnableFastmem", b);
    } else if (k == "pcsx2_ee_tlb_miss") { g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "PauseOnTLBMiss", b);
    } else if (k == "pcsx2_extra_mem") { g_base_settings.SetBoolValue("EmuCore/CPU", "ExtraMemory", b);
    } else if (k == "pcsx2_vu0_round") { g_base_settings.SetIntValue("EmuCore/CPU", "VU0.Roundmode", ParseRoundModeVal(v));
    } else if (k == "pcsx2_vu1_round") { g_base_settings.SetIntValue("EmuCore/CPU", "VU1.Roundmode", ParseRoundModeVal(v));
    } else if (k == "pcsx2_vu0_clamp") { SetVU0Clamp(v == "None" ? 0 : v == "Extra" ? 2 : v == "Extra + Preserve Sign" ? 3 : 1);
    } else if (k == "pcsx2_vu1_clamp") { SetVU1Clamp(v == "None" ? 0 : v == "Extra" ? 2 : v == "Extra + Preserve Sign" ? 3 : 1);
    } else if (k == "pcsx2_vu0_recompiler") { g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "EnableVU0", b);
    } else if (k == "pcsx2_vu1_recompiler") { g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "EnableVU1", b);
    } else if (k == "pcsx2_vu_flag_hack") { g_base_settings.SetBoolValue("EmuCore/Speedhacks", "vuFlagHack", b);
    } else if (k == "pcsx2_instant_vu1") { g_base_settings.SetBoolValue("EmuCore/Speedhacks", "vu1Instant", b);
    } else if (k == "pcsx2_iop_recompiler") { g_base_settings.SetBoolValue("EmuCore/CPU/Recompiler", "EnableIOP", b);
    } else if (k == "pcsx2_game_fixes") { g_base_settings.SetBoolValue("EmuCore", "EnableGameFixes", b);
    } else if (k == "pcsx2_patches") { g_base_settings.SetBoolValue("EmuCore", "EnablePatches", b);
    } else if (k == "pcsx2_ss_method") { g_base_settings.SetIntValue("EmuCore", "SavestateCompressionType", v == "Uncompressed" ? 0 : v == "Deflate" ? 1 : 2);
    } else if (k == "pcsx2_ss_level") { g_base_settings.SetIntValue("EmuCore", "SavestateCompressionRatio", v == "Low" ? 0 : v == "High" ? 2 : v == "VeryHigh" ? 3 : 1);
    } else if (k == "pcsx2_ss_backup") { g_base_settings.SetBoolValue("EmuCore", "BackupSavestate", b);
    } else if (k == "pcsx2_ss_shutdown") { g_base_settings.SetBoolValue("EmuCore", "SaveStateOnShutdown", b);
    } else if (k == "pcsx2_pine_enable") { g_base_settings.SetBoolValue("EmuCore", "EnablePINE", b);
    } else if (k == "pcsx2_pine_slot") { g_base_settings.SetIntValue("EmuCore", "PINESlot", std::atoi(value));
    } else if (k == "vyper_bios_file") {
        g_base_settings.SetStringValue("Filenames", "BIOS", std::string(v).c_str());
        fprintf(stderr, "[VYPER-PCSX2] Selected BIOS -> %s\n", v.empty() ? "<Auto>" : std::string(v).c_str());
    }
    if (VMManager::HasValidVM()) {
        Host::RunOnCPUThread([]() {
            if (VMManager::HasValidVM()) { FlushDownloadTextureOnGSThread(); VMManager::ApplySettings(); }
        }, false);
    }
    return true;
}

VYPER_API float vyper_get_display_aspect(void) { return g_display_aspect.load(); }

VYPER_API size_t vyper_serialize_size(void) { return 0; }
VYPER_API bool vyper_serialize(void *, size_t) { return false; }
VYPER_API bool vyper_unserialize(const void *, size_t) { return false; }

VYPER_API bool vyper_get_memory(int32_t region, void **out_ptr, size_t *out_size) {
    if (!out_ptr || !out_size || region != VYPER_MEM_SYSTEM_RAM || !eeMem) return false;
    *out_ptr = eeMem->Main;
    *out_size = Ps2MemSize::ExposedRam;
    return true;
}
} // extern "C"
