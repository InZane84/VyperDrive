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
#include <fstream>
#include <future>
#include <vector>

static VyperHostCallbacks g_cbs{};
static VyperInitConfig g_cfg{};
static MemorySettingsInterface g_base_settings;
static MemorySettingsInterface g_secrets_settings;
static std::atomic<bool> g_running{false};
static std::thread g_cpu_thread;
static std::mutex g_frame_mtx;
static std::condition_variable g_frame_cv;
static uint64_t g_frame_seq = 0;
static std::vector<u32> g_frame_staging;
static std::array<int, 24> g_ds2_binds{};

static const VyperOptionDesc g_options[] = {
    {"pcsx2_renderer", "GS Renderer", "Video", "OpenGL", "OpenGL|Vulkan|Software|Auto", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_upscale", "Internal Resolution", "Video", "2", "1|2|3|4|5|6|8", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_aspect", "Aspect Ratio", "Video", "Auto 4:3/16:9", "Stretch|Auto 4:3/16:9|4:3|16:9", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_deinterlace", "Deinterlacing", "Video", "Automatic", "Automatic|None|Weave tff|Weave bff|Bob tff|Bob bff|Blend tff|Blend bff|Adaptive tff|Adaptive bff", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_bilinear", "Texture Filtering", "Video", "Bilinear (PS2)", "Nearest|Bilinear (Forced)|Bilinear (PS2)|Bilinear (Forced excluding sprite)", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_aniso", "Anisotropic Filtering", "Video", "4", "1|2|4|8|16", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_blending", "Blending Accuracy", "Video", "Basic", "Minimum|Basic|Medium|High|Full|Maximum", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_hw_download", "Hardware Download Mode", "Video", "Accurate", "Accurate|Disable Readbacks|Unsynchronized|Disabled", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_fxaa", "FXAA Anti-Aliasing", "Video", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_widescreen", "Widescreen Patches", "Enhancements", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_no_interlace", "No-Interlacing Patches", "Enhancements", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_fast_boot", "Fast Boot (Skip BIOS Intro)", "System", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_mtvu", "MTVU (Multi-Threaded VU1)", "Speedhacks", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_ee_rate", "EE Cycle Rate", "Speedhacks", "0", "-3|-2|-1|0|1|2|3", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_ee_skip", "EE Cycle Skip", "Speedhacks", "0", "0|1|2|3", VYPER_OPT_ENUM, 0, 0, 1},
    {"pcsx2_osd", "On-Screen Messages", "UI", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pcsx2_audio_backend", "Audio Backend", "Audio", "SDL", "SDL|Cubeb", VYPER_OPT_ENUM, 0, 0, 1},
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

void ReportInfoAsync(const std::string_view, const std::string_view message) {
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
void BeginPresentFrame() {
    if (!g_cbs.on_video_frame || !g_gs_device) return;
    GSTexture* tex = g_gs_device->GetCurrent();
    if (!tex) return;
    const u32 w = static_cast<u32>(tex->GetWidth());
    const u32 h = static_cast<u32>(tex->GetHeight());
    if (w == 0 || h == 0) return;

    auto dl_tex = g_gs_device->CreateDownloadTexture(w, h, tex->GetFormat());
    if (!dl_tex) return;
    const GSVector4i rc(0, 0, static_cast<int>(w), static_cast<int>(h));
    dl_tex->CopyFromTexture(rc, tex, rc, 0, true);
    dl_tex->Flush();
    if (dl_tex->Map(rc)) {
        const u8* src_ptr = dl_tex->GetMapPointer();
        const u32 src_pitch = dl_tex->GetMapPitch();
        g_frame_staging.resize(static_cast<size_t>(w) * h);
        for (u32 y = 0; y < h; y++) {
            const u32* row_in = reinterpret_cast<const u32*>(src_ptr + static_cast<size_t>(y) * src_pitch);
            u32* row_out = g_frame_staging.data() + static_cast<size_t>(y) * w;
            for (u32 x = 0; x < w; x++) {
                const u32 rgba = row_in[x];
                row_out[x] = (rgba & 0xFF00FF00u) | ((rgba & 0x000000FFu) << 16) | ((rgba & 0x00FF0000u) >> 16);
            }
        }
        dl_tex->Unmap();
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
void ReleaseRenderWindow() {}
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
        set_axis(20, 21, state.rx);
        set_axis(22, 23, state.ry);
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

VYPER_API const VyperOptionDesc* vyper_get_options(size_t *out_count) {
    if (out_count) *out_count = sizeof(g_options) / sizeof(g_options[0]);
    return g_options;
}

VYPER_API bool vyper_init(const VyperHostCallbacks *cbs, const VyperInitConfig *cfg) {
    if (cbs) g_cbs = *cbs;
    if (cfg) g_cfg = *cfg;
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
    return true;
}


static void StopAndJoinVM() {
    if (VMManager::HasValidVM()) {
        VMManager::SetState(VMState::Stopping);
    }
    if (g_cpu_thread.joinable()) {
        g_cpu_thread.join();
    }
}

VYPER_API void vyper_shutdown(void) {
    StopAndJoinVM();
}

VYPER_API bool vyper_load_game(const char *path, VyperAVInfo *out_av) {
    StopAndJoinVM();
    std::string rom_str(path ? path : "");
    std::atomic<int> init_state{0};
    g_cpu_thread = std::thread([rom_str, &init_state]() {
        Host::g_cpu_thread_id = std::this_thread::get_id();
        Host::g_cpu_thread_active = true;
        if (!VMManager::Internal::CPUThreadInitialize()) {
            fprintf(stderr, "[VYPER-PCSX2] CPUThreadInitialize() failed\n");
            Host::g_cpu_thread_active = false;
            Host::g_cpu_thread_id = std::thread::id{};
            init_state = -1;
            return;
        }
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
            Host::g_cpu_thread_active = false;
            Host::g_cpu_thread_id = std::thread::id{};
            VMManager::Internal::CPUThreadShutdown();
            init_state = -1;
            return;
        }
        g_base_settings.SetBoolValue("EmuCore", "EnableFastBoot", prev_fast_boot);
        Log::SetConsoleOutputLevel(LOGLEVEL_DEV);
        fprintf(stderr, "[VYPER-PCSX2] VM Running! Serial=%s Bios=%s\n",
            VMManager::GetDiscSerial().c_str(),
            g_base_settings.GetStringValue("Filenames", "BIOS", "<auto>").c_str());
        g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowMessages", true);
        VMManager::ApplySettings();
        VMManager::SetState(VMState::Running);
        init_state = 1;
        for (;;) {
            const VMState st = VMManager::GetState();
            if (st == VMState::Running) {
                Host::PumpMessagesOnCPUThread();
                VMManager::Execute();
                fprintf(stderr, "[VYPER-PCSX2] Execute() yielded, VMState=%d\n", static_cast<int>(VMManager::GetState()));
            } else if (st == VMState::Paused) {
                Host::PumpMessagesOnCPUThread();
                std::this_thread::sleep_for(std::chrono::milliseconds(5));
            } else if (st == VMState::Resetting) {
                fprintf(stderr, "[VYPER-PCSX2] VMManager::Reset()\n");
                VMManager::Reset();
            } else {
                fprintf(stderr, "[VYPER-PCSX2] Exiting VM loop, VMState=%d\n", static_cast<int>(st));
                break;
            }
        }
        Host::PumpMessagesOnCPUThread();
        Host::g_cpu_thread_active = false;
        VMManager::Shutdown(false);
        Host::g_cpu_thread_id = std::thread::id{};
        VMManager::Internal::CPUThreadShutdown();
    });
    while (init_state.load() == 0) std::this_thread::sleep_for(std::chrono::milliseconds(5));
    if (init_state.load() < 0) { if (g_cpu_thread.joinable()) g_cpu_thread.join(); return false; }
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

VYPER_API bool vyper_set_option(const char *key, const char *value) {
    if (!key || !value) return false;
    const std::string_view k(key), v(value);
    if (k == "pcsx2_renderer") {
        g_base_settings.SetIntValue("EmuCore/GS", "Renderer", v == "Vulkan" ? 14 : v == "Software" ? 13 : v == "Auto" ? -1 : 12);
    } else if (k == "pcsx2_upscale") { g_base_settings.SetIntValue("EmuCore/GS", "upscale_multiplier", std::atoi(value));
    } else if (k == "pcsx2_aspect") { g_base_settings.SetStringValue("EmuCore/GS", "AspectRatio", v == "Stretch" ? "Stretch" : v == "4:3" ? "4:3" : v == "16:9" ? "16:9" : "Auto 4:3/3:2");
    } else if (k == "pcsx2_deinterlace") {
        static constexpr const char* kD[] = {"Automatic","None","Weave tff","Weave bff","Bob tff","Bob bff","Blend tff","Blend bff","Adaptive tff","Adaptive bff"};
        for (int i = 0; i < 10; i++) if (v == kD[i]) g_base_settings.SetIntValue("EmuCore/GS", "deinterlace_mode", i);
    } else if (k == "pcsx2_bilinear") {
        static constexpr const char* kF[] = {"Nearest","Bilinear (Forced)","Bilinear (PS2)","Bilinear (Forced excluding sprite)"};
        for (int i = 0; i < 4; i++) if (v == kF[i]) g_base_settings.SetIntValue("EmuCore/GS", "filter", i);
    } else if (k == "pcsx2_aniso") { g_base_settings.SetIntValue("EmuCore/GS", "MaxAnisotropy", std::atoi(value));
    } else if (k == "pcsx2_blending") {
        static constexpr const char* kB[] = {"Minimum","Basic","Medium","High","Full","Maximum"};
        for (int i = 0; i < 6; i++) if (v == kB[i]) g_base_settings.SetIntValue("EmuCore/GS", "accurate_blending_unit", i);
    } else if (k == "pcsx2_hw_download") {
        static constexpr const char* kH[] = {"Accurate","Disable Readbacks","Unsynchronized","Disabled"};
        for (int i = 0; i < 4; i++) if (v == kH[i]) g_base_settings.SetIntValue("EmuCore/GS", "HWDownloadMode", i);
    } else if (k == "pcsx2_fxaa") { g_base_settings.SetBoolValue("EmuCore/GS", "fxaa", v == "true");
    } else if (k == "pcsx2_widescreen") { g_base_settings.SetBoolValue("EmuCore", "EnableWideScreenPatches", v == "true");
    } else if (k == "pcsx2_no_interlace") { g_base_settings.SetBoolValue("EmuCore", "EnableNoInterlacingPatches", v == "true");
    } else if (k == "pcsx2_fast_boot") { g_base_settings.SetBoolValue("EmuCore", "EnableFastBoot", v == "true");
    } else if (k == "pcsx2_mtvu") { g_base_settings.SetBoolValue("EmuCore/Speedhacks", "vuThread", v == "true");
    } else if (k == "pcsx2_ee_rate") { g_base_settings.SetIntValue("EmuCore/Speedhacks", "EECycleRate", std::atoi(value));
    } else if (k == "pcsx2_ee_skip") { g_base_settings.SetIntValue("EmuCore/Speedhacks", "EECycleSkip", std::atoi(value));
    } else if (k == "pcsx2_osd") { g_base_settings.SetBoolValue("EmuCore/GS", "OsdShowMessages", v == "true");
    } else if (k == "pcsx2_audio_backend") { g_base_settings.SetStringValue("SPU2/Output", "Backend", v == "Cubeb" ? "Cubeb" : "SDL");
    } else if (k == "vyper_bios_file") {
        g_base_settings.SetStringValue("Filenames", "BIOS", std::string(v).c_str());
        fprintf(stderr, "[VYPER-PCSX2] Selected BIOS -> %s\n", v.empty() ? "<Auto>" : std::string(v).c_str());
    }
    if (VMManager::HasValidVM()) {
        Host::RunOnCPUThread([]() {
            if (VMManager::HasValidVM()) VMManager::ApplySettings();
        }, false);
    }
    return true;
}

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
