// SPDX-License-Identifier: MIT
// Copyright (c) 2026 InZane84

#include "vyper_core.h"

#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <dlfcn.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <map>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

static VyperHostCallbacks g_cbs{};
static VyperInitConfig g_cfg{};
static std::string g_system_dir;
static std::string g_save_dir;

static bool g_py_owned = false;
static PyObject* g_pyboy_cls = nullptr;
static PyObject* g_win_event = nullptr;
static PyObject* g_io_mod = nullptr;
static PyObject* g_pyboy_inst = nullptr;

// Core option state
static std::string g_cgb_mode = "auto";
static bool g_bootrom_enable = false;
static bool g_sgb_border = false;
static bool g_fast_mode = false;
static int g_frameskip = 0;
static std::string g_rtc_mode = "System Clock";
static bool g_auto_sram = true;

static std::string g_dmg_palette = "Default";
static std::string g_cgb_palette = "Default";
static bool g_cgb_color_correct = false;
static bool g_layer_bg = true;
static bool g_layer_win = true;
static bool g_layer_obj = true;

static bool g_sound_emulated = true;
static int g_sound_volume = 100;
static int g_sound_sample_rate = 48000;
static bool g_apu_ch1 = true;
static bool g_apu_ch2 = true;
static bool g_apu_ch3 = true;
static bool g_apu_ch4 = true;

static std::string g_mem_region_mode = "WRAM (8 KB)";
static std::string g_cgb_speed_override = "Auto";
static bool g_randomize_ram = false;
static bool g_serial_irq = false;
static std::string g_log_level = "ERROR";
static std::string g_bios_file;

static std::string g_loaded_rom;
static std::string g_symbols_path;
static std::string g_gameshark_codes;
static std::filesystem::path g_ram_file_path;
static std::filesystem::path g_rtc_file_path;
static bool g_paused = false;
static bool g_tick_has_sound_arg = true;
static std::string g_cart_title;
using VyperHookCB = void (*)(uint16_t, uint16_t, uint16_t, uint16_t, uint16_t, uint16_t, void*);
struct HookEntry { VyperHookCB cb; void* user; int32_t bank; uint16_t addr; };
static std::map<uint32_t, HookEntry> g_hooks;
static uint32_t g_prev_buttons = 0;
static uint64_t g_tick_counter = 0;

static std::vector<uint32_t> g_video_staging;
static std::vector<int16_t> g_audio_staging;
static std::vector<uint8_t> g_state_staging;
static std::vector<uint8_t> g_sys_mem_staging;
static std::vector<uint8_t> g_sys_mem_shadow;
static long g_sys_mem_base_addr = 0xC000;
static bool g_sys_mem_readonly = false;
static std::vector<uint8_t> g_vram_staging;
static std::array<uint8_t, 352> g_gb_telemetry{};
static std::vector<uint8_t> g_save_ram_staging;
static bool g_save_ram_exposed = false;

static const VyperOptionDesc g_options[] = {
    // Emulation
    {"pyboy_cgb", "Hardware Mode", "Emulation", "auto", "auto|true|false", VYPER_OPT_ENUM, 0, 0, 1},
    {"pyboy_bootrom", "Enable Boot ROM", "Emulation", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pyboy_fast_mode", "Fast Mode", "Emulation", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pyboy_frameskip", "Frame Skip", "Emulation", "0", "0|1|2|3|4|5", VYPER_OPT_ENUM, 0, 0, 1},
    {"pyboy_rtc_mode", "MBC3 Real-Time Clock", "Emulation", "System Clock", "System Clock|Frozen", VYPER_OPT_ENUM, 0, 0, 1},
    {"pyboy_auto_sram", "Auto-Save Cartridge RAM", "Emulation", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},

    // Video
    {"pyboy_dmg_palette", "DMG Monochrome Palette", "Video", "Default", "Default|DMG Pea Soup|Game Boy Light (EL)|BGB 0.3|Super Game Boy 1A|Grayscale|Classic Green|Pocket|High Contrast|Virtual Boy Red", VYPER_OPT_ENUM, 0, 0, 1},
    {"pyboy_cgb_palette", "CGB Color Palette", "Video", "Default", "Default|Vivid|Pastel", VYPER_OPT_ENUM, 0, 0, 1},
    {"pyboy_cgb_color_correct", "CGB LCD Color Correction", "Video", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pyboy_layer_bg", "Background Layer (BG)", "Video", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pyboy_layer_win", "Window Layer (WIN)", "Video", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pyboy_layer_obj", "Sprite Layer (OBJ)", "Video", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},

    // Audio
    {"pyboy_sound_emulated", "Enable APU Audio", "Audio", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pyboy_sound_volume", "Audio Volume (%)", "Audio", "100", "0|25|50|75|100", VYPER_OPT_ENUM, 0, 0, 1},
    {"pyboy_sound_sample_rate", "Sample Rate (Hz)", "Audio", "48000", "24000|44100|48000", VYPER_OPT_ENUM, 0, 0, 1},
    {"pyboy_apu_ch1", "Channel 1 (Pulse + Sweep)", "Audio", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pyboy_apu_ch2", "Channel 2 (Pulse)", "Audio", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pyboy_apu_ch3", "Channel 3 (Wave Table)", "Audio", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pyboy_apu_ch4", "Channel 4 (Noise)", "Audio", "true", "false|true", VYPER_OPT_BOOL, 0, 1, 1},

    // Advanced
    {"pyboy_mem_region", "Memory Viewer Bus Region", "Advanced", "WRAM (8 KB)", "WRAM (8 KB)|VRAM (8 KB)|OAM Sprites (160 B)|Cartridge SRAM|ROM Bank 0 (16 KB)|I/O & HRAM ($FF00)|Full Bus (64 KB)", VYPER_OPT_ENUM, 0, 0, 1},
    {"pyboy_cgb_speed", "CGB CPU Speed Lock", "Advanced", "Auto", "Auto|Force 1x (4.19 MHz)|Force 2x (8.38 MHz)", VYPER_OPT_ENUM, 0, 0, 1},
    {"pyboy_randomize", "Randomize Power-On RAM", "Advanced", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pyboy_serial_irq", "Interrupt-Based Serial Link", "Advanced", "false", "false|true", VYPER_OPT_BOOL, 0, 1, 1},
    {"pyboy_log_level", "Core Log Level", "Advanced", "ERROR", "ERROR|WARNING|INFO|DEBUG", VYPER_OPT_ENUM, 0, 0, 1},
};

static const std::pair<const char*, const char*> g_opt_descs[] = {
    {"pyboy_cgb", "Selects Game Boy Color (true), original Game Boy (false), or auto-detect from ROM header."},
    {"pyboy_bootrom", "Executes the Nintendo DMG/CGB boot ROM sequence on startup when BIOS files are present."},
    {"pyboy_fast_mode", "Enables PyBoy internal fast-mode optimizations."},
    {"pyboy_frameskip", "Skips LCD rendering every N frames while keeping audio smooth."},
    {"pyboy_rtc_mode", "Controls whether MBC3 Real-Time Clock advances with system time or stays frozen."},
    {"pyboy_auto_sram", "Automatically saves battery-backed cartridge RAM when unloading or resetting a ROM."},
    {"pyboy_dmg_palette", "4-shade color palette applied to monochrome DMG Game Boy games."},
    {"pyboy_cgb_palette", "Color tone preset applied to Game Boy Color palettes."},
    {"pyboy_cgb_color_correct", "Applies GBC LCD subpixel/gamma color correction to tame oversaturated raw RGB colors."},
    {"pyboy_layer_bg", "Live toggle for the Game Boy Background tile layer."},
    {"pyboy_layer_win", "Live toggle for the Game Boy Window HUD/overlay layer."},
    {"pyboy_layer_obj", "Live toggle for the Game Boy Sprite (OBJ) layer."},
    {"pyboy_sound_emulated", "Enables or disables Game Boy APU sound synthesis."},
    {"pyboy_sound_volume", "Master APU output volume (updates live while a game is running)."},
    {"pyboy_sound_sample_rate", "Audio mixer output sample rate in Hz (takes effect on ROM load/reset)."},
    {"pyboy_apu_ch1", "Live mute/unmute toggle for APU Channel 1 (Square wave with frequency sweep)."},
    {"pyboy_apu_ch2", "Live mute/unmute toggle for APU Channel 2 (Square wave)."},
    {"pyboy_apu_ch3", "Live mute/unmute toggle for APU Channel 3 (Programmable 4-bit wave table)."},
    {"pyboy_apu_ch4", "Live mute/unmute toggle for APU Channel 4 (LFSR noise generator)."},
    {"pyboy_mem_region", "Selects which Game Boy bus region is exposed to VyperDrive's Memory Hex Viewer."},
    {"pyboy_cgb_speed", "Forces Game Boy Color CPU clock speed to 1x or 2x double-speed mode."},
    {"pyboy_randomize", "Fills uninitialized RAM with random bytes on cold boot instead of zeroes."},
    {"pyboy_serial_irq", "Uses interrupt-driven link port timing instead of polling."},
    {"pyboy_log_level", "Controls PyBoy internal console logging verbosity."},
};

struct RetroPyBoyEvent {
    uint32_t retro_bit;
    const char* press_attr;
    const char* release_attr;
};

static constexpr RetroPyBoyEvent kPadMap[] = {
    {0, "PRESS_BUTTON_B", "RELEASE_BUTTON_B"},
    {2, "PRESS_BUTTON_SELECT", "RELEASE_BUTTON_SELECT"},
    {3, "PRESS_BUTTON_START", "RELEASE_BUTTON_START"},
    {4, "PRESS_ARROW_UP", "RELEASE_ARROW_UP"},
    {5, "PRESS_ARROW_DOWN", "RELEASE_ARROW_DOWN"},
    {6, "PRESS_ARROW_LEFT", "RELEASE_ARROW_LEFT"},
    {7, "PRESS_ARROW_RIGHT", "RELEASE_ARROW_RIGHT"},
    {8, "PRESS_BUTTON_A", "RELEASE_BUTTON_A"},
};

static void LogPyError(const char* prefix) {
    if (!PyErr_Occurred()) return;
    PyObject* exc = PyErr_GetRaisedException();
    PyErr_SetRaisedException(exc);
    PyErr_Print();
    if (g_cbs.on_log) g_cbs.on_log(3, prefix, g_cbs.user_data);
}

static bool IsCgbMode();

static PyObject* MakeQuadTuple(uint32_t c0, uint32_t c1, uint32_t c2, uint32_t c3) {
    return Py_BuildValue("(IIII)", c0, c1, c2, c3);
}

static PyObject* BuildDmgPaletteObj(std::string_view name) {
    if (name == "DMG Pea Soup") return MakeQuadTuple(0x8BAC0F, 0x779A0D, 0x306230, 0x0F380F);
    if (name == "Game Boy Light (EL)") return MakeQuadTuple(0x4EE2C0, 0x36B398, 0x1D6E5E, 0x0B332C);
    if (name == "BGB 0.3") return MakeQuadTuple(0xE0F8D0, 0x88C070, 0x346856, 0x081820);
    if (name == "Super Game Boy 1A") return MakeQuadTuple(0xF8E8C8, 0xD89048, 0xA82820, 0x301850);
    if (name == "Grayscale") return MakeQuadTuple(0xFFFFFF, 0xAAAAAA, 0x555555, 0x000000);
    if (name == "Classic Green") return MakeQuadTuple(0x9BBC0F, 0x8BAC0F, 0x306230, 0x0F380F);
    if (name == "Pocket") return MakeQuadTuple(0xC4CFA1, 0x8B956D, 0x4D533C, 0x1F1F1F);
    if (name == "High Contrast") return MakeQuadTuple(0xF8F8F8, 0xA8A8A8, 0x505050, 0x080808);
    if (name == "Virtual Boy Red") return MakeQuadTuple(0xFF1E1E, 0xA80000, 0x520000, 0x0C0000);
    return nullptr;
}

static PyObject* BuildCgbPaletteObj(std::string_view name) {
    if (name == "Vivid") {
        return Py_BuildValue("(NNN)",
            MakeQuadTuple(0xFFFFFF, 0x7BFF31, 0x0063C5, 0x000000),
            MakeQuadTuple(0xFFFFFF, 0xFF8484, 0x943A3A, 0x000000),
            MakeQuadTuple(0xFFFFFF, 0xFFAD63, 0x833100, 0x000000));
    }
    if (name == "Pastel") {
        return Py_BuildValue("(NNN)",
            MakeQuadTuple(0xFFF7E4, 0x98D8AA, 0x5B8FB9, 0x1B2430),
            MakeQuadTuple(0xFFF7E4, 0xF3B664, 0xB85C38, 0x1B2430),
            MakeQuadTuple(0xFFF7E4, 0xB983FF, 0x6F38C5, 0x1B2430));
    }
    return nullptr;
}

static bool GetDmgPaletteColors(std::string_view name, uint32_t out[4]) {
    if (name == "DMG Pea Soup") { out[0]=0x8BAC0F; out[1]=0x779A0D; out[2]=0x306230; out[3]=0x0F380F; return true; }
    if (name == "Game Boy Light (EL)") { out[0]=0x4EE2C0; out[1]=0x36B398; out[2]=0x1D6E5E; out[3]=0x0B332C; return true; }
    if (name == "BGB 0.3") { out[0]=0xE0F8D0; out[1]=0x88C070; out[2]=0x346856; out[3]=0x081820; return true; }
    if (name == "Super Game Boy 1A") { out[0]=0xF8E8C8; out[1]=0xD89048; out[2]=0xA82820; out[3]=0x301850; return true; }
    if (name == "Grayscale") { out[0]=0xFFFFFF; out[1]=0xAAAAAA; out[2]=0x555555; out[3]=0x000000; return true; }
    if (name == "Classic Green") { out[0]=0x9BBC0F; out[1]=0x8BAC0F; out[2]=0x306230; out[3]=0x0F380F; return true; }
    if (name == "Pocket") { out[0]=0xC4CFA1; out[1]=0x8B956D; out[2]=0x4D533C; out[3]=0x1F1F1F; return true; }
    if (name == "High Contrast") { out[0]=0xF8F8F8; out[1]=0xA8A8A8; out[2]=0x505050; out[3]=0x080808; return true; }
    if (name == "Virtual Boy Red") { out[0]=0xFF1E1E; out[1]=0xA80000; out[2]=0x520000; out[3]=0x0C0000; return true; }
    return false;
}

static uint32_t CorrectCgbPixel(uint32_t r8, uint32_t g8, uint32_t b8) {
    // Pokefan531 / Gambatte-style GBC LCD subpixel color matrix
    const double r = std::pow(r8 / 255.0, 2.2);
    const double g = std::pow(g8 / 255.0, 2.2);
    const double b = std::pow(b8 / 255.0, 2.2);
    const double nr = std::clamp((26.0 * r + 4.0 * g + 2.0 * b) / 32.0, 0.0, 1.0);
    const double ng = std::clamp((1.0 * r + 24.0 * g + 7.0 * b) / 32.0, 0.0, 1.0);
    const double nb = std::clamp((6.0 * r + 4.0 * g + 22.0 * b) / 32.0, 0.0, 1.0);
    const uint32_t or8 = static_cast<uint32_t>(std::pow(nr, 1.0 / 2.2) * 255.0 + 0.5);
    const uint32_t og8 = static_cast<uint32_t>(std::pow(ng, 1.0 / 2.2) * 255.0 + 0.5);
    const uint32_t ob8 = static_cast<uint32_t>(std::pow(nb, 1.0 / 2.2) * 255.0 + 0.5);
    return 0xFF000000u | (or8 << 16) | (og8 << 8) | ob8;
}

static uint8_t ReadMemByte(long addr) {
    PyObject* mem = PyObject_GetAttrString(g_pyboy_inst, "memory");
    if (!mem) { PyErr_Clear(); return 0; }
    uint8_t val = 0;
    PyObject* key = PyLong_FromLong(addr);
    PyObject* item = PyObject_GetItem(mem, key);
    Py_DECREF(key);
    if (item) {
        val = static_cast<uint8_t>(PyLong_AsUnsignedLong(item) & 0xFF);
        Py_DECREF(item);
    }
    PyErr_Clear();
    Py_DECREF(mem);
    return val;
}

static void WriteMemByte(long addr, uint8_t val) {
    PyObject* mem = PyObject_GetAttrString(g_pyboy_inst, "memory");
    if (!mem) { PyErr_Clear(); return; }
    PyObject* key = PyLong_FromLong(addr);
    PyObject* vobj = PyLong_FromLong(val);
    PyObject_SetItem(mem, key, vobj);
    Py_DECREF(key);
    Py_DECREF(vobj);
    PyErr_Clear();
    Py_DECREF(mem);
}

static void ApplyLiveHardwareOverrides() {
    if (!g_pyboy_inst) return;

    // 1. Live LCDC layer toggles via I/O register $FF40 (Bit 0=BG, Bit 1=OBJ, Bit 5=WIN)
    if (!g_layer_bg || !g_layer_win || !g_layer_obj) {
        uint8_t lcdc = ReadMemByte(0xFF40);
        if (!g_layer_bg) lcdc &= ~0x01u;
        if (!g_layer_obj) lcdc &= ~0x02u;
        if (!g_layer_win) lcdc &= ~0x20u;
        WriteMemByte(0xFF40, lcdc);
    }

    // 2. Live APU channel mute via I/O register $FF25 (NR51: bits 0..3 = CH1..4 R, bits 4..7 = CH1..4 L)
    if (!g_apu_ch1 || !g_apu_ch2 || !g_apu_ch3 || !g_apu_ch4) {
        uint8_t nr51 = ReadMemByte(0xFF25);
        if (!g_apu_ch1) nr51 &= ~0x11u;
        if (!g_apu_ch2) nr51 &= ~0x22u;
        if (!g_apu_ch3) nr51 &= ~0x44u;
        if (!g_apu_ch4) nr51 &= ~0x88u;
        WriteMemByte(0xFF25, nr51);
    }

    // 3. CGB KEY1 ($FF4D) speed override
    if (g_cgb_speed_override != "Auto") {
        uint8_t key1 = ReadMemByte(0xFF4D);
        const bool is_2x = (key1 & 0x80u) != 0;
        const bool want_2x = (g_cgb_speed_override == "Force 2x (8.38 MHz)");
        if (is_2x != want_2x) {
            WriteMemByte(0xFF4D, static_cast<uint8_t>((key1 & 0x7Eu) | 0x01u));
        }
    }

    PyErr_Clear();
}

static std::string ResolveRomPathMaybeZip(const char* raw_path) {
    std::filesystem::path p(raw_path);
    std::string ext = p.extension().string();
    std::transform(ext.begin(), ext.end(), ext.begin(), ::tolower);
    if (ext != ".zip") return p.string();

    PyObject* zf_mod = PyImport_ImportModule("zipfile");
    if (!zf_mod) {
        LogPyError("zipfile import");
        return p.string();
    }

    std::string extracted_path = p.string();
    PyObject* zf = PyObject_CallMethod(zf_mod, "ZipFile", "ss", p.c_str(), "r");
    if (zf) {
        PyObject* names = PyObject_CallMethod(zf, "namelist", nullptr);
        if (names && PyList_Check(names)) {
            const Py_ssize_t n = PyList_Size(names);
            for (Py_ssize_t i = 0; i < n; ++i) {
                PyObject* item = PyList_GetItem(names, i);
                const char* cname = PyUnicode_AsUTF8(item);
                if (!cname) continue;
                std::string entry(cname);
                std::string low = entry;
                std::transform(low.begin(), low.end(), low.begin(), ::tolower);
                if (low.ends_with(".gb") || low.ends_with(".gbc")) {
                    const char* home = std::getenv("HOME");
                    std::filesystem::path out_dir =
                        std::filesystem::path(home ? home : "/tmp") / ".cache" / "vyperdrive" / "pyboy_build" / "extracted";
                    std::error_code ec;
                    std::filesystem::create_directories(out_dir, ec);
                    PyObject* res = PyObject_CallMethod(zf, "extract", "ss", entry.c_str(), out_dir.c_str());
                    if (res) {
                        extracted_path = (out_dir / entry).string();
                        Py_DECREF(res);
                    }
                    break;
                }
            }
        }
        Py_XDECREF(names);
        PyObject* close_res = PyObject_CallMethod(zf, "close", nullptr);
        Py_XDECREF(close_res);
        Py_DECREF(zf);
    }
    Py_DECREF(zf_mod);
    LogPyError("zip extract");
    return extracted_path;
}

static void FlushSysMemToPyBoy() {
    if (!g_pyboy_inst || g_sys_mem_readonly || g_sys_mem_staging.empty() || g_sys_mem_staging.size() != g_sys_mem_shadow.size()) return;
    if (std::memcmp(g_sys_mem_staging.data(), g_sys_mem_shadow.data(), g_sys_mem_staging.size()) == 0) return;

    PyObject* mem = PyObject_GetAttrString(g_pyboy_inst, "memory");
    if (!mem) { PyErr_Clear(); return; }

    for (size_t i = 0; i < g_sys_mem_staging.size(); ++i) {
        if (g_sys_mem_staging[i] != g_sys_mem_shadow[i]) {
            const uint8_t val = g_sys_mem_staging[i];
            g_sys_mem_shadow[i] = val;
            PyObject* k = PyLong_FromLong(g_sys_mem_base_addr + static_cast<long>(i));
            PyObject* v = PyLong_FromLong(val);
            PyObject_SetItem(mem, k, v);
            Py_DECREF(k);
            Py_DECREF(v);
        }
    }
    PyErr_Clear();
    Py_DECREF(mem);
}

static void FlushSaveRamToPyBoy() {
    if (!g_pyboy_inst || !g_save_ram_exposed || g_save_ram_staging.empty()) return;
    PyObject* mem = PyObject_GetAttrString(g_pyboy_inst, "memory");
    if (!mem) { PyErr_Clear(); return; }
    const size_t n = std::min<size_t>(g_save_ram_staging.size(), 0x2000);
    PyObject* slice = PySlice_New(PyLong_FromLong(0xA000), PyLong_FromLong(0xA000 + static_cast<long>(n)), nullptr);
    PyObject* val_bytes = PyBytes_FromStringAndSize(reinterpret_cast<const char*>(g_save_ram_staging.data()), static_cast<Py_ssize_t>(n));
    if (slice && val_bytes) {
        PyObject_SetItem(mem, slice, val_bytes);
    }
    Py_XDECREF(slice);
    Py_XDECREF(val_bytes);
    PyErr_Clear();
    Py_DECREF(mem);
}

static void SyncFrameAndAudio(bool render_video, bool sync_audio = true) {
    if (!g_pyboy_inst) return;

    if (render_video && g_cbs.on_video_frame) {
        PyObject* screen = PyObject_GetAttrString(g_pyboy_inst, "screen");
        if (screen) {
            PyObject* nd = PyObject_GetAttrString(screen, "ndarray");
            if (nd) {
                uint32_t w = 160, h = 144;
                if (PyObject* shape = PyObject_GetAttrString(nd, "shape")) {
                    if (PyTuple_Check(shape) && PyTuple_Size(shape) >= 2) {
                        h = static_cast<uint32_t>(PyLong_AsUnsignedLong(PyTuple_GetItem(shape, 0)));
                        w = static_cast<uint32_t>(PyLong_AsUnsignedLong(PyTuple_GetItem(shape, 1)));
                    }
                    Py_DECREF(shape);
                }
                PyObject* raw_bytes = PyObject_CallMethod(nd, "tobytes", nullptr);
                if (raw_bytes) {
                    char* ptr = nullptr;
                    Py_ssize_t len = 0;
                    const size_t px_count = static_cast<size_t>(w) * h;
                    if (PyBytes_AsStringAndSize(raw_bytes, &ptr, &len) == 0 && len >= static_cast<Py_ssize_t>(px_count * 4)) {
                        g_video_staging.resize(px_count);
                        const auto* rgba = reinterpret_cast<const uint8_t*>(ptr);
                        uint32_t dmg_lut[4]{};
                        const bool apply_dmg = !IsCgbMode() && GetDmgPaletteColors(g_dmg_palette, dmg_lut);
                        for (size_t i = 0; i < px_count; ++i) {
                            const uint32_t r = rgba[i * 4 + 0];
                            const uint32_t g = rgba[i * 4 + 1];
                            const uint32_t b = rgba[i * 4 + 2];
                            if (apply_dmg) {
                                // Map 4 DMG shades live; fall back to luma for CGB-compat colorized DMG games
                                const uint32_t v = (r == g && g == b) ? r : ((77u * r + 150u * g + 29u * b) >> 8);
                                const size_t shade = (v >= 212) ? 0 : (v >= 128) ? 1 : (v >= 42) ? 2 : 3;
                                g_video_staging[i] = 0xFF000000u | dmg_lut[shade];
                            } else if (g_cgb_color_correct) {
                                g_video_staging[i] = CorrectCgbPixel(r, g, b);
                            } else {
                                g_video_staging[i] = 0xFF000000u | (r << 16) | (g << 8) | b;
                            }
                        }
                        g_cbs.on_video_frame(g_video_staging.data(), w, h, w * 4, 0, g_cbs.user_data);
                    }
                    Py_DECREF(raw_bytes);
                }
                Py_DECREF(nd);
            }
            Py_DECREF(screen);
        }
        LogPyError("screen.ndarray");
    }

    if (sync_audio && g_cbs.on_audio_batch) {
        PyObject* sound = PyObject_GetAttrString(g_pyboy_inst, "sound");
        if (sound) {
            PyObject* nd = PyObject_GetAttrString(sound, "ndarray");
            PyObject* head_obj = PyObject_GetAttrString(sound, "raw_buffer_head");
            if (nd) {
                Py_ssize_t head_vals = -1;
                if (head_obj && PyLong_Check(head_obj)) head_vals = PyLong_AsSsize_t(head_obj);
                PyObject* raw_bytes = PyObject_CallMethod(nd, "tobytes", nullptr);
                if (raw_bytes) {
                    char* ptr = nullptr;
                    Py_ssize_t total_len = 0;
                    if (PyBytes_AsStringAndSize(raw_bytes, &ptr, &total_len) == 0) {
                        Py_ssize_t use_bytes = (head_vals > 0 && head_vals <= total_len) ? head_vals : total_len;
                        use_bytes &= ~static_cast<Py_ssize_t>(1);
                        if (use_bytes >= 2) {
                            const size_t total_samples = static_cast<size_t>(use_bytes);
                            const size_t stereo_frames = total_samples / 2;
                            g_audio_staging.resize(total_samples);
                            const auto* s8 = reinterpret_cast<const int8_t*>(ptr);
                            const int32_t vol = std::clamp(g_sound_volume, 0, 100);
                            for (size_t i = 0; i < total_samples; ++i) {
                                const int32_t scaled = (static_cast<int32_t>(s8[i]) * 256 * vol) / 100;
                                g_audio_staging[i] = static_cast<int16_t>(std::clamp(scaled, -32768, 32767));
                            }
                            g_cbs.on_audio_batch(g_audio_staging.data(), stereo_frames, g_cbs.user_data);
                        }
                    }
                    Py_DECREF(raw_bytes);
                }
                Py_DECREF(nd);
            }
            Py_XDECREF(head_obj);
            Py_DECREF(sound);
        }
        LogPyError("sound.ndarray");
    }
}

static void StopPyBoyInstance() {
    if (!g_pyboy_inst) return;
    FlushSaveRamToPyBoy();
    PyObject* ram_out = (g_auto_sram && g_io_mod && !g_ram_file_path.empty()) ? PyObject_CallMethod(g_io_mod, "BytesIO", nullptr) : nullptr;
    PyObject* rtc_out = (g_auto_sram && g_io_mod && !g_rtc_file_path.empty()) ? PyObject_CallMethod(g_io_mod, "BytesIO", nullptr) : nullptr;
    PyObject* res = nullptr;
    if (ram_out && rtc_out) {
        res = PyObject_CallMethod(g_pyboy_inst, "stop", "OOO", Py_True, ram_out, rtc_out);
        if (!res) { PyErr_Clear(); }
    }
    if (!res) {
        res = PyObject_CallMethod(g_pyboy_inst, "stop", "O", g_auto_sram ? Py_True : Py_False);
    }
    auto dump_bio = [](PyObject* bio, const std::filesystem::path& dst) {
        if (!bio || dst.empty()) return;
        PyObject* data = PyObject_CallMethod(bio, "getvalue", nullptr);
        char* ptr = nullptr; Py_ssize_t len = 0;
        if (data && PyBytes_AsStringAndSize(data, &ptr, &len) == 0 && len > 0) {
            std::error_code ec;
            std::filesystem::create_directories(dst.parent_path(), ec);
            if (std::ofstream f(dst, std::ios::binary); f) f.write(ptr, len);
        }
        Py_XDECREF(data);
        PyErr_Clear();
    };
    if (res) { dump_bio(ram_out, g_ram_file_path); dump_bio(rtc_out, g_rtc_file_path); }
    Py_XDECREF(ram_out);
    Py_XDECREF(rtc_out);
    Py_XDECREF(res);
    LogPyError("pyboy.stop");
    g_hooks.clear();
    g_cart_title.clear();
    g_paused = false;
    Py_CLEAR(g_pyboy_inst);
    g_prev_buttons = 0;
    g_save_ram_exposed = false;
    g_save_ram_staging.clear();
}

extern "C" {

VYPER_API void vyper_get_system_info(VyperSystemInfo* out_info) {
    if (!out_info) return;
    out_info->abi_version = VYPER_ABI_VERSION;
    out_info->core_name = "PyBoy (VyperNative)";
    out_info->core_version = "upstream";
    out_info->extensions = "gb|gbc|zip";
    out_info->supported_gfx_apis = (1u << VYPER_GFX_SW);
    out_info->supports_savestates = true;
    out_info->bottom_left_origin = false;
}

VYPER_API const char* vyper_get_option_description(const char* key) {
    if (!key) return nullptr;
    const std::string_view k(key);
    for (const auto& kv : g_opt_descs) {
        if (k == kv.first) return kv.second;
    }
    return nullptr;
}

VYPER_API const VyperOptionDesc* vyper_get_options(size_t* out_count) {
    if (out_count) *out_count = std::size(g_options);
    return g_options;
}

VYPER_API bool vyper_init(const VyperHostCallbacks* cbs, const VyperInitConfig* cfg) {
    if (cbs) g_cbs = *cbs;
    if (cfg) {
        g_cfg = *cfg;
        g_system_dir = cfg->system_dir ? cfg->system_dir : "";
        g_save_dir = cfg->save_dir ? cfg->save_dir : "";
        g_cfg.system_dir = g_system_dir.empty() ? nullptr : g_system_dir.c_str();
        g_cfg.save_dir = g_save_dir.empty() ? nullptr : g_save_dir.c_str();
    }

    if (!Py_IsInitialized()) {
        Py_InitializeEx(0);
        g_py_owned = true;
    }

    PyGILState_STATE gstate = PyGILState_Ensure();

    const std::filesystem::path py_pkg_dir =
        std::filesystem::path(g_cfg.system_dir ? g_cfg.system_dir : ".") / "pyboy" / "runtime";
    PyObject* sys_path = PySys_GetObject("path");
    if (sys_path && std::filesystem::is_directory(py_pkg_dir)) {
        PyObject* path_str = PyUnicode_FromString(py_pkg_dir.c_str());
        if (path_str) {
            PyList_Insert(sys_path, 0, path_str);
            Py_DECREF(path_str);
        }
    }

    PyObject* pyboy_mod = PyImport_ImportModule("pyboy");
    PyObject* utils_mod = PyImport_ImportModule("pyboy.utils");
    g_io_mod = PyImport_ImportModule("io");

    if (!pyboy_mod || !utils_mod || !g_io_mod) {
        LogPyError("Failed to import embedded PyBoy");
        Py_XDECREF(pyboy_mod);
        Py_XDECREF(utils_mod);
        PyGILState_Release(gstate);
        return false;
    }

    g_pyboy_cls = PyObject_GetAttrString(pyboy_mod, "PyBoy");
    g_win_event = PyObject_GetAttrString(utils_mod, "WindowEvent");
    Py_DECREF(pyboy_mod);
    Py_DECREF(utils_mod);

    const bool ok = (g_pyboy_cls != nullptr && g_win_event != nullptr);
    if (!ok) LogPyError("Missing PyBoy or WindowEvent symbols");

    PyGILState_Release(gstate);
    return ok;
}

VYPER_API void vyper_shutdown(void) {
    if (Py_IsInitialized()) {
        PyGILState_STATE gstate = PyGILState_Ensure();
        StopPyBoyInstance();
        Py_CLEAR(g_pyboy_cls);
        Py_CLEAR(g_win_event);
        Py_CLEAR(g_io_mod);
        PyGILState_Release(gstate);
        if (g_py_owned) {
            Py_Finalize();
            g_py_owned = false;
        }
    }
}

VYPER_API bool vyper_load_game(const char* path, VyperAVInfo* out_av) {
    if (!path || !*path || !g_pyboy_cls) return false;

    PyGILState_STATE gstate = PyGILState_Ensure();
    StopPyBoyInstance();
    g_loaded_rom = path;
    g_tick_counter = 0;

    const std::string resolved_rom = ResolveRomPathMaybeZip(path);
    PyObject* args = Py_BuildValue("(s)", resolved_rom.c_str());
    PyObject* kwargs = PyDict_New();
    PyDict_SetItemString(kwargs, "window", PyUnicode_FromString("null"));
    PyDict_SetItemString(kwargs, "no_input", Py_True);
    PyDict_SetItemString(kwargs, "sound_emulated", g_sound_emulated ? Py_True : Py_False);
    PyDict_SetItemString(kwargs, "sound_volume", PyLong_FromLong(g_sound_volume));
    PyDict_SetItemString(kwargs, "sound_sample_rate", PyLong_FromLong(g_sound_sample_rate));
    PyDict_SetItemString(kwargs, "fast_mode", g_fast_mode ? Py_True : Py_False);
    PyDict_SetItemString(kwargs, "randomize", g_randomize_ram ? Py_True : Py_False);
    PyDict_SetItemString(kwargs, "serial_interrupt_based", g_serial_irq ? Py_True : Py_False);
    PyDict_SetItemString(kwargs, "log_level", PyUnicode_FromString(g_log_level.c_str()));

    if (g_cgb_mode == "true") PyDict_SetItemString(kwargs, "cgb", Py_True);
    else if (g_cgb_mode == "false") PyDict_SetItemString(kwargs, "cgb", Py_False);

    if (PyObject* dmg_pal = BuildDmgPaletteObj("Grayscale")) {
        PyDict_SetItemString(kwargs, "color_palette", dmg_pal);
        Py_DECREF(dmg_pal);
    }
    {
        const std::filesystem::path rp(resolved_rom);
        const std::filesystem::path sv_dir = std::filesystem::path(g_cfg.save_dir ? g_cfg.save_dir : ".") / "pyboy";
        std::error_code ec;
        std::filesystem::create_directories(sv_dir, ec);
        g_ram_file_path = sv_dir / (rp.stem().string() + ".ram");
        g_rtc_file_path = sv_dir / (rp.stem().string() + ".rtc");
        auto load_bio = [&](const std::filesystem::path& src, const char* kw) {
            if (!g_io_mod || !std::filesystem::is_regular_file(src, ec)) return;
            std::ifstream f(src, std::ios::binary);
            std::string buf((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
            if (buf.empty()) return;
            if (PyObject* bio = PyObject_CallMethod(g_io_mod, "BytesIO", "y#", buf.data(), static_cast<Py_ssize_t>(buf.size()))) {
                PyDict_SetItemString(kwargs, kw, bio);
                Py_DECREF(bio);
            }
        };
        load_bio(g_ram_file_path, "ram_file");
        load_bio(g_rtc_file_path, "rtc_file");

        std::filesystem::path sym_p = !g_symbols_path.empty() ? std::filesystem::path(g_symbols_path) : (rp.parent_path() / (rp.stem().string() + ".sym"));
        if (std::filesystem::is_regular_file(sym_p, ec)) {
            PyObject* sp = PyUnicode_FromString(sym_p.c_str());
            if (sp) { PyDict_SetItemString(kwargs, "symbols", sp); Py_DECREF(sp); }
        }
        if (!g_gameshark_codes.empty()) {
            PyObject* lst = PyList_New(0);
            size_t i = 0;
            while (i < g_gameshark_codes.size()) {
                size_t j = g_gameshark_codes.find_first_of("|;,", i);
                std::string code = g_gameshark_codes.substr(i, j == std::string::npos ? j : j - i);
                auto a = code.find_first_not_of(" \t\r\n");
                auto b = code.find_last_not_of(" \t\r\n");
                if (a != std::string::npos) {
                    PyObject* cs = PyUnicode_FromString(code.substr(a, b - a + 1).c_str());
                    if (cs) { PyList_Append(lst, cs); Py_DECREF(cs); }
                }
                if (j == std::string::npos) break;
                i = j + 1;
            }
            if (PyList_Size(lst) > 0) PyDict_SetItemString(kwargs, "gameshark", lst);
            Py_DECREF(lst);
        }
    }
    if (PyObject* cgb_pal = BuildCgbPaletteObj(g_cgb_palette)) {
        PyDict_SetItemString(kwargs, "cgb_color_palette", cgb_pal);
        Py_DECREF(cgb_pal);
    }

    const std::filesystem::path sys_dir = g_cfg.system_dir ? g_cfg.system_dir : ".";
    std::filesystem::path bios_path;
    if (!g_bios_file.empty() && std::filesystem::is_regular_file(sys_dir / g_bios_file)) {
        bios_path = sys_dir / g_bios_file;
    } else if (g_bootrom_enable) {
        for (const char* cand : {"gbc_bios.bin", "dmg_boot.bin"}) {
            if (std::filesystem::is_regular_file(sys_dir / cand)) {
                bios_path = sys_dir / cand;
                break;
            }
        }
    }
    if (!bios_path.empty()) {
        PyDict_SetItemString(kwargs, "bootrom", PyUnicode_FromString(bios_path.c_str()));
    }

    g_pyboy_inst = PyObject_Call(g_pyboy_cls, args, kwargs);
    Py_DECREF(args);
    Py_DECREF(kwargs);

    if (!g_pyboy_inst) {
        LogPyError("PyBoy instantiation failed");
        PyGILState_Release(gstate);
        return false;
    }

    PyObject* spd_res = PyObject_CallMethod(g_pyboy_inst, "set_emulation_speed", "i", 0);
    Py_XDECREF(spd_res);
    if (g_rtc_mode == "Frozen") {
        PyObject* rtc = PyObject_CallMethod(g_pyboy_inst, "rtc_lock_experimental", "O", Py_True);
        Py_XDECREF(rtc);
        PyErr_Clear();
    }
    ApplyLiveHardwareOverrides();
    SyncFrameAndAudio(true);

    uint32_t init_w = 160, init_h = 144;
    if (PyObject* screen = PyObject_GetAttrString(g_pyboy_inst, "screen")) {
        if (PyObject* nd = PyObject_GetAttrString(screen, "ndarray")) {
            if (PyObject* shape = PyObject_GetAttrString(nd, "shape")) {
                if (PyTuple_Check(shape) && PyTuple_Size(shape) >= 2) {
                    init_h = static_cast<uint32_t>(PyLong_AsUnsignedLong(PyTuple_GetItem(shape, 0)));
                    init_w = static_cast<uint32_t>(PyLong_AsUnsignedLong(PyTuple_GetItem(shape, 1)));
                }
                Py_DECREF(shape);
            }
            Py_DECREF(nd);
        }
        Py_DECREF(screen);
    }

    if (out_av) {
        out_av->base_width = init_w;
        out_av->base_height = init_h;
        out_av->max_width = 256;
        out_av->max_height = 224;
        out_av->aspect_ratio = static_cast<float>(init_w) / static_cast<float>(init_h);
        out_av->fps = 59.7275;
        out_av->sample_rate = static_cast<double>(g_sound_sample_rate);
    }

    PyGILState_Release(gstate);
    return true;
}

VYPER_API void vyper_unload_game(void) {
    if (!Py_IsInitialized()) return;
    PyGILState_STATE gstate = PyGILState_Ensure();
    StopPyBoyInstance();
    PyGILState_Release(gstate);
}

VYPER_API void vyper_reset(void) {
    if (!g_loaded_rom.empty()) {
        vyper_load_game(g_loaded_rom.c_str(), nullptr);
    }
}

VYPER_API void vyper_step_frame(void) {
    if (!g_pyboy_inst || g_paused) return;
    PyGILState_STATE gstate = PyGILState_Ensure();
    FlushSysMemToPyBoy();
    ApplyLiveHardwareOverrides();
    const bool do_render = (g_frameskip <= 0) || ((g_tick_counter % static_cast<uint64_t>(g_frameskip + 1)) == 0);
    ++g_tick_counter;
    PyObject* res = g_tick_has_sound_arg
        ? PyObject_CallMethod(g_pyboy_inst, "tick", "iOO", 1, do_render ? Py_True : Py_False, g_sound_emulated ? Py_True : Py_False)
        : PyObject_CallMethod(g_pyboy_inst, "tick", "iO", 1, do_render ? Py_True : Py_False);
    if (!res && g_tick_has_sound_arg && PyErr_ExceptionMatches(PyExc_TypeError)) {
        PyErr_Clear();
        g_tick_has_sound_arg = false;
        res = PyObject_CallMethod(g_pyboy_inst, "tick", "iO", 1, do_render ? Py_True : Py_False);
    }
    Py_XDECREF(res);
    LogPyError("pyboy.tick");
    SyncFrameAndAudio(do_render);
    PyGILState_Release(gstate);
}

VYPER_API void vyper_set_paused(bool paused) { g_paused = paused; }

VYPER_API void vyper_set_pad(int32_t port, const VyperPadState* state) {
    if (port != 0 || !state || !g_pyboy_inst || !g_win_event) return;
    const uint32_t cur = state->buttons;
    const uint32_t diff = cur ^ g_prev_buttons;
    if (diff == 0) return;

    PyGILState_STATE gstate = PyGILState_Ensure();
    for (const auto& m : kPadMap) {
        const uint32_t mask = (1u << m.retro_bit);
        if (diff & mask) {
            const char* ev_name = (cur & mask) ? m.press_attr : m.release_attr;
            PyObject* ev_val = PyObject_GetAttrString(g_win_event, ev_name);
            if (ev_val) {
                PyObject* res = PyObject_CallMethod(g_pyboy_inst, "send_input", "O", ev_val);
                Py_XDECREF(res);
                Py_DECREF(ev_val);
            }
        }
    }
    g_prev_buttons = cur;
    PyGILState_Release(gstate);
}

VYPER_API bool vyper_set_option(const char* key, const char* value) {
    if (!key || !value) return false;
    const std::string_view k(key), v(value);
    const bool b = (v == "true");

    if (k == "pyboy_cgb") g_cgb_mode = v;
    else if (k == "pyboy_bootrom") g_bootrom_enable = b;
    else if (k == "pyboy_sgb_border") g_sgb_border = b;
    else if (k == "pyboy_fast_mode") g_fast_mode = b;
    else if (k == "pyboy_frameskip") g_frameskip = std::clamp(std::atoi(value), 0, 5);
    else if (k == "pyboy_rtc_mode") g_rtc_mode = v;
    else if (k == "pyboy_auto_sram") g_auto_sram = b;
    else if (k == "pyboy_dmg_palette") g_dmg_palette = v;
    else if (k == "pyboy_cgb_palette") g_cgb_palette = v;
    else if (k == "pyboy_cgb_color_correct") g_cgb_color_correct = b;
    else if (k == "pyboy_layer_bg") g_layer_bg = b;
    else if (k == "pyboy_layer_win") g_layer_win = b;
    else if (k == "pyboy_layer_obj") g_layer_obj = b;
    else if (k == "pyboy_sound_emulated") g_sound_emulated = b;
    else if (k == "pyboy_sound_volume") {
        g_sound_volume = std::clamp(std::atoi(value), 0, 100);
        if (g_pyboy_inst && Py_IsInitialized()) {
            PyGILState_STATE gstate = PyGILState_Ensure();
            if (PyObject* snd = PyObject_GetAttrString(g_pyboy_inst, "sound")) {
                PyObject* vol_obj = PyLong_FromLong(g_sound_volume);
                PyObject_SetAttrString(snd, "volume", vol_obj);
                Py_DECREF(vol_obj);
                Py_DECREF(snd);
            }
            PyGILState_Release(gstate);
        }
    } else if (k == "pyboy_sound_sample_rate") {
        const int sr = std::atoi(value);
        if (sr > 0) g_sound_sample_rate = sr;
    } else if (k == "pyboy_apu_ch1") g_apu_ch1 = b;
    else if (k == "pyboy_apu_ch2") g_apu_ch2 = b;
    else if (k == "pyboy_apu_ch3") g_apu_ch3 = b;
    else if (k == "pyboy_apu_ch4") g_apu_ch4 = b;
    else if (k == "pyboy_mem_region") g_mem_region_mode = v;
    else if (k == "pyboy_cgb_speed") g_cgb_speed_override = v;
    else if (k == "pyboy_randomize") g_randomize_ram = b;
    else if (k == "pyboy_serial_irq") g_serial_irq = b;
    else if (k == "pyboy_log_level") g_log_level = v;
    else if (k == "pyboy_symbols_path") g_symbols_path = v;
    else if (k == "pyboy_gameshark") g_gameshark_codes = v;
    else if (k == "vyper_bios_file") g_bios_file = v;

    if (g_pyboy_inst && Py_IsInitialized()) {
        PyGILState_STATE gstate = PyGILState_Ensure();
        ApplyLiveHardwareOverrides();
        PyGILState_Release(gstate);
    }
    return true;
}

VYPER_API size_t vyper_serialize_size(void) {
    if (!g_pyboy_inst || !g_io_mod) return 0;
    PyGILState_STATE gstate = PyGILState_Ensure();
    PyObject* bio = PyObject_CallMethod(g_io_mod, "BytesIO", nullptr);
    if (!bio) {
        PyGILState_Release(gstate);
        return 0;
    }
    PyObject* res = PyObject_CallMethod(g_pyboy_inst, "save_state", "O", bio);
    Py_XDECREF(res);
    PyObject* data = PyObject_CallMethod(bio, "getvalue", nullptr);
    Py_DECREF(bio);
    if (!data) {
        LogPyError("save_state");
        PyGILState_Release(gstate);
        return 0;
    }
    char* ptr = nullptr;
    Py_ssize_t len = 0;
    if (PyBytes_AsStringAndSize(data, &ptr, &len) == 0 && len > 0) {
        g_state_staging.assign(reinterpret_cast<uint8_t*>(ptr), reinterpret_cast<uint8_t*>(ptr) + len);
    } else {
        g_state_staging.clear();
    }
    Py_DECREF(data);
    PyGILState_Release(gstate);
    return g_state_staging.size();
}

VYPER_API bool vyper_serialize(void* dst, size_t size) {
    if (!dst || size < g_state_staging.size() || g_state_staging.empty()) return false;
    std::memcpy(dst, g_state_staging.data(), g_state_staging.size());
    return true;
}

VYPER_API bool vyper_unserialize(const void* src, size_t size) {
    if (!src || size == 0 || !g_pyboy_inst || !g_io_mod) return false;
    PyGILState_STATE gstate = PyGILState_Ensure();
    PyObject* bio = PyObject_CallMethod(g_io_mod, "BytesIO", "y#", src, static_cast<Py_ssize_t>(size));
    if (!bio) {
        PyGILState_Release(gstate);
        return false;
    }
    PyObject* res = PyObject_CallMethod(g_pyboy_inst, "load_state", "O", bio);
    Py_DECREF(bio);
    const bool ok = (res != nullptr);
    Py_XDECREF(res);
    if (!ok) LogPyError("load_state");
    else SyncFrameAndAudio(true);
    PyGILState_Release(gstate);
    return ok;
}

static bool ReadSliceFromPyBoyMem(long start_addr, long end_addr, std::vector<uint8_t>& out_buf) {
    PyObject* mem = PyObject_GetAttrString(g_pyboy_inst, "memory");
    if (!mem) return false;
    bool ok = false;
    PyObject* slice = PySlice_New(PyLong_FromLong(start_addr), PyLong_FromLong(end_addr), nullptr);
    PyObject* item = PyObject_GetItem(mem, slice);
    Py_DECREF(slice);
    if (item) {
        PyObject* b = PyBytes_FromObject(item);
        if (b) {
            char* ptr = nullptr;
            Py_ssize_t len = 0;
            if (PyBytes_AsStringAndSize(b, &ptr, &len) == 0 && len > 0) {
                out_buf.assign(reinterpret_cast<uint8_t*>(ptr), reinterpret_cast<uint8_t*>(ptr) + len);
                ok = true;
            }
            Py_DECREF(b);
        }
        Py_DECREF(item);
    }
    Py_DECREF(mem);
    return ok;
}

static bool ReadBankSliceFromPyBoyMem(int bank, long start_addr, long end_addr, std::vector<uint8_t>& out_buf) {
    PyObject* mem = PyObject_GetAttrString(g_pyboy_inst, "memory");
    if (!mem) return false;
    bool ok = false;
    PyObject* b_obj = PyLong_FromLong(bank);
    PyObject* s_obj = PyLong_FromLong(start_addr);
    PyObject* e_obj = PyLong_FromLong(end_addr);
    PyObject* slice = PySlice_New(s_obj, e_obj, nullptr);
    Py_XDECREF(s_obj);
    Py_XDECREF(e_obj);
    PyObject* key = (b_obj && slice) ? PyTuple_Pack(2, b_obj, slice) : nullptr;
    Py_XDECREF(b_obj);
    Py_XDECREF(slice);
    PyObject* item = key ? PyObject_GetItem(mem, key) : nullptr;
    Py_XDECREF(key);
    if (item) {
        PyObject* b = PyBytes_FromObject(item);
        if (b) {
            char* ptr = nullptr;
            Py_ssize_t len = 0;
            if (PyBytes_AsStringAndSize(b, &ptr, &len) == 0 && len > 0) {
                out_buf.assign(reinterpret_cast<uint8_t*>(ptr), reinterpret_cast<uint8_t*>(ptr) + len);
                ok = true;
            }
            Py_DECREF(b);
        }
        Py_DECREF(item);
    }
    PyErr_Clear();
    Py_DECREF(mem);
    return ok;
}

static bool IsCgbMode() {
    if (!g_pyboy_inst) return false;
    if (g_cgb_mode == "false") return false;
    if (g_cgb_mode == "true") return true;
    const uint8_t cgb_flag = ReadMemByte(0x0143);
    const uint8_t key1 = ReadMemByte(0xFF4D);
    return ((cgb_flag & 0x80u) != 0) && (key1 != 0xFFu);
}

static bool ReadCartridgeSaveRam(std::vector<uint8_t>& out_buf) {
    bool ok = ReadSliceFromPyBoyMem(0xA000, 0xC000, out_buf);
    PyErr_Clear();
    return ok;
}

static uint16_t ReadReg16(PyObject* rf, const char* name) {
    if (!rf) return 0;
    PyObject* v = PyObject_GetAttrString(rf, name);
    if (!v) { PyErr_Clear(); return 0; }
    const uint16_t out = static_cast<uint16_t>(PyLong_AsUnsignedLong(v) & 0xFFFFu);
    Py_DECREF(v);
    PyErr_Clear();
    return out;
}

VYPER_API bool vyper_get_memory(int32_t region, void** out_ptr, size_t* out_size) {
    if (!out_ptr || !out_size || !g_pyboy_inst) return false;
    PyGILState_STATE gstate = PyGILState_Ensure();
    bool ok = false;

    if (region == VYPER_MEM_SAVE_RAM) {
        if (ReadCartridgeSaveRam(g_save_ram_staging) && !g_save_ram_staging.empty()) {
            g_save_ram_exposed = true;
            *out_ptr = g_save_ram_staging.data();
            *out_size = g_save_ram_staging.size();
            ok = true;
        }
    } else if (region == VYPER_MEM_VIDEO_RAM) {
        const bool is_cgb = IsCgbMode();
        std::vector<uint8_t> bank0, bank1;
        bool ok0 = ReadBankSliceFromPyBoyMem(0, 0x8000, 0xA000, bank0);
        bool ok1 = is_cgb && ok0 && ReadBankSliceFromPyBoyMem(1, 0x8000, 0xA000, bank1);
        if (!ok0) {
            PyObject* mem = PyObject_GetAttrString(g_pyboy_inst, "memory");
            if (mem) {
                PyObject* vbk_key = PyLong_FromLong(0xFF4F);
                PyObject* orig_vbk = PyObject_GetItem(mem, vbk_key);
                PyObject* zero_obj = PyLong_FromLong(0);
                PyObject* one_obj = PyLong_FromLong(1);
                PyObject_SetItem(mem, vbk_key, zero_obj);
                ok0 = ReadSliceFromPyBoyMem(0x8000, 0xA000, bank0);
                PyObject_SetItem(mem, vbk_key, one_obj);
                ok1 = is_cgb && ReadSliceFromPyBoyMem(0x8000, 0xA000, bank1);
                if (orig_vbk) {
                    PyObject_SetItem(mem, vbk_key, orig_vbk);
                    Py_DECREF(orig_vbk);
                }
                Py_DECREF(zero_obj);
                Py_DECREF(one_obj);
                Py_DECREF(vbk_key);
                Py_DECREF(mem);
                PyErr_Clear();
            }
        }
        if (ok0 && bank0.size() == 0x2000) {
            g_vram_staging = bank0;
            if (ok1 && bank1.size() == 0x2000) {
                g_vram_staging.insert(g_vram_staging.end(), bank1.begin(), bank1.end());
            }
            *out_ptr = g_vram_staging.data();
            *out_size = g_vram_staging.size();
            ok = true;
        }
    } else if (region == VYPER_MEM_RTC) {
        // Pack 64-byte SM83 CPU + PPU + I/O debug telemetry snapshot
        g_gb_telemetry.fill(0);
        PyObject* rf = PyObject_GetAttrString(g_pyboy_inst, "register_file");
        const uint16_t pc = ReadReg16(rf, "PC");
        const uint16_t sp = ReadReg16(rf, "SP");
        const uint16_t af = ((ReadReg16(rf, "A") & 0xFFu) << 8)
                          |  (ReadReg16(rf, "F") & 0xFFu);
        const uint16_t bc = ((ReadReg16(rf, "B") & 0xFFu) << 8)
                          |  (ReadReg16(rf, "C") & 0xFFu);
        const uint16_t de = ((ReadReg16(rf, "D") & 0xFFu) << 8)
                          |  (ReadReg16(rf, "E") & 0xFFu);
        const uint16_t hl = ReadReg16(rf, "HL");
        Py_XDECREF(rf);
        auto put16 = [&](size_t off, uint16_t v) {
            g_gb_telemetry[off] = static_cast<uint8_t>(v & 0xFFu);
            g_gb_telemetry[off + 1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
        };
        put16(0, pc); put16(2, sp); put16(4, af);
        put16(6, bc); put16(8, de); put16(10, hl);
        // Hardware I/O registers $FF40..$FF4B (LCDC, STAT, SCY, SCX, LY, LYC, DMA, BGP, OBP0, OBP1, WY, WX)
        for (int r = 0; r < 12; ++r) {
            g_gb_telemetry[16 + r] = ReadMemByte(0xFF40 + r);
        }
        g_gb_telemetry[28] = ReadMemByte(0xFF0F);  // IF
        g_gb_telemetry[29] = ReadMemByte(0xFFFF);  // IE
        g_gb_telemetry[30] = ReadMemByte(0xFF4D);  // KEY1 (CGB speed)
        g_gb_telemetry[31] = ReadMemByte(0xFF25);  // NR51 (APU channels)
        // Bytes 64..223: full 160-byte OAM ($FE00-$FE9F)
        std::vector<uint8_t> oam_tmp;
        if (ReadSliceFromPyBoyMem(0xFE00, 0xFEA0, oam_tmp) && oam_tmp.size() == 160) {
            std::memcpy(g_gb_telemetry.data() + 64, oam_tmp.data(), 160);
        }
        const bool is_cgb = IsCgbMode();
        g_gb_telemetry[32] = is_cgb ? 1 : 0;
        if (PyObject* rb_obj = PyObject_GetAttrString(g_pyboy_inst, "rom_bank")) {
            const uint16_t rb = static_cast<uint16_t>(PyLong_AsUnsignedLong(rb_obj) & 0xFFFFu);
            g_gb_telemetry[33] = static_cast<uint8_t>(rb & 0xFFu);
            g_gb_telemetry[34] = static_cast<uint8_t>((rb >> 8) & 0xFFu);
            Py_DECREF(rb_obj);
        }
        PyErr_Clear();
        if (is_cgb) {
            // Bytes 224..287: GBC BG Palette RAM ($FF68/$FF69), 288..351: GBC OBJ ($FF6A/$FF6B)
            const uint8_t orig_bcps = ReadMemByte(0xFF68);
            for (uint8_t idx = 0; idx < 64; ++idx) {
                WriteMemByte(0xFF68, idx);
                g_gb_telemetry[224 + idx] = ReadMemByte(0xFF69);
            }
            WriteMemByte(0xFF68, orig_bcps);

            const uint8_t orig_ocps = ReadMemByte(0xFF6A);
            for (uint8_t idx = 0; idx < 64; ++idx) {
                WriteMemByte(0xFF6A, idx);
                g_gb_telemetry[288 + idx] = ReadMemByte(0xFF6B);
            }
            WriteMemByte(0xFF6A, orig_ocps);
        }
        PyErr_Clear();
        *out_ptr = g_gb_telemetry.data();
        *out_size = g_gb_telemetry.size();
        ok = true;
    } else if (region == VYPER_MEM_SYSTEM_RAM) {
        if (g_mem_region_mode == "Cartridge SRAM") {
            g_sys_mem_base_addr = 0xA000;
            g_sys_mem_readonly = false;
            ok = ReadCartridgeSaveRam(g_sys_mem_staging);
        } else if (g_mem_region_mode == "VRAM (8 KB)") {
            g_sys_mem_base_addr = 0x8000;
            g_sys_mem_readonly = false;
            ok = ReadSliceFromPyBoyMem(0x8000, 0xA000, g_sys_mem_staging);
        } else if (g_mem_region_mode == "OAM Sprites (160 B)") {
            g_sys_mem_base_addr = 0xFE00;
            g_sys_mem_readonly = false;
            ok = ReadSliceFromPyBoyMem(0xFE00, 0xFEA0, g_sys_mem_staging);
        } else if (g_mem_region_mode == "ROM Bank 0 (16 KB)") {
            g_sys_mem_base_addr = 0x0000;
            g_sys_mem_readonly = true;
            ok = ReadBankSliceFromPyBoyMem(0, 0x0000, 0x4000, g_sys_mem_staging);
        } else if (g_mem_region_mode == "I/O & HRAM ($FF00)") {
            g_sys_mem_base_addr = 0xFF00;
            g_sys_mem_readonly = false;
            ok = ReadSliceFromPyBoyMem(0xFF00, 0x10000, g_sys_mem_staging);
        } else if (g_mem_region_mode == "Full Bus (64 KB)") {
            g_sys_mem_base_addr = 0x0000;
            g_sys_mem_readonly = true;
            ok = ReadSliceFromPyBoyMem(0x0000, 0x10000, g_sys_mem_staging);
        } else {
            g_sys_mem_base_addr = 0xC000;
            g_sys_mem_readonly = false;
            ok = ReadSliceFromPyBoyMem(0xC000, 0xE000, g_sys_mem_staging);
        }
        if (ok && !g_sys_mem_staging.empty()) {
            g_sys_mem_shadow = g_sys_mem_staging;
            *out_ptr = g_sys_mem_staging.data();
            *out_size = g_sys_mem_staging.size();
        }
    }

    PyErr_Clear();
    PyGILState_Release(gstate);
    return ok;
}

static PyObject* PyHookTrampoline(PyObject*, PyObject* ctx) {
    auto* e = static_cast<HookEntry*>(PyCapsule_GetPointer(ctx, "vyper_hook"));
    if (!e || !e->cb || !g_pyboy_inst) Py_RETURN_NONE;
    PyObject* rf = PyObject_GetAttrString(g_pyboy_inst, "register_file");
    const uint16_t pc = ReadReg16(rf, "PC");
    const uint16_t sp = ReadReg16(rf, "SP");
    const uint16_t af = ((ReadReg16(rf, "A") & 0xFFu) << 8) | (ReadReg16(rf, "F") & 0xFFu);
    const uint16_t bc = ((ReadReg16(rf, "B") & 0xFFu) << 8) | (ReadReg16(rf, "C") & 0xFFu);
    const uint16_t de = ((ReadReg16(rf, "D") & 0xFFu) << 8) | (ReadReg16(rf, "E") & 0xFFu);
    const uint16_t hl = ReadReg16(rf, "HL");
    Py_XDECREF(rf);
    e->cb(pc, sp, af, bc, de, hl, e->user);
    Py_RETURN_NONE;
}

static PyMethodDef s_hook_def = {"_vyper_hook", PyHookTrampoline, METH_O, nullptr};

VYPER_API bool vyper_hook_register(int32_t bank, uint16_t addr, VyperHookCB cb, void* user) {
    if (!g_pyboy_inst || !cb) return false;
    const uint32_t key = (static_cast<uint32_t>(bank & 0xFFFF) << 16) | addr;
    PyGILState_STATE gstate = PyGILState_Ensure();
    auto& entry = g_hooks[key];
    entry = HookEntry{cb, user, bank, addr};
    PyObject* fn = PyCFunction_New(&s_hook_def, nullptr);
    PyObject* cap = PyCapsule_New(&entry, "vyper_hook", nullptr);
    PyObject* addr_obj = PyLong_FromUnsignedLong(addr);
    PyObject* res = (fn && cap && addr_obj)
        ? PyObject_CallMethod(g_pyboy_inst, "hook_register", "iOOO", bank, addr_obj, fn, cap)
        : nullptr;
    const bool ok = (res != nullptr);
    Py_XDECREF(res); Py_XDECREF(addr_obj); Py_XDECREF(cap); Py_XDECREF(fn);
    if (!ok) { LogPyError("hook_register"); g_hooks.erase(key); }
    PyGILState_Release(gstate);
    return ok;
}

VYPER_API bool vyper_hook_deregister(int32_t bank, uint16_t addr) {
    const uint32_t key = (static_cast<uint32_t>(bank & 0xFFFF) << 16) | addr;
    g_hooks.erase(key);
    if (!g_pyboy_inst) return false;
    PyGILState_STATE gstate = PyGILState_Ensure();
    PyObject* addr_obj = PyLong_FromUnsignedLong(addr);
    PyObject* res = addr_obj ? PyObject_CallMethod(g_pyboy_inst, "hook_deregister", "iO", bank, addr_obj) : nullptr;
    const bool ok = (res != nullptr);
    Py_XDECREF(res); Py_XDECREF(addr_obj);
    PyErr_Clear();
    PyGILState_Release(gstate);
    return ok;
}

VYPER_API const char* vyper_get_cartridge_title(void) {
    if (!g_pyboy_inst) return "";
    PyGILState_STATE gstate = PyGILState_Ensure();
    PyObject* t = PyObject_GetAttrString(g_pyboy_inst, "cartridge_title");
    if (t && PyUnicode_Check(t)) {
        if (const char* s = PyUnicode_AsUTF8(t)) g_cart_title = s;
    } else if (t && PyBytes_Check(t)) {
        char* b = nullptr; Py_ssize_t n = 0;
        if (PyBytes_AsStringAndSize(t, &b, &n) == 0 && b && n > 0) g_cart_title.assign(b, static_cast<size_t>(n));
    }
    Py_XDECREF(t);
    PyErr_Clear();
    PyGILState_Release(gstate);
    return g_cart_title.c_str();
}

VYPER_API bool vyper_mem_read(int32_t bank, uint16_t addr, uint8_t* out_val) {
    if (!g_pyboy_inst || !out_val) return false;
    PyGILState_STATE gstate = PyGILState_Ensure();
    PyObject* mem = PyObject_GetAttrString(g_pyboy_inst, "memory");
    bool ok = false;
    if (mem) {
        PyObject* a_obj = PyLong_FromUnsignedLong(addr);
        PyObject* key = nullptr;
        if (bank >= -1) {
            PyObject* b_obj = PyLong_FromLong(bank);
            key = (b_obj && a_obj) ? PyTuple_Pack(2, b_obj, a_obj) : nullptr;
            Py_XDECREF(b_obj);
            Py_XDECREF(a_obj);
        } else {
            key = a_obj;
        }
        PyObject* item = key ? PyObject_GetItem(mem, key) : nullptr;
        Py_XDECREF(key);
        if (item) {
            *out_val = static_cast<uint8_t>(PyLong_AsUnsignedLong(item) & 0xFFu);
            Py_DECREF(item);
            ok = true;
        }
        PyErr_Clear();
        Py_DECREF(mem);
    }
    PyGILState_Release(gstate);
    return ok;
}

VYPER_API bool vyper_mem_write(int32_t bank, uint16_t addr, uint8_t val) {
    if (!g_pyboy_inst) return false;
    PyGILState_STATE gstate = PyGILState_Ensure();
    PyObject* mem = PyObject_GetAttrString(g_pyboy_inst, "memory");
    bool ok = false;
    if (mem) {
        PyObject* a_obj = PyLong_FromUnsignedLong(addr);
        PyObject* key = nullptr;
        if (bank >= -1) {
            PyObject* b_obj = PyLong_FromLong(bank);
            key = (b_obj && a_obj) ? PyTuple_Pack(2, b_obj, a_obj) : nullptr;
            Py_XDECREF(b_obj);
            Py_XDECREF(a_obj);
        } else {
            key = a_obj;
        }
        PyObject* v_obj = PyLong_FromUnsignedLong(val);
        if (key && v_obj) ok = (PyObject_SetItem(mem, key, v_obj) == 0);
        Py_XDECREF(key);
        Py_XDECREF(v_obj);
        PyErr_Clear();
        Py_DECREF(mem);
    }
    PyGILState_Release(gstate);
    return ok;
}

VYPER_API bool vyper_mem_read_slice(int32_t bank, uint16_t start_addr, uint16_t length, uint8_t* out_buf) {
    if (!g_pyboy_inst || !out_buf || length == 0) return false;
    const long end_addr = std::min<long>(0x10000, static_cast<long>(start_addr) + static_cast<long>(length));
    if (end_addr <= start_addr) return false;
    PyGILState_STATE gstate = PyGILState_Ensure();
    std::vector<uint8_t> tmp;
    const bool ok = (bank >= -1)
        ? ReadBankSliceFromPyBoyMem(bank, start_addr, end_addr, tmp)
        : ReadSliceFromPyBoyMem(start_addr, end_addr, tmp);
    if (ok && !tmp.empty()) {
        std::memcpy(out_buf, tmp.data(), std::min<size_t>(tmp.size(), length));
    }
    PyErr_Clear();
    PyGILState_Release(gstate);
    return ok && !tmp.empty();
}

static bool GetRegMask(std::string_view name, uint64_t& out_mask) {
    if (name == "A" || name == "B" || name == "C" || name == "D" || name == "E") { out_mask = 0xFFu; return true; }
    if (name == "F") { out_mask = 0xF0u; return true; }
    if (name == "HL" || name == "SP" || name == "PC") { out_mask = 0xFFFFu; return true; }
    return false;
}

VYPER_API bool vyper_reg_read(const char* name, uint64_t* out_val) {
    if (!g_pyboy_inst || !name || !out_val) return false;
    uint64_t mask = 0;
    if (!GetRegMask(name, mask)) return false;
    PyGILState_STATE gstate = PyGILState_Ensure();
    bool ok = false;
    PyObject* rf = PyObject_GetAttrString(g_pyboy_inst, "register_file");
    if (rf) {
        PyObject* v = PyObject_GetAttrString(rf, name);
        if (v) {
            const unsigned long long raw = PyLong_AsUnsignedLongLong(v);
            if (!PyErr_Occurred()) { *out_val = static_cast<uint64_t>(raw) & mask; ok = true; }
            Py_DECREF(v);
        }
        Py_DECREF(rf);
    }
    PyErr_Clear();
    PyGILState_Release(gstate);
    return ok;
}

VYPER_API bool vyper_reg_write(const char* name, uint64_t val) {
    if (!g_pyboy_inst || !name) return false;
    uint64_t mask = 0;
    if (!GetRegMask(name, mask)) return false;
    PyGILState_STATE gstate = PyGILState_Ensure();
    bool ok = false;
    PyObject* rf = PyObject_GetAttrString(g_pyboy_inst, "register_file");
    if (rf) {
        PyObject* v_obj = PyLong_FromUnsignedLongLong(static_cast<unsigned long long>(val & mask));
        if (v_obj) {
            ok = (PyObject_SetAttrString(rf, name, v_obj) == 0);
            Py_DECREF(v_obj);
        }
        Py_DECREF(rf);
    }
    PyErr_Clear();
    PyGILState_Release(gstate);
    return ok;
}

VYPER_API bool vyper_step_instruction(int32_t mode) {
    if (!g_pyboy_inst) return false;
    PyGILState_STATE gstate = PyGILState_Ensure();
    const int max_steps = (mode == 2) ? 500000 : 200000;
    PyObject* res = PyObject_CallMethod(g_pyboy_inst, "step_instruction", "iiOO", mode, max_steps, Py_True, Py_False);
    const bool ok = (res != nullptr);
    Py_XDECREF(res);
    if (!ok) LogPyError("step_instruction");
    else SyncFrameAndAudio(true, false);
    PyGILState_Release(gstate);
    return ok;
}

VYPER_API bool vyper_watchpoint_set(uint16_t addr, uint8_t mode) {
    if (!g_pyboy_inst) return false;
    PyGILState_STATE gstate = PyGILState_Ensure();
    PyObject* res = PyObject_CallMethod(g_pyboy_inst, "watchpoint_set", "ii", static_cast<int>(addr), static_cast<int>(mode));
    const bool ok = (res != nullptr);
    Py_XDECREF(res);
    PyErr_Clear();
    PyGILState_Release(gstate);
    return ok;
}

VYPER_API void vyper_watchpoint_clear(void) {
    if (!g_pyboy_inst) return;
    PyGILState_STATE gstate = PyGILState_Ensure();
    PyObject* res = PyObject_CallMethod(g_pyboy_inst, "watchpoint_clear", nullptr);
    Py_XDECREF(res);
    PyErr_Clear();
    PyGILState_Release(gstate);
}

VYPER_API bool vyper_watchpoint_poll(uint16_t* out_addr, uint8_t* out_val, uint8_t* out_type, uint16_t* out_regs6) {
    if (!g_pyboy_inst || !out_addr || !out_val || !out_type || !out_regs6) return false;
    PyGILState_STATE gstate = PyGILState_Ensure();
    bool hit = false;
    PyObject* res = PyObject_CallMethod(g_pyboy_inst, "watchpoint_pop_hit", nullptr);
    if (res && PyTuple_Check(res) && PyTuple_Size(res) == 9) {
        *out_addr = static_cast<uint16_t>(PyLong_AsUnsignedLong(PyTuple_GetItem(res, 0)) & 0xFFFFu);
        *out_val = static_cast<uint8_t>(PyLong_AsUnsignedLong(PyTuple_GetItem(res, 1)) & 0xFFu);
        *out_type = static_cast<uint8_t>(PyLong_AsUnsignedLong(PyTuple_GetItem(res, 2)) & 0xFFu);
        for (int i = 0; i < 6; ++i) {
            out_regs6[i] = static_cast<uint16_t>(PyLong_AsUnsignedLong(PyTuple_GetItem(res, 3 + i)) & 0xFFFFu);
        }
        hit = true;
    }
    Py_XDECREF(res);
    PyErr_Clear();
    PyGILState_Release(gstate);
    return hit;
}

}  // extern "C"
