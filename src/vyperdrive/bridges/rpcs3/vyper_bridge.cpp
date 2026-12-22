#include "stdafx.h"
#include "vyper_core.h"

#include "Emu/Audio/AudioBackend.h"
#include "Emu/Audio/Cubeb/CubebBackend.h"
#include "Emu/Audio/Cubeb/cubeb_enumerator.h"
#include "Emu/Audio/Null/NullAudioBackend.h"
#include "Emu/Audio/Null/null_enumerator.h"
#ifdef HAVE_FAUDIO
#include "Emu/Audio/FAudio/FAudioBackend.h"
#include "Emu/Audio/FAudio/faudio_enumerator.h"
#endif
#include "Emu/Cell/PPUThread.h"
#include "Emu/Memory/vm_ptr.h"
#include "Emu/Cell/ErrorCodes.h"
#include "Emu/Cell/Modules/cellPad.h"
#include "Emu/IdManager.h"
#include "Emu/Io/Null/NullKeyboardHandler.h"
#include "Emu/Io/Null/NullMouseHandler.h"
#include "Emu/Io/Null/null_camera_handler.h"
#include "Emu/Io/Null/null_music_handler.h"
#include "Emu/RSX/Core/RSXRendererFactory.h"
#include "Emu/RSX/GSFrameBase.h"
#include "util/video_provider.h"
extern atomic_t<recording_mode> g_recording_mode;
#include "Emu/System.h"
#include "Emu/emu_callbacks.h"
#include "Emu/system_config.h"
#include "Emu/system_utils.hpp"
#include "Input/pad_thread.h"
#include "Emu/Io/pad_config.h"
#include "Utilities/Thread.h"

#include <X11/Xlib.h>
#include <vulkan/vulkan.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <memory>
#include <mutex>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

cfg_input_configurations g_cfg_input_configs;
std::string g_input_config_override;

[[noreturn]] void report_fatal_error(std::string_view text, bool, bool) {
    fprintf(stderr, "[RPCS3-FATAL] %.*s\n", static_cast<int>(text.size()), text.data()); fflush(stderr);
    std::abort();
}

void qt_events_aware_op(int repeat_duration_ms, std::function<bool()> wrapped_op) {
    while (wrapped_op && !wrapped_op()) {
        std::this_thread::sleep_for(std::chrono::milliseconds(std::max(1, repeat_duration_ms)));
    }
}

namespace pad
{
    atomic_t<pad_thread*> g_pad_thread = nullptr;
    shared_mutex g_pad_mutex;
    std::string g_title_id;
    atomic_t<bool> g_enabled{true};
    atomic_t<bool> g_reset{false};
    atomic_t<bool> g_started{false};
    atomic_t<bool> g_home_menu_requested{false};
}

pad_thread::pad_thread(void* curthread, void* curwindow, std::string_view title_id)
    : m_curthread(curthread), m_curwindow(curwindow) {
    pad::g_title_id = title_id;
    pad::g_pad_thread = this;
    Init();
    pad::g_started = true;
}

pad_thread::~pad_thread() {
    pad::g_started = false;
    pad::g_pad_thread = nullptr;
}

void pad_thread::Init() {
    std::unique_lock lock(pad::g_pad_mutex);
    m_info.now_connect = 2;
    m_info.system_info = 0;

    static constexpr std::pair<u32, u32> kBtns[] = {
        {CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_CROSS},
        {CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_SQUARE},
        {CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_SELECT},
        {CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_START},
        {CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_UP},
        {CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_DOWN},
        {CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_LEFT},
        {CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_RIGHT},
        {CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_CIRCLE},
        {CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_TRIANGLE},
        {CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_L1},
        {CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_R1},
        {CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_L2},
        {CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_R2},
        {CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_L3},
        {CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_R3},
    };
    static constexpr u32 kSticks[] = {
        CELL_PAD_BTN_OFFSET_ANALOG_LEFT_X,
        CELL_PAD_BTN_OFFSET_ANALOG_LEFT_Y,
        CELL_PAD_BTN_OFFSET_ANALOG_RIGHT_X,
        CELL_PAD_BTN_OFFSET_ANALOG_RIGHT_Y,
    };

    for (u32 i = 0; i < CELL_PAD_MAX_PORT_NUM; ++i) {
        const u32 status = (i < 2) ? (CELL_PAD_STATUS_CONNECTED | CELL_PAD_STATUS_ASSIGN_CHANGES) : CELL_PAD_STATUS_DISCONNECTED;
        m_pads_connected[i] = (i < 2);
        auto p = std::make_shared<Pad>(
            pad_handler::null, i, status,
            CELL_PAD_CAPABILITY_PS3_CONFORMITY | CELL_PAD_CAPABILITY_PRESS_MODE,
            CELL_PAD_DEV_TYPE_STANDARD);
        for (const auto& [off, code] : kBtns) {
            p->m_buttons.emplace_back(off, std::vector<std::set<u32>>{}, code);
            p->m_buttons_external.push_back(ButtonExternal{off, code, 0, false});
        }
        for (size_t s = 0; s < 4; ++s) {
            p->m_sticks[s] = AnalogStick(kSticks[s], {}, {});
            p->m_sticks_external[s] = AnalogStickExternal{kSticks[s], 128};
        }
        m_pads[i] = std::move(p);
    }
}

void pad_thread::operator()() {
    while (thread_ctrl::state() != thread_state::aborting) {
        std::this_thread::sleep_for(std::chrono::milliseconds(16));
    }
}

void pad_thread::SetRumble(u32, u8, u8) {}
void pad_thread::SetIntercepted(bool intercepted) {
    if (intercepted) m_info.system_info |= CELL_PAD_INFO_INTERCEPTED;
    else m_info.system_info &= ~CELL_PAD_INFO_INTERCEPTED;
}
s32 pad_thread::AddLddPad() { return -1; }
void pad_thread::UnregisterLddPad(u32) {}
void pad_thread::open_home_menu() {}
void pad_thread::set_target_window(void* window) { m_curwindow = window; }

static VyperHostCallbacks g_cbs{};
static VyperInitConfig g_init_cfg{};
static std::string g_system_dir;
static std::string g_save_dir;

static std::atomic<bool> g_running{false};
static std::atomic<float> g_display_aspect{16.0f / 9.0f};
static std::mutex g_frame_mtx;
static std::condition_variable g_frame_cv;
static uint64_t g_frame_seq = 0;
static std::vector<uint32_t> g_frame_staging;

struct VyperLogListener final : logs::listener {
    void log(u64, const logs::message& msg, std::string_view prefix, std::string_view text) override {
        if (msg <= logs::level::notice) {
            fprintf(stderr, "[RPCS3-%d] %.*s: %.*s\n",
                static_cast<int>(static_cast<logs::level>(msg)),
                static_cast<int>(prefix.size()), prefix.data(),
                static_cast<int>(text.size()), text.data());
        }
    }
};
static VyperLogListener g_vyper_log_listener;
static std::unique_ptr<logs::listener> g_rpcs3_file_log;

static std::mutex g_pad_mtx;
static std::array<VyperPadState, 4> g_latest_pads{};

static std::once_flag g_x11_threads_once;

static const VyperOptionDesc g_options[] = {
    {"rpcs3_ppu_decoder", "PPU Decoder", "CPU", "LLVM", "LLVM|Interpreter", VYPER_OPT_ENUM, 0, 0, 1},
    {"rpcs3_spu_decoder", "SPU Decoder", "CPU", "LLVM", "LLVM|ASMJIT|Interpreter (static)|Interpreter (dynamic)", VYPER_OPT_ENUM, 0, 0, 1},
    {"rpcs3_spu_xfloat", "SPU XFloat Accuracy", "CPU", "Approximate", "Accurate|Approximate|Relaxed|Inaccurate", VYPER_OPT_ENUM, 0, 0, 1},
    {"rpcs3_spu_block_size", "SPU Block Size", "CPU", "Safe", "Safe|Mega|Giga", VYPER_OPT_ENUM, 0, 0, 1},
    {"rpcs3_preferred_spu_threads", "Preferred SPU Threads (0=Auto)", "CPU", "0", "0|1|2|3|4|5|6", VYPER_OPT_ENUM, 0, 6, 1},
    {"rpcs3_spu_loop_detection", "SPU Loop Detection", "CPU", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"rpcs3_llvm_precompilation", "LLVM Precompilation", "CPU", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"rpcs3_renderer", "Graphics Renderer", "GPU", "Vulkan", "Vulkan|OpenGL|Null", VYPER_OPT_ENUM, 0, 0, 1},
    {"rpcs3_aspect", "Aspect Ratio", "GPU", "16:9", "Stretch|16:9|4:3", VYPER_OPT_ENUM, 0, 0, 1},
    {"rpcs3_res_scale", "Resolution Scale (%)", "GPU", "100", "50|75|100|150|200|300", VYPER_OPT_ENUM, 0, 0, 1},
    {"rpcs3_frame_limit", "Framelimit", "GPU", "60", "Auto|Off|30|50|60|120|Display Rate|PS3|Infinite", VYPER_OPT_ENUM, 0, 0, 1},
    {"rpcs3_vsync", "Vertical Sync (VSync)", "GPU", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"rpcs3_shader_mode", "Shader Mode", "GPU", "Async + Interpreter", "Recompiler|Async Recompiler|Async + Interpreter|Interpreter Only", VYPER_OPT_ENUM, 0, 0, 1},
    {"rpcs3_shader_precision", "Shader Quality", "GPU", "High", "Ultra|High|Low|Auto", VYPER_OPT_ENUM, 0, 0, 1},
    {"rpcs3_msaa", "Anti-Aliasing (MSAA)", "GPU", "Auto", "Auto|Disabled", VYPER_OPT_ENUM, 0, 0, 1},
    {"rpcs3_aniso", "Anisotropic Filter", "GPU", "0", "0|2|4|8|16", VYPER_OPT_ENUM, 0, 16, 1},
    {"rpcs3_output_scaling", "Output Scaling", "GPU", "Bilinear", "Nearest|Bilinear|FSR", VYPER_OPT_ENUM, 0, 0, 1},
    {"rpcs3_rcas_strength", "RCAS Sharpening (%)", "GPU", "50", "0|25|50|75|100", VYPER_OPT_ENUM, 0, 100, 1},
    {"rpcs3_write_color_buffers", "Write Color Buffers", "GPU", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"rpcs3_read_color_buffers", "Read Color Buffers", "GPU", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"rpcs3_write_depth_buffer", "Write Depth Buffer", "GPU", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"rpcs3_read_depth_buffer", "Read Depth Buffer", "GPU", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"rpcs3_strict_rendering", "Strict Rendering Mode", "GPU", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"rpcs3_multithreaded_rsx", "Multithreaded RSX", "GPU", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"rpcs3_audio_renderer", "Audio Out", "Audio", "Cubeb", "Cubeb|Null", VYPER_OPT_ENUM, 0, 0, 1},
    {"rpcs3_audio_volume", "Master Volume (%)", "Audio", "100", "0|25|50|75|100|125|150|200", VYPER_OPT_ENUM, 0, 200, 1},
    {"rpcs3_audio_buffering", "Enable Buffering", "Audio", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"rpcs3_audio_buffer_ms", "Audio Buffer Duration (ms)", "Audio", "100", "20|34|50|75|100|150|200", VYPER_OPT_ENUM, 0, 250, 1},
    {"rpcs3_audio_time_stretching", "Enable Time Stretching", "Audio", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"rpcs3_rsx_fifo_accuracy", "RSX FIFO Accuracy", "Advanced", "Atomic", "Fast|Atomic|Atomic Ordered|As PS3", VYPER_OPT_ENUM, 0, 0, 1},
    {"rpcs3_sleep_timers", "Sleep Timers Accuracy", "Advanced", "As Host", "As Host|Usleep Only|All Timers", VYPER_OPT_ENUM, 0, 0, 1},
    {"rpcs3_clocks_scale", "Clocks Scale (%)", "Advanced", "100", "50|75|100|125|150|200", VYPER_OPT_ENUM, 0, 200, 1},
    {"rpcs3_vblank_rate", "VBlank Frequency (Hz)", "Advanced", "60", "30|50|60|120", VYPER_OPT_ENUM, 0, 120, 1},
};

class VyperGSFrame final : public GSFrameBase {
public:
    Display* m_dpy = nullptr;
    VyperGSFrame(int w, int h) : m_w(w), m_h(h) {
        std::call_once(g_x11_threads_once, []() { XInitThreads(); });
        m_dpy = XOpenDisplay(nullptr);
        if (m_dpy) {
            int scr = DefaultScreen(m_dpy);
            XSetWindowAttributes swa{};
            swa.override_redirect = True;
            m_win = XCreateWindow(m_dpy, RootWindow(m_dpy, scr), -32000, -32000,
                                  static_cast<unsigned int>(m_w), static_cast<unsigned int>(m_h), 0,
                                  CopyFromParent, InputOutput, CopyFromParent, CWOverrideRedirect, &swa);
            XMapWindow(m_dpy, m_win);
            XSync(m_dpy, False);
        }
    }

    ~VyperGSFrame() override {
        if (m_dpy && m_win && renderer() != video_renderer::vulkan) {
            XDestroyWindow(m_dpy, m_win);
            XCloseDisplay(m_dpy);
        }
        m_dpy = nullptr;
        m_win = 0;
    }

    void close() override {}
    void reset() override {}
    video_renderer renderer() const override { return g_cfg.video.renderer.get(); }

    bool shown() override { return true; }
    void hide() override {}
    void show() override {}
    void toggle_fullscreen() override {}

    void delete_context(draw_context_t) override {}
    draw_context_t make_context() override { return nullptr; }
    void set_current(draw_context_t) override {}
    void flip(draw_context_t, bool = false) override {
        static uint64_t s_flips = 0;
        if ((s_flips++ % 60) == 0) {
            fprintf(stderr, "[VYPER-RPCS3] GSFrame::flip #%llu (g_recording_mode=%d)\n",
                static_cast<unsigned long long>(s_flips), static_cast<int>(g_recording_mode.load()));
        }
    }

    int client_width() override { return m_w; }
    int client_height() override { return m_h; }
    f64 client_display_rate() override { return 59.94; }
    bool has_alpha() override { return false; }

    display_handle_t handle() const override {
        return std::make_pair(m_dpy, static_cast<unsigned long>(m_win));
    }

    bool can_consume_frame() const override { return true; }

    void present_frame(std::vector<u8>&& data, u32 pitch, u32 width, u32 height, bool is_bgra) const override {
        if (!g_cbs.on_video_frame || data.empty() || width == 0 || height == 0) return;
        const size_t px_count = static_cast<size_t>(width) * height;
        if (data.size() < static_cast<size_t>(pitch) * height) return;

        g_frame_staging.resize(px_count);
        for (u32 y = 0; y < height; ++y) {
            const uint32_t* row_in = reinterpret_cast<const uint32_t*>(data.data() + static_cast<size_t>(y) * pitch);
            uint32_t* row_out = g_frame_staging.data() + static_cast<size_t>(y) * width;
            if (is_bgra) {
                std::memcpy(row_out, row_in, static_cast<size_t>(width) * 4);
            } else {
                for (u32 x = 0; x < width; ++x) {
                    const uint32_t rgba = row_in[x];
                    row_out[x] = (rgba & 0xFF00FF00u) | ((rgba & 0x000000FFu) << 16) | ((rgba & 0x00FF0000u) >> 16);
                }
            }
        }

        static uint64_t s_dbg_frames = 0;
        if ((s_dbg_frames++ % 60) == 0) {
            fprintf(stderr, "[VYPER-RPCS3] present_frame #%llu: %ux%u is_bgra=%d px0=0x%08x\n",
                static_cast<unsigned long long>(s_dbg_frames), width, height, is_bgra ? 1 : 0,
                g_frame_staging.empty() ? 0u : g_frame_staging[0]);
        }
        g_cbs.on_video_frame(g_frame_staging.data(), width, height, width * 4, 0, g_cbs.user_data);
        {
            std::lock_guard<std::mutex> lk(g_frame_mtx);
            ++g_frame_seq;
        }
        g_frame_cv.notify_one();
    }

    void take_screenshot(std::vector<u8>&& sshot_data, u32 sshot_width, u32 sshot_height, bool is_bgra) override {
        present_frame(std::move(sshot_data), sshot_width * 4, sshot_width, sshot_height, is_bgra);
    }

    void update_title(double = 0.0) override {}

private:
    int m_w = 1280;
    int m_h = 720;
    Window m_win = 0;
};

static void SyncPadsToRPCS3() {
    auto* pt = pad::get_pad_thread(true);
    if (!pt) return;

    std::array<VyperPadState, 4> pads{};
    {
        std::lock_guard<std::mutex> lk(g_pad_mtx);
        pads = g_latest_pads;
    }

    std::lock_guard pad_lock(pad::g_pad_mutex);
    auto& rpcs3_pads = pt->GetPads();
    for (size_t i = 0; i < rpcs3_pads.size() && i < 4; ++i) {
        auto& pad = rpcs3_pads[i];
        if (!pad) continue;
        const VyperPadState& st = pads[i];

        auto set_btn = [&](u32 offset, u32 mask, bool pressed, u16 analog_val = 255) {
            const u16 val = pressed ? analog_val : 0;
            for (auto& btn : pad->m_buttons) {
                if (btn.m_offset == offset && btn.m_outKeyCode == mask) {
                    btn.m_pressed = pressed;
                    btn.m_value = val;
                }
            }
            for (auto& btn : pad->m_buttons_external) {
                if (btn.m_offset == offset && btn.m_outKeyCode == mask) {
                    btn.m_pressed = pressed;
                    btn.m_value = val;
                }
            }
        };

        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_CROSS,    (st.buttons & (1u << 0)) != 0);
        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_SQUARE,   (st.buttons & (1u << 1)) != 0);
        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_SELECT,   (st.buttons & (1u << 2)) != 0);
        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_START,    (st.buttons & (1u << 3)) != 0);
        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_UP,       (st.buttons & (1u << 4)) != 0);
        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_DOWN,     (st.buttons & (1u << 5)) != 0);
        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_LEFT,     (st.buttons & (1u << 6)) != 0);
        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_RIGHT,    (st.buttons & (1u << 7)) != 0);
        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_CIRCLE,   (st.buttons & (1u << 8)) != 0);
        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_TRIANGLE, (st.buttons & (1u << 9)) != 0);
        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_L1,       (st.buttons & (1u << 10)) != 0);
        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_R1,       (st.buttons & (1u << 11)) != 0);
        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_L2,       (st.buttons & (1u << 12)) != 0 || st.l2 > 32, st.l2 > 32 ? st.l2 : 255);
        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL2, CELL_PAD_CTRL_R2,       (st.buttons & (1u << 13)) != 0 || st.r2 > 32, st.r2 > 32 ? st.r2 : 255);
        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_L3,       (st.buttons & (1u << 14)) != 0);
        set_btn(CELL_PAD_BTN_OFFSET_DIGITAL1, CELL_PAD_CTRL_R3,       (st.buttons & (1u << 15)) != 0);

        auto norm_stick = [](int16_t v) -> u16 {
            const int scaled = (static_cast<int>(v) + 32768) >> 8;
            return static_cast<u16>(std::clamp(scaled, 0, 255));
        };

        for (size_t s = 0; s < 4; ++s) {
            u16 val = 128;
            switch (pad->m_sticks[s].m_offset) {
            case CELL_PAD_BTN_OFFSET_ANALOG_LEFT_X:  val = norm_stick(st.lx); break;
            case CELL_PAD_BTN_OFFSET_ANALOG_LEFT_Y:  val = norm_stick(st.ly); break;
            case CELL_PAD_BTN_OFFSET_ANALOG_RIGHT_X: val = norm_stick(st.rx); break;
            case CELL_PAD_BTN_OFFSET_ANALOG_RIGHT_Y: val = norm_stick(st.ry); break;
            default: break;
            }
            pad->m_sticks[s].m_value = val;
            pad->m_sticks_external[s].m_value = val;
        }
    }
}

extern "C" {

VYPER_API void vyper_get_system_info(VyperSystemInfo* out_info) {
    if (!out_info) return;
    out_info->abi_version = VYPER_ABI_VERSION;
    out_info->core_name = "RPCS3 (VyperNative)";
    out_info->core_version = "upstream";
    out_info->extensions = "iso|bin|elf|self";
    out_info->supported_gfx_apis = (1u << VYPER_GFX_VK) | (1u << VYPER_GFX_GL);
    out_info->supports_savestates = false;
    out_info->bottom_left_origin = false;
}

VYPER_API const VyperOptionDesc* vyper_get_options(size_t* out_count) {
    if (out_count) *out_count = std::size(g_options);
    return g_options;
}

VYPER_API const char* vyper_get_option_description(const char* key) {
    if (!key) return nullptr;
    const std::string_view k(key);
    if (k == "rpcs3_ppu_decoder") return "PPU execution engine (LLVM recompiler is fastest).";
    if (k == "rpcs3_spu_decoder") return "SPU execution engine (LLVM is fastest; ASMJIT compiles faster).";
    if (k == "rpcs3_spu_xfloat") return "SPU float accuracy vs speed tradeoff.";
    if (k == "rpcs3_spu_block_size") return "Size of compiled SPU blocks (Safe is most compatible).";
    if (k == "rpcs3_preferred_spu_threads") return "Host threads dedicated to SPU tasks (0 = Auto).";
    if (k == "rpcs3_spu_loop_detection") return "Yields SPU threads stuck in spin-wait loops.";
    if (k == "rpcs3_llvm_precompilation") return "Precompiles PPU/SPU LLVM modules at boot.";
    if (k == "rpcs3_renderer") return "Selects the RSX graphics backend (Vulkan recommended).";
    if (k == "rpcs3_aspect") return "Sets the output display aspect ratio in VyperDrive.";
    if (k == "rpcs3_res_scale") return "Scales internal 3D rendering resolution relative to 1280x720.";
    if (k == "rpcs3_frame_limit") return "Caps emulated frame rate.";
    if (k == "rpcs3_shader_mode") return "Shader compilation mode (Async + Interpreter reduces stutter).";
    if (k == "rpcs3_aniso") return "Overrides anisotropic texture filtering (0 = Auto).";
    if (k == "rpcs3_output_scaling") return "Filter used when scaling final image (FSR enables RCAS).";
    if (k == "rpcs3_rcas_strength") return "FidelityFX CAS sharpening strength when using FSR.";
    if (k == "rpcs3_write_color_buffers") return "Required by some games for post-processing/depth effects at higher GPU cost.";
    if (k == "rpcs3_read_color_buffers") return "Reads RSX color buffers back to CPU memory (slow, fixes some effects).";
    if (k == "rpcs3_write_depth_buffer") return "Writes depth buffer back to guest memory for games that read it.";
    if (k == "rpcs3_read_depth_buffer") return "Reads depth buffer back to CPU memory.";
    if (k == "rpcs3_strict_rendering") return "Disables some resolution/scaling optimizations for accuracy.";
    if (k == "rpcs3_multithreaded_rsx") return "Offloads RSX command processing to a separate thread.";
    if (k == "rpcs3_rsx_fifo_accuracy") return "RSX FIFO synchronization accuracy (Atomic is default).";
    if (k == "rpcs3_sleep_timers") return "Host sleep timer accuracy mode.";
    if (k == "rpcs3_clocks_scale") return "Scales emulated CPU clocks (100% = stock speed).";
    if (k == "rpcs3_vblank_rate") return "VBlank interrupt frequency (60 Hz = standard).";
    return nullptr;
}

VYPER_API float vyper_get_display_aspect(void) {
    return g_display_aspect.load();
}

VYPER_API bool vyper_init(const VyperHostCallbacks* cbs, const VyperInitConfig* cfg) {
    if (cbs) g_cbs = *cbs;
    if (cfg) {
        g_init_cfg = *cfg;
        g_system_dir = cfg->system_dir ? cfg->system_dir : ".";
        g_save_dir = cfg->save_dir ? cfg->save_dir : ".";
    }

    const std::string rpcs3_sys = g_system_dir + "/rpcs3";
    const std::string rpcs3_sav = g_save_dir + "/rpcs3";
    std::error_code ec;
    std::filesystem::create_directories(rpcs3_sys, ec);
    std::filesystem::create_directories(rpcs3_sav, ec);

    const std::string rpcs3_sys_slash = rpcs3_sys + "/";
    const std::string rpcs3_sav_slash = rpcs3_sav + "/";
    setenv("RPCS3_CONFIG_DIR", rpcs3_sys_slash.c_str(), 1);
    setenv("RPCS3_CACHE_DIR", rpcs3_sav_slash.c_str(), 1);

    g_emu_callbacks.get_gs_frame = []() -> std::unique_ptr<GSFrameBase> {
        return std::make_unique<VyperGSFrame>(1280, 720);
    };
    g_emu_callbacks.close_gs_frame = []() {};
    g_emu_callbacks.init_gs_render = [](utils::serial* ar) {
        rsx::create_render_thread(ar);
    };
    g_emu_callbacks.init_kb_handler = []() {
        g_fxo->init<KeyboardHandlerBase, NullKeyboardHandler>(Emu.DeserialManager());
    };
    g_emu_callbacks.init_mouse_handler = []() {
        g_fxo->init<MouseHandlerBase, NullMouseHandler>(Emu.DeserialManager());
    };
    g_emu_callbacks.init_pad_handler = [](std::string_view title_id) {
        g_fxo->init<named_thread<pad_thread>>(nullptr, nullptr, title_id);
        for (int i = 0; i < 100 && !pad::g_started; ++i) {
            std::this_thread::sleep_for(std::chrono::milliseconds(5));
        }
    };
    g_emu_callbacks.get_camera_handler = []() -> std::shared_ptr<camera_handler_base> {
        return std::make_shared<null_camera_handler>();
    };
    g_emu_callbacks.get_music_handler = []() -> std::shared_ptr<music_handler_base> {
        return std::make_shared<null_music_handler>();
    };
    g_emu_callbacks.get_audio = []() -> std::shared_ptr<AudioBackend> {
        std::shared_ptr<AudioBackend> res = std::make_shared<CubebBackend>();
        if (!res->Initialized()) {
            res = std::make_shared<NullAudioBackend>();
        }
        return res;
    };
    g_emu_callbacks.get_audio_enumerator = [](u64 renderer) -> std::shared_ptr<audio_device_enumerator> {
        if (static_cast<audio_renderer>(renderer) == audio_renderer::cubeb) {
            return std::make_shared<cubeb_enumerator>();
        }
        return std::make_shared<null_enumerator>();
    };
    g_emu_callbacks.on_run = [](bool) { g_running = true; };
    g_emu_callbacks.on_pause = []() {};
    g_emu_callbacks.on_resume = []() {};
    g_emu_callbacks.on_stop = []() { g_running = false; };
    g_emu_callbacks.on_ready = []() {};
    g_emu_callbacks.on_missing_fw = []() {};
    g_emu_callbacks.on_emulation_stop_no_response = [](std::shared_ptr<atomic_t<bool>>, int) {};
    g_emu_callbacks.on_save_state_progress = [](std::shared_ptr<atomic_t<bool>>, stx::shared_ptr<utils::serial>, stx::atomic_ptr<std::string>*, std::shared_ptr<void>) {};
    g_emu_callbacks.enable_disc_eject = [](bool) {};
    g_emu_callbacks.enable_disc_insert = [](bool) {};
    g_emu_callbacks.handle_taskbar_progress = [](s32, s32) {};
    g_emu_callbacks.update_emu_settings = []() {};
    g_emu_callbacks.save_emu_settings = []() {};
    g_emu_callbacks.replace_gs_frame = []() -> std::unique_ptr<GSFrameBase> {
        return std::make_unique<VyperGSFrame>(1280, 720);
    };
    g_emu_callbacks.get_localized_string = [](localized_string_id, const char* fallback) -> std::string {
        return fallback ? fallback : "";
    };
    g_emu_callbacks.get_localized_u32string = [](localized_string_id, const char* fallback) -> std::u32string {
        std::u32string out;
        if (fallback) {
            for (const char* c = fallback; *c; ++c) out.push_back(static_cast<char32_t>(*c));
        }
        return out;
    };
    g_emu_callbacks.get_localized_setting = [](const cfg::_base*, u32) -> std::string { return {}; };
    g_emu_callbacks.get_photo_path = [](std::string_view) -> std::string { return {}; };
    g_emu_callbacks.play_sound = [](const std::string&, std::optional<f32>) {};
    g_emu_callbacks.get_image_info = [](const std::string&, std::string&, s32&, s32&, s32&) -> bool { return false; };
    g_emu_callbacks.get_scaled_image = [](const std::string&, s32, s32, s32&, s32&, u8*, bool) -> bool { return false; };
    g_emu_callbacks.get_font_dirs = []() -> std::vector<std::string> {
        return {"/usr/share/fonts"};
    };
    g_emu_callbacks.on_install_pkgs = [](const std::vector<std::string>&, bool) -> bool { return false; };
    g_emu_callbacks.add_breakpoint = [](u32) {};
    g_emu_callbacks.display_sleep_control_supported = []() -> bool { return false; };
    g_emu_callbacks.enable_display_sleep = [](bool) {};
    g_emu_callbacks.check_microphone_permissions = []() {};
    g_emu_callbacks.enable_gamemode = [](bool) {};
    g_emu_callbacks.get_database_config = [](const std::string&) -> std::string { return {}; };
    g_emu_callbacks.try_to_quit = [](bool, std::function<void()>) -> bool {
        return false;
    };
    g_emu_callbacks.call_from_main_thread = [](std::function<void()> func, atomic_t<u32>* wake_up) {
        if (func) func();
        if (wake_up) {
            *wake_up = 1;
            wake_up->notify_one();
        }
    };

    std::string vk_gpu_name = "Default Vulkan GPU";
    {
        VkApplicationInfo app_info{};
        app_info.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
        app_info.apiVersion = VK_API_VERSION_1_1;
        VkInstanceCreateInfo inst_info{};
        inst_info.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
        inst_info.pApplicationInfo = &app_info;
        VkInstance inst = VK_NULL_HANDLE;
        if (vkCreateInstance(&inst_info, nullptr, &inst) == VK_SUCCESS && inst) {
            uint32_t dev_cnt = 0;
            if (vkEnumeratePhysicalDevices(inst, &dev_cnt, nullptr) == VK_SUCCESS && dev_cnt > 0) {
                std::vector<VkPhysicalDevice> devs(dev_cnt);
                if (vkEnumeratePhysicalDevices(inst, &dev_cnt, devs.data()) == VK_SUCCESS) {
                    VkPhysicalDeviceProperties props{};
                    vkGetPhysicalDeviceProperties(devs[0], &props);
                    if (props.deviceName[0] != '\0') {
                        vk_gpu_name = props.deviceName;
                    }
                }
            }
            vkDestroyInstance(inst, nullptr);
        }
    }

    Emu.SetHasGui(false);
    Emu.SetHeadless(false);
    Emu.SetDefaultRenderer(video_renderer::vulkan);
    Emu.SetDefaultGraphicsAdapter(vk_gpu_name);
    Emu.SetSupportedRenderers({video_renderer::vulkan, video_renderer::opengl, video_renderer::null});
    g_recording_mode = recording_mode::rpcs3;
    Emu.Init();
    g_cfg.video.vsync.set(vsync_mode::full);
    g_cfg.video.frame_limit.from_string("60");
    if (!g_rpcs3_file_log) {
        g_rpcs3_file_log = logs::make_file_listener(rpcs3_sys + "/RPCS3.log", 64 * 1024 * 1024);
        logs::listener::add(&g_vyper_log_listener);
    }
    rpcs3::utils::configure_logs(true);
    return true;
}

VYPER_API void vyper_shutdown(void) {
    g_recording_mode = recording_mode::stopped;
    if (!Emu.IsStopped(true)) {
        Emu.Kill(false);
    }
    for (int i = 0; i < 1000 && (!Emu.IsStopped(true) || g_running.load() || pad::g_started.load()); ++i) {
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
    Emulator::CleanUp();
}

VYPER_API bool vyper_load_game(const char* path, VyperAVInfo* out_av) {
    if (!path || !*path) return false;
    static bool s_had_boot = false;
    vyper_unload_game();
    if (s_had_boot) {
        g_cfg.video.vsync.set(vsync_mode::full);
        g_cfg.video.frame_limit.from_string("60");
    }
    fprintf(stderr, "[VYPER-RPCS3] pre-BootGame s_had_boot=%d\n", int(s_had_boot));
    s_had_boot = true;

    g_recording_mode = recording_mode::rpcs3;
    const game_boot_result res = Emu.BootGame(path, "", true);
    if (res != game_boot_result::no_errors) {
        fprintf(stderr, "[VYPER-RPCS3] BootGame failed (code=%d) for %s\n", static_cast<int>(res), path);
        if (g_cbs.on_log) g_cbs.on_log(3, "RPCS3 BootGame failed (check PS3 firmware in system/rpcs3/dev_flash)", g_cbs.user_data);
        return false;
    }

    if (out_av) {
        out_av->base_width = 1280;
        out_av->base_height = 720;
        out_av->max_width = 3840;
        out_av->max_height = 2160;
        out_av->aspect_ratio = g_display_aspect.load();
        out_av->fps = 59.94;
        out_av->sample_rate = 48000.0;
    }
    return true;
}

VYPER_API void vyper_unload_game(void) {
    g_recording_mode = recording_mode::stopped;
    if (!Emu.IsStopped(true)) {
        Emu.Kill(false);
    }
    for (int i = 0; i < 1000 && (!Emu.IsStopped(true) || g_running.load() || pad::g_started.load()); ++i) {
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
    fprintf(stderr, "[VYPER-RPCS3] unload: stopped, calling close_gs_frame\n");
    g_emu_callbacks.close_gs_frame();
    {
        std::lock_guard<std::mutex> lk(g_frame_mtx);
        g_frame_staging.clear();
    }
    fprintf(stderr, "[VYPER-RPCS3] unload: done\n");
}

VYPER_API void vyper_reset(void) {
    Emu.Restart(true, true);
}

VYPER_API void vyper_step_frame(void) {
    SyncPadsToRPCS3();
    std::unique_lock<std::mutex> lk(g_frame_mtx);
    const uint64_t cur = g_frame_seq;
    g_frame_cv.wait_for(lk, std::chrono::milliseconds(16), [&]() { return g_frame_seq != cur; });
}

VYPER_API void vyper_set_paused(bool paused) {
    if (paused) Emu.Pause();
    else Emu.Resume();
}

VYPER_API void vyper_set_pad(int32_t port, const VyperPadState* state) {
    if (!state || port < 0 || port >= 4) return;
    std::lock_guard<std::mutex> lk(g_pad_mtx);
    g_latest_pads[port] = *state;
}

VYPER_API bool vyper_set_option(const char* key, const char* value) {
    if (!key || !value) return false;
    const std::string_view k(key), v(value);

    if (k == "rpcs3_ppu_decoder") {
        g_cfg.core.ppu_decoder.set(v == "Interpreter" ? ppu_decoder_type::_static : ppu_decoder_type::llvm);
    } else if (k == "rpcs3_spu_decoder") {
        if (v == "ASMJIT") g_cfg.core.spu_decoder.set(spu_decoder_type::asmjit);
        else if (v == "Interpreter (static)") g_cfg.core.spu_decoder.set(spu_decoder_type::_static);
        else if (v == "Interpreter (dynamic)") g_cfg.core.spu_decoder.set(spu_decoder_type::dynamic);
        else g_cfg.core.spu_decoder.set(spu_decoder_type::llvm);
    } else if (k == "rpcs3_spu_xfloat") {
        if (v == "Accurate") g_cfg.core.spu_xfloat_accuracy.set(xfloat_accuracy::accurate);
        else if (v == "Relaxed") g_cfg.core.spu_xfloat_accuracy.set(xfloat_accuracy::relaxed);
        else if (v == "Inaccurate") g_cfg.core.spu_xfloat_accuracy.set(xfloat_accuracy::inaccurate);
        else g_cfg.core.spu_xfloat_accuracy.set(xfloat_accuracy::approximate);
    } else if (k == "rpcs3_spu_block_size") {
        if (v == "Mega") g_cfg.core.spu_block_size.set(spu_block_size_type::mega);
        else if (v == "Giga") g_cfg.core.spu_block_size.set(spu_block_size_type::giga);
        else g_cfg.core.spu_block_size.set(spu_block_size_type::safe);
    } else if (k == "rpcs3_preferred_spu_threads") {
        g_cfg.core.preferred_spu_threads.set(std::clamp(std::atoi(value), 0, 6));
    } else if (k == "rpcs3_spu_loop_detection") {
        g_cfg.core.spu_loop_detection.set(v == "true");
    } else if (k == "rpcs3_llvm_precompilation") {
        g_cfg.core.llvm_precompilation.set(v == "true");
    } else if (k == "rpcs3_aspect") {
        g_display_aspect.store(v == "Stretch" ? -1.0f : v == "4:3" ? (4.0f / 3.0f) : (16.0f / 9.0f));
    } else if (k == "rpcs3_renderer") {
        if (v == "OpenGL") g_cfg.video.renderer.set(video_renderer::opengl);
        else if (v == "Null") g_cfg.video.renderer.set(video_renderer::null);
        else g_cfg.video.renderer.set(video_renderer::vulkan);
    } else if (k == "rpcs3_res_scale") {
        g_cfg.video.resolution_scale_percent.set(std::clamp(std::atoi(value), 25, 800));
    } else if (k == "rpcs3_frame_limit") {
        if (v == "Off") g_cfg.video.frame_limit.set(frame_limit_type::none);
        else if (v == "30") g_cfg.video.frame_limit.set(frame_limit_type::_30);
        else if (v == "50") g_cfg.video.frame_limit.set(frame_limit_type::_50);
        else if (v == "60") g_cfg.video.frame_limit.set(frame_limit_type::_60);
        else if (v == "120") g_cfg.video.frame_limit.set(frame_limit_type::_120);
        else if (v == "Display Rate") g_cfg.video.frame_limit.set(frame_limit_type::display_rate);
        else if (v == "PS3") g_cfg.video.frame_limit.set(frame_limit_type::_ps3);
        else if (v == "Infinite") g_cfg.video.frame_limit.set(frame_limit_type::infinite);
        else g_cfg.video.frame_limit.set(frame_limit_type::_auto);
    } else if (k == "rpcs3_vsync") {
        g_cfg.video.vsync.set(v == "true" ? vsync_mode::full : vsync_mode::off);
    } else if (k == "rpcs3_shader_mode") {
        if (v == "Recompiler") g_cfg.video.shadermode.set(shader_mode::recompiler);
        else if (v == "Async Recompiler") g_cfg.video.shadermode.set(shader_mode::async_recompiler);
        else if (v == "Interpreter Only") g_cfg.video.shadermode.set(shader_mode::interpreter_only);
        else g_cfg.video.shadermode.set(shader_mode::async_with_interpreter);
    } else if (k == "rpcs3_shader_precision") {
        if (v == "Ultra") g_cfg.video.shader_precision.set(gpu_preset_level::ultra);
        else if (v == "Low") g_cfg.video.shader_precision.set(gpu_preset_level::low);
        else if (v == "Auto") g_cfg.video.shader_precision.set(gpu_preset_level::_auto);
        else g_cfg.video.shader_precision.set(gpu_preset_level::high);
    } else if (k == "rpcs3_msaa") {
        g_cfg.video.antialiasing_level.set(v == "Disabled" ? msaa_level::none : msaa_level::_auto);
    } else if (k == "rpcs3_aniso") {
        g_cfg.video.anisotropic_level_override.set(static_cast<u64>(std::clamp(std::atoi(value), 0, 16)));
    } else if (k == "rpcs3_output_scaling") {
        if (v == "Nearest") g_cfg.video.output_scaling.set(output_scaling_mode::nearest);
        else if (v == "FSR") g_cfg.video.output_scaling.set(output_scaling_mode::fsr);
        else g_cfg.video.output_scaling.set(output_scaling_mode::bilinear);
    } else if (k == "rpcs3_rcas_strength") {
        g_cfg.video.rcas_sharpening_intensity.set(static_cast<u64>(std::clamp(std::atoi(value), 0, 100)));
    } else if (k == "rpcs3_write_color_buffers") {
        g_cfg.video.write_color_buffers.set(v == "true");
    } else if (k == "rpcs3_read_color_buffers") {
        g_cfg.video.read_color_buffers.set(v == "true");
    } else if (k == "rpcs3_write_depth_buffer") {
        g_cfg.video.write_depth_buffer.set(v == "true");
    } else if (k == "rpcs3_read_depth_buffer") {
        g_cfg.video.read_depth_buffer.set(v == "true");
    } else if (k == "rpcs3_strict_rendering") {
        g_cfg.video.strict_rendering_mode.set(v == "true");
    } else if (k == "rpcs3_multithreaded_rsx") {
        g_cfg.video.multithreaded_rsx.set(v == "true");
    } else if (k == "rpcs3_audio_renderer") {
        g_cfg.audio.renderer.set(v == "Null" ? audio_renderer::null : audio_renderer::cubeb);
    } else if (k == "rpcs3_audio_volume") {
        g_cfg.audio.volume.set(std::clamp(std::atoi(value), 0, 200));
    } else if (k == "rpcs3_audio_buffering") {
        g_cfg.audio.enable_buffering.set(v == "true");
    } else if (k == "rpcs3_audio_buffer_ms") {
        g_cfg.audio.desired_buffer_duration.set(std::clamp(std::atoi(value), 4, 250));
    } else if (k == "rpcs3_audio_time_stretching") {
        g_cfg.audio.enable_time_stretching.set(v == "true");
    } else if (k == "rpcs3_rsx_fifo_accuracy") {
        if (v == "Fast") g_cfg.core.rsx_fifo_accuracy.set(rsx_fifo_mode::fast);
        else if (v == "Atomic Ordered") g_cfg.core.rsx_fifo_accuracy.set(rsx_fifo_mode::atomic_ordered);
        else if (v == "As PS3") g_cfg.core.rsx_fifo_accuracy.set(rsx_fifo_mode::as_ps3);
        else g_cfg.core.rsx_fifo_accuracy.set(rsx_fifo_mode::atomic);
    } else if (k == "rpcs3_sleep_timers") {
        if (v == "Usleep Only") g_cfg.core.sleep_timers_accuracy.set(sleep_timers_accuracy_level::_usleep);
        else if (v == "All Timers") g_cfg.core.sleep_timers_accuracy.set(sleep_timers_accuracy_level::_all_timers);
        else g_cfg.core.sleep_timers_accuracy.set(sleep_timers_accuracy_level::_as_host);
    } else if (k == "rpcs3_clocks_scale") {
        g_cfg.core.clocks_scale.set(std::clamp(std::atoi(value), 10, 3000));
    } else if (k == "rpcs3_vblank_rate") {
        g_cfg.video.vblank_rate.set(std::clamp(std::atoi(value), 1, 6000));
    }
    return true;
}

VYPER_API size_t vyper_serialize_size(void) { return 0; }
VYPER_API bool vyper_serialize(void*, size_t) { return false; }
VYPER_API bool vyper_unserialize(const void*, size_t) { return false; }
VYPER_API bool vyper_get_memory(int32_t, void**, size_t*) { return false; }

} // extern "C"
