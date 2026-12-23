// SPDX-License-Identifier: MIT
// Copyright (c) 2026 InZane84

#ifndef VYPER_CORE_H
#define VYPER_CORE_H

#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(_WIN32)
  #define VYPER_API __declspec(dllexport)
#else
  #define VYPER_API __attribute__((visibility("default")))
#endif

#define VYPER_ABI_VERSION 1u

enum VyperGfxApi { VYPER_GFX_SW = 0, VYPER_GFX_GL = 1, VYPER_GFX_VK = 2 };
enum VyperOptType { VYPER_OPT_BOOL = 0, VYPER_OPT_INT = 1, VYPER_OPT_ENUM = 2, VYPER_OPT_STR = 3 };
enum VyperMemRegion { VYPER_MEM_SAVE_RAM = 0, VYPER_MEM_RTC = 1, VYPER_MEM_SYSTEM_RAM = 2, VYPER_MEM_VIDEO_RAM = 3 };

typedef struct {
    uint32_t abi_version;
    const char *core_name;
    const char *core_version;
    const char *extensions;
    uint32_t supported_gfx_apis;
    bool supports_savestates;
    bool bottom_left_origin;
    uint8_t _pad[2];
} VyperSystemInfo;

typedef struct {
    uint32_t base_width;
    uint32_t base_height;
    uint32_t max_width;
    uint32_t max_height;
    float aspect_ratio;
    uint32_t _pad;
    double fps;
    double sample_rate;
} VyperAVInfo;

typedef struct {
    const char *key;
    const char *label;
    const char *category;
    const char *default_val;
    const char *choices;
    int32_t type;
    int32_t min_val;
    int32_t max_val;
    int32_t step;
} VyperOptionDesc;

typedef struct {
    uint32_t buttons;
    int16_t lx, ly, rx, ry;
    uint8_t l2, r2;
    uint8_t _pad[2];
} VyperPadState;

typedef struct {
    void (*on_video_frame)(const void *data, uint32_t w, uint32_t h, size_t pitch, uint64_t hw_handle, void *user);
    void (*on_audio_batch)(const int16_t *frames, size_t count, void *user);
    void (*on_log)(int32_t level, const char *msg, void *user);
    void *user_data;
} VyperHostCallbacks;

typedef struct {
    const char *system_dir;
    const char *save_dir;
    int32_t gfx_api;
    uint32_t sample_rate;
    void *gl_context_handle;
    void *vk_instance;
} VyperInitConfig;

VYPER_API void vyper_get_system_info(VyperSystemInfo *out_info);
VYPER_API const VyperOptionDesc* vyper_get_options(size_t *out_count);
VYPER_API bool vyper_init(const VyperHostCallbacks *cbs, const VyperInitConfig *cfg);
VYPER_API void vyper_shutdown(void);
VYPER_API bool vyper_load_game(const char *path, VyperAVInfo *out_av);
VYPER_API void vyper_unload_game(void);
VYPER_API void vyper_reset(void);
VYPER_API void vyper_step_frame(void);
VYPER_API void vyper_set_paused(bool paused);
VYPER_API void vyper_set_pad(int32_t port, const VyperPadState *state);
VYPER_API bool vyper_set_option(const char *key, const char *value);
VYPER_API const char *vyper_get_option_description(const char *key);
VYPER_API float vyper_get_display_aspect(void);
VYPER_API size_t vyper_serialize_size(void);
VYPER_API bool vyper_serialize(void *dst, size_t size);
VYPER_API bool vyper_unserialize(const void *src, size_t size);
VYPER_API bool vyper_get_memory(int32_t region, void **out_ptr, size_t *out_size);

/* Optional register R/W extension (generic 64-bit value; core masks to reg width) */
VYPER_API bool vyper_reg_read(const char *name, uint64_t *out_val);
VYPER_API bool vyper_reg_write(const char *name, uint64_t val);
VYPER_API bool vyper_step_instruction(int32_t mode);
VYPER_API bool vyper_watchpoint_set(uint16_t addr, uint8_t mode);
VYPER_API void vyper_watchpoint_clear(void);
VYPER_API bool vyper_watchpoint_poll(uint16_t *out_addr, uint8_t *out_val, uint8_t *out_type, uint16_t *out_regs6);

#ifdef __cplusplus
}
#endif
#endif
