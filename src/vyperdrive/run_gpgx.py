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
import sys
import time
from collections import deque
from pathlib import Path

import numpy as np

import sdl2
from sdl2 import ext

from .gpgx_core import (
    GenesisPlusGXCore,
    RETRO_MEMORY_SAVE_RAM,
    RETRO_MEMORY_SYSTEM_RAM,
    RETRO_PIXEL_FORMAT_0RGB1555,
    RETRO_PIXEL_FORMAT_RGB565,
    RETRO_PIXEL_FORMAT_XRGB8888,
    RETRO_PIXEL_FORMAT_0RGB1555,
    RETRO_PIXEL_FORMAT_XRGB8888,
    RETRO_PIXEL_FORMAT_RGB565,
    RETRO_DEVICE_ID_JOYPAD_UP,
    RETRO_DEVICE_ID_JOYPAD_DOWN,
    RETRO_DEVICE_ID_JOYPAD_LEFT,
    RETRO_DEVICE_ID_JOYPAD_RIGHT,
    RETRO_DEVICE_ID_JOYPAD_A,
    RETRO_DEVICE_ID_JOYPAD_B,
    RETRO_DEVICE_ID_JOYPAD_X,
    RETRO_DEVICE_ID_JOYPAD_Y,
    RETRO_DEVICE_ID_JOYPAD_L,
    RETRO_DEVICE_ID_JOYPAD_R,
    RETRO_DEVICE_ID_JOYPAD_START,
    RETRO_DEVICE_ID_JOYPAD_SELECT,
)

from .overlay import VyperOverlay

# Keyboard -> Libretro Joypad mapping (configured for 6-Button Sega Genesis Pad)
KEYMAP = {
    sdl2.SDLK_UP: RETRO_DEVICE_ID_JOYPAD_UP,
    sdl2.SDLK_DOWN: RETRO_DEVICE_ID_JOYPAD_DOWN,
    sdl2.SDLK_LEFT: RETRO_DEVICE_ID_JOYPAD_LEFT,
    sdl2.SDLK_RIGHT: RETRO_DEVICE_ID_JOYPAD_RIGHT,
    sdl2.SDLK_RETURN: RETRO_DEVICE_ID_JOYPAD_START,
    sdl2.SDLK_RSHIFT: RETRO_DEVICE_ID_JOYPAD_SELECT,  # Genesis 'Mode' button
    # Bottom row: Genesis A, B, C
    sdl2.SDLK_z: RETRO_DEVICE_ID_JOYPAD_Y,  # Genesis A
    sdl2.SDLK_x: RETRO_DEVICE_ID_JOYPAD_B,  # Genesis B
    sdl2.SDLK_c: RETRO_DEVICE_ID_JOYPAD_A,  # Genesis C
    # Top row: Genesis X, Y, Z
    sdl2.SDLK_a: RETRO_DEVICE_ID_JOYPAD_L,  # Genesis X
    sdl2.SDLK_s: RETRO_DEVICE_ID_JOYPAD_X,  # Genesis Y
    sdl2.SDLK_d: RETRO_DEVICE_ID_JOYPAD_R,  # Genesis Z
}

def build_vyperdrive_boot_logo(width: int = 320,
                               height: int = 224,
                               bg_fb: np.ndarray | None = None
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Composites the procedural 16-bit VYPERDRIVE logo onto bg_fb (or a dark gradient)."""
     
    if bg_fb is not None:
        fb = bg_fb.copy()
        height, width, _ = fb.shape
    else:
        fb = np.zeros((height, width, 3), dtype=np.uint8)
        y_grad = np.linspace(0, 1, height, dtype=np.float32)[:, None]
        fb[:, :, 0] = (8 + 18 * (y_grad ** 1.8)).astype(np.uint8)
        fb[:, :, 1] = (6 + 4 * y_grad).astype(np.uint8)
        fb[:, :, 2] = (14 + 14 * (1.0 - y_grad)).astype(np.uint8)

    glyphs: dict[str, list[str]] = {
        "V": ["10001", "10001", "10001", "10001", "10001", "01010", "00100"],
        "Y": ["10001", "10001", "01010", "00100", "00100", "00100", "00100"],
        "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
        "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
        "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
        "D": ["11100", "10010", "10001", "10001", "10001", "10010", "11100"],
        "I": ["11111", "00100", "00100", "00100", "00100", "00100", "11111"],
    }

    text = "VYPERDRIVE"
    scale = max(2, width // 80)
    char_w, char_h = 5 * scale, 7 * scale
    spacing = max(2, scale)
    total_w = len(text) * char_w + (len(text) - 1) * spacing

    start_x = (width - total_w) // 2
    bottom_margin = max(28, height // 10)
    start_y = max(10, height - char_h - bottom_margin)

    mask = np.zeros((height, width), dtype=bool)
    for idx, ch in enumerate(text):
        rows = glyphs[ch]
        cx = start_x + idx * (char_w + spacing)
        for r_idx, row_str in enumerate(rows):
            for c_idx, bit in enumerate(row_str):
                if bit == "1":
                    y0 = start_y + r_idx * scale
                    x0 = cx + c_idx * scale
                    mask[y0 : y0 + scale, x0 : x0 + scale] = True

    sh_off = max(2, scale // 2)
    shadow = np.zeros_like(mask)
    shadow[sh_off:, sh_off:] = mask[:-sh_off, :-sh_off]
    fb[shadow] = (14, 4, 6)

    for row in range(char_h):
        y = start_y + row
        t = row / max(1, char_h - 1)
        highlight = max(0.0, 1.0 - abs(t - 0.28) * 1.45)
        r = int(145 + 110 * highlight)
        g = int(16 + 46 * (highlight ** 1.6))
        b = int(24 + 42 * (highlight ** 1.6))
        fb[y, mask[y]] = (np.clip(r, 0, 255), np.clip(g, 0, 255), np.clip(b, 0, 255))

    if bg_fb is not None:
        fg_mask = bg_fb.max(axis=2) > 18
        sheen_mask = (fg_mask & ~shadow) | mask
        bg_fire_mask = ~(fg_mask | shadow | mask)
    else:
        sheen_mask = mask
        bg_fire_mask = ~mask

    return np.ascontiguousarray(fb), sheen_mask, bg_fire_mask

def build_vyper_fire_palette() -> np.ndarray:
    """37-color PSX Doom fire LUT tuned to VyperDrive's obsidian-crimson & venom palette."""
    
    stops = [
        (0, (6, 2, 4)),
        (6, (38, 4, 10)),
        (13, (115, 10, 22)),
        (20, (195, 22, 38)),
        (27, (245, 55, 52)),
        (32, (255, 130, 85)),
        (35, (180, 240, 140)),
        (36, (240, 255, 235)),
    ]
    lut = np.zeros((37, 3), dtype=np.uint8)
    for i in range(len(stops) - 1):
        idx0, c0 = stops[i]
        idx1, c1 = stops[i + 1]
        span = max(1, idx1 - idx0)
        for step in range(span + 1):
            t = step / span
            lut[idx0 + step] = (
                int(c0[0] + (c1[0] - c0[0]) * t),
                int(c0[1] + (c1[1] - c0[1]) * t),
                int(c0[2] + (c1[2] - c0[2]) * t),
            )
    return lut


class VyperDoomFire:
    """Vectorized PSX Doom cellular-automaton fire rendered at crisp 16-bit resolution."""

    def __init__(self, out_w: int, out_h: int, pixel_scale: int = 2) -> None:
        self.out_w = out_w
        self.out_h = out_h
        self.scale = pixel_scale
        self.fw = max(16, out_w // pixel_scale)
        self.fh = max(16, out_h // pixel_scale)
        self.heat = np.zeros((self.fh, self.fw), dtype=np.int16)
        self.heat[-1, :] = 36
        self.palette = build_vyper_fire_palette()
        self.rng = np.random.default_rng()

    def step(self) -> np.ndarray:
        src = self.heat[1:, :]
        r = self.rng.random(src.shape)
        decay = (r < 0.29).astype(np.int16) + (r < 0.04).astype(np.int16)
        wind = self.rng.integers(-2, +2, size=src.shape, dtype=np.int16)

        cols = np.arange(self.fw, dtype=np.int16)[None, :]
        src_cols = np.clip(cols + wind, 0, self.fw - 1)
        rows = np.arange(src.shape[0], dtype=np.int16)[:, None]

        self.heat[:-1, :] = np.maximum(0, src[rows, src_cols] - decay)
        self.heat[-1, :] = 36

        return np.ascontiguousarray(self.palette[self.heat])


def render_boot_logo_frame(base_fb: np.ndarray,
                           mask: np.ndarray,
                           diag_grid: np.ndarray,
                           frame: int
) -> np.ndarray:
    """Sweeps a bright diagonal metallic highlight across the masked VYPERDRIVE logo & artwork."""
    
    out = base_fb.copy()
    h, w, _ = out.shape
    span = float(w + h * 0.85)

    sweep_frames = 165
    pause_frames = 125
    cycle = frame % (sweep_frames + pause_frames)
    if cycle < sweep_frames:
        sweep_pos = -60.0 + (cycle / float(sweep_frames)) * (span + 120.0)
        dist = np.abs(diag_grid - sweep_pos)
        band_width = max(12.0, w * 0.028)
        sheen = np.exp(-0.5 * (dist / band_width) ** 2)
        active = mask & (sheen > 0.02)
        if np.any(active):
            base_px = out[active].astype(np.float32)
            luma = np.clip(base_px.max(axis=1, keepdims=True) / 200.0, 0.25, 1.0)
            boost = sheen[active, None] * luma * np.array([150.0, 195.0, 200.0], dtype=np.float32)
            out[active] = np.minimum(255.0, base_px + boost).astype(np.uint8)
    return np.ascontiguousarray(out)


def get_sdl_pixel_format(retro_fmt: int) -> int:
    
    if retro_fmt == RETRO_PIXEL_FORMAT_XRGB8888:
        return sdl2.SDL_PIXELFORMAT_ARGB8888
    
    elif retro_fmt == RETRO_PIXEL_FORMAT_0RGB1555:
        return sdl2.SDL_PIXELFORMAT_RGB555
    
    return sdl2.SDL_PIXELFORMAT_RGB565


def create_stream_texture(renderer, sdl_fmt: int, width: int, height: int, linear: bool = False):
    sdl2.SDL_SetHint(sdl2.SDL_HINT_RENDER_SCALE_QUALITY, b"linear" if linear else b"nearest")
    tex = sdl2.SDL_CreateTexture(
        renderer, sdl_fmt, sdl2.SDL_TEXTUREACCESS_STREAMING, width, height
    )
    if not tex:
        raise RuntimeError(f"Failed to create SDL texture: {sdl2.SDL_GetError().decode()}")
    return tex

def build_scanline_texture(renderer, height: int, opacity: int = 96):
    
    scan_h = height * 2
    pattern = np.zeros((scan_h, 1, 4), dtype=np.uint8)
    pattern[1::2, 0, 3] = np.clip(opacity, 0, 255)

    sdl2.SDL_SetHint(sdl2.SDL_HINT_RENDER_SCALE_QUALITY, b"nearest")
    surface = sdl2.SDL_CreateRGBSurfaceWithFormatFrom(
        pattern.ctypes.data_as(ctypes.c_void_p),
        1,
        scan_h,
        32,
        4,
        sdl2.SDL_PIXELFORMAT_ABGR8888,
    )
    
    tex = sdl2.SDL_CreateTextureFromSurface(renderer, surface)
    sdl2.SDL_FreeSurface(surface)
    sdl2.SDL_SetTextureBlendMode(tex, sdl2.SDL_BLENDMODE_BLEND)
    
    return tex


def find_splash_image() -> Path | None:
    
    here = Path(__file__).resolve().parent
    candidates = [
        here / "images" / "snakebit.png",
        here.parent / "images" / "snakebit.png",
        here.parents[1] / "images" / "snakebit.png",
        Path.cwd() / "images" / "snakebit.png",
    ]
    
    for c in candidates:
        if c.exists():
            return c
    
    return None


def run_vyperdrive(rom_path: str | None = None,
                   core_path: str = "/usr/lib/libretro/genesis_plus_gx_libretro.so",
) -> None:
    
    
    current_rom: Path | None = Path(rom_path).expanduser().resolve() if rom_path else None
    default_rom_dir = current_rom.parent if current_rom is not None else Path.cwd()

    core = GenesisPlusGXCore(core_path)
    fps = 59.92274
    sample_rate = 44100

    if sdl2.SDL_Init(
        sdl2.SDL_INIT_VIDEO | sdl2.SDL_INIT_AUDIO | sdl2.SDL_INIT_GAMECONTROLLER
    ) != 0:
        raise RuntimeError(f"SDL_Init failed: {sdl2.SDL_GetError().decode()}")

    sdl2.SDL_SetHint(sdl2.SDL_HINT_MOUSE_AUTO_CAPTURE, b"1")
    # Prevent SDL2 from distorting mouse event coordinates
    # when switching between 320x224 (MD) and 256x192 (SMS)
    sdl2.SDL_SetHint(b"SDL_MOUSE_RELATIVE_SCALING", b"0")

    window = sdl2.SDL_CreateWindow(
        b"VyperDrive - version 0.5",
        sdl2.SDL_WINDOWPOS_CENTERED,
        sdl2.SDL_WINDOWPOS_CENTERED,
        960,
        672,
        sdl2.SDL_WINDOW_SHOWN | sdl2.SDL_WINDOW_RESIZABLE,
    )
    renderer = sdl2.SDL_CreateRenderer(window, -1, sdl2.SDL_RENDERER_ACCELERATED)

    desired_spec = sdl2.SDL_AudioSpec(freq=sample_rate,
                                      aformat=sdl2.AUDIO_S16LSB,
                                      channels=2,samples=1024)
    obtained_spec = sdl2.SDL_AudioSpec(0, 0, 0, 0)
    
    audio_dev = sdl2.SDL_OpenAudioDevice(None, 0, desired_spec, obtained_spec, 0)
    if audio_dev > 0:
        sdl2.SDL_PauseAudioDevice(audio_dev, 0)

    def calc_audio_limits(target_fps: float) -> int:
        rate = obtained_spec.freq if obtained_spec.freq > 0 else sample_rate
        bytes_per_sec = rate * 2 * 2
        
        return int(bytes_per_sec * (3.0 / max(30.0, target_fps)))

    max_queued_bytes = calc_audio_limits(fps)

    tex_w, tex_h = 320, 224
    tex_fmt = sdl2.SDL_PIXELFORMAT_RGB24
    cur_linear = False
    cur_scanline_alpha = 96

    texture = create_stream_texture(renderer, tex_fmt, tex_w, tex_h, linear=cur_linear)
    scanline_tex = build_scanline_texture(renderer, tex_h, opacity=cur_scanline_alpha)
    sdl2.SDL_RenderSetLogicalSize(renderer, tex_w, tex_h)

    rewind_buffer: deque[bytes] = deque(maxlen=90)
    running = True
    last_fps = 60.0

    def sync_overlay_hw() -> None:
        overlay.set_hardware_context(
            {
                "wram": core.get_memory_view(RETRO_MEMORY_SYSTEM_RAM),
                "sram": core.get_memory_view(RETRO_MEMORY_SAVE_RAM),
            }
        )

    def boot_rom(target_rom: Path) -> None:
        nonlocal fps, sample_rate, max_queued_bytes, tex_w, tex_h, tex_fmt, texture, scanline_tex
        if current_rom is not None and core.game_loaded:
            core.save_sram(current_rom.with_suffix(".srm"))

        rewind_buffer.clear()
        av_info = core.load_rom(target_rom)
        core.load_sram(target_rom.with_suffix(".srm"))

        fps = av_info.timing.fps if av_info.timing.fps > 0 else 59.92274
        sample_rate = int(av_info.timing.sample_rate) if av_info.timing.sample_rate > 0 else 48000
        max_queued_bytes = calc_audio_limits(fps)

        new_fmt = get_sdl_pixel_format(core.pixel_format)
        tex_w, tex_h = core.frame_width, core.frame_height
        tex_fmt = new_fmt
        
        sdl2.SDL_DestroyTexture(texture)
        sdl2.SDL_DestroyTexture(scanline_tex)
        
        texture = create_stream_texture(renderer,
                                        tex_fmt,
                                        tex_w,
                                        tex_h,
                                        linear=overlay.video.linear_filter
        )
        scanline_tex = build_scanline_texture(renderer,
                                              tex_h,
                                              opacity=overlay.video.scanline_alpha
        )
        
        sdl2.SDL_RenderSetLogicalSize(renderer, 320, tex_h // 2 if tex_h > 240 else tex_h)
        sync_overlay_hw()
        print(f"[GPGX] Booted {target_rom.name} ({tex_w}x{tex_h} @ {fps:.2f} FPS, {sample_rate} Hz)")

    def handle_reset() -> None:
        
        if current_rom is None or not core.game_loaded:
            return
        
        core.save_sram(current_rom.with_suffix(".srm"))
        rewind_buffer.clear()
        core.reset()

    def handle_power_off() -> None:
        nonlocal current_rom, tex_w, tex_h, tex_fmt, texture, scanline_tex
        if current_rom is not None and core.game_loaded:
            core.save_sram(current_rom.with_suffix(".srm"))
        core.unload_rom()
        current_rom = None
        rewind_buffer.clear()
        overlay.paused = False

        if audio_dev > 0:
            sdl2.SDL_ClearQueuedAudio(audio_dev)

        # Restore RGB24 texture & logical size for the idle splash + Doom fire
        tex_w, tex_h = splash_w, splash_h
        tex_fmt = sdl2.SDL_PIXELFORMAT_ABGR8888
        sdl2.SDL_DestroyTexture(texture)
        sdl2.SDL_DestroyTexture(scanline_tex)
        texture = create_stream_texture(renderer, tex_fmt, tex_w, tex_h, linear=False)
        sdl2.SDL_SetTextureBlendMode(texture, sdl2.SDL_BLENDMODE_BLEND)
        sdl2.SDL_UpdateTexture(texture,
                               None,
                               fg_rgba_base.ctypes.data_as(ctypes.c_void_p), tex_w * 4
        )
        scanline_tex = build_scanline_texture(
            renderer, tex_h, opacity=overlay.video.scanline_alpha
        )
        sdl2.SDL_RenderSetLogicalSize(renderer, tex_w, tex_h)
        sync_overlay_hw()
        print("[GPGX] Powered off -> returning to idle splash")


    def handle_load_rom(new_rom: Path) -> None:
        
        nonlocal current_rom
        current_rom = new_rom
        boot_rom(current_rom)
        #overlay.visible = False

    def handle_quit() -> None:
        
        nonlocal running
        running = False

    def handle_save_state(slot: int | None = None) -> None:
        
        if not core.game_loaded or current_rom is None:
            return
        
        s = overlay.state_slot if slot is None else slot
        
        blob = core.serialize_state(compress_level=3)
        if blob:
            state_path = current_rom.with_suffix(f".ss{s}")
            state_path.write_bytes(blob)
            print(f"[STATE] Saved -> {state_path.name} ({len(blob)} bytes)")

    def handle_load_state(slot: int | None = None) -> bool:
        
        if not core.game_loaded or current_rom is None:
            return False
        
        s = overlay.state_slot if slot is None else slot
        state_path = current_rom.with_suffix(f".ss{s}")
        if not state_path.exists():
            print(f"[STATE] No save state found: {state_path.name}")
            return False
        
        ok = core.deserialize_state(state_path.read_bytes())
        if ok:
            rewind_buffer.clear()
            print(f"[STATE] Loaded <- {state_path.name}")
        
        return ok

    overlay = VyperOverlay(
        window=window,
        renderer=renderer,
        rom_dir=default_rom_dir,
        on_reset=handle_reset,
        on_power_off=handle_power_off,
        on_load_rom=handle_load_rom,
        on_quit=handle_quit,
        on_save_state=handle_save_state,
        on_load_state=handle_load_state,
    )
    overlay.video.scanlines = True
    overlay.video.linear_filter = False

    def load_idle_splash(img_path: Path | None) -> np.ndarray | None:
        nonlocal texture, scanline_tex, tex_w, tex_h
        if img_path is None or not img_path.exists():
            return None
        try:
            from sdl2 import sdlimage

            raw_surf = sdlimage.IMG_Load(str(img_path).encode("utf-8"))
            if not raw_surf:
                return None
            rgb_surf = sdl2.SDL_ConvertSurfaceFormat(raw_surf, sdl2.SDL_PIXELFORMAT_RGB24, 0)
            sdl2.SDL_FreeSurface(raw_surf)
            if not rgb_surf:
                return None
            try:
                sw = int(rgb_surf.contents.w)
                sh = int(rgb_surf.contents.h)
                pitch = int(rgb_surf.contents.pitch)
                pixels = rgb_surf.contents.pixels
                if (sw, sh) != (tex_w, tex_h):
                    sdl2.SDL_DestroyTexture(texture)
                    sdl2.SDL_DestroyTexture(scanline_tex)
                    tex_w, tex_h = sw, sh
                    texture = create_stream_texture(
                        renderer, sdl2.SDL_PIXELFORMAT_RGB24, tex_w, tex_h, linear=False
                    )
                    scanline_tex = build_scanline_texture(
                        renderer, tex_h, opacity=overlay.video.scanline_alpha
                    )
                arr = np.empty((sh, pitch), dtype=np.uint8)
                ctypes.memmove(arr.ctypes.data, pixels, sh * pitch)
                print(f"[SPLASH] Loaded {img_path.name} ({sw}x{sh})")
                return np.ascontiguousarray(arr[:, : sw * 3].reshape((sh, sw, 3)))
            finally:
                sdl2.SDL_FreeSurface(rgb_surf)
        except Exception as exc:
            print(f"[SPLASH] Could not load {img_path}: {exc}")
            return None

    splash_bg = load_idle_splash(find_splash_image())
    splash_w, splash_h = tex_w, tex_h
    logo_base, logo_mask, logo_fire_mask = build_vyperdrive_boot_logo(
        tex_w, tex_h, bg_fb=splash_bg
    )
    yy, xx = np.indices((tex_h, tex_w), dtype=np.float32)
    logo_diag_grid = xx + yy * 0.85
    doom_fire = VyperDoomFire(tex_w, tex_h, pixel_scale=2)
    for _ in range(160):
        doom_fire.step()

    fire_tex = create_stream_texture(renderer,
                                     sdl2.SDL_PIXELFORMAT_RGB24,
                                     doom_fire.fw,
                                     doom_fire.fh,
                                     linear=False)

    # Pre-built RGBA foreground mask (alpha=0 where Doom fire shows through)
    fg_rgba_base = np.zeros((tex_h, tex_w, 4), dtype=np.uint8)
    fg_rgba_base[:, :, :3] = logo_base
    fg_rgba_base[:, :, 3] = np.where(logo_fire_mask, 0, 255)
    fg_rgba_work = fg_rgba_base.copy()


    if current_rom is not None:
        boot_rom(current_rom)
        #overlay.visible = False
    else:
        sdl2.SDL_DestroyTexture(texture)
        tex_fmt = sdl2.SDL_PIXELFORMAT_ABGR8888
        texture = create_stream_texture(renderer, tex_fmt, tex_w, tex_h, linear=False)
        sdl2.SDL_SetTextureBlendMode(texture, sdl2.SDL_BLENDMODE_BLEND)
        sdl2.SDL_RenderSetLogicalSize(renderer, tex_w, tex_h)
        sdl2.SDL_UpdateTexture(texture,
                               None,
                               fg_rgba_base.ctypes.data_as(ctypes.c_void_p), tex_w * 4
        )
    controller = None
    for idx in range(sdl2.SDL_NumJoysticks()):
        if sdl2.SDL_IsGameController(idx):
            controller = sdl2.SDL_GameControllerOpen(idx)
            if controller:
                name = sdl2.SDL_GameControllerName(controller).decode("utf-8", errors="replace")
                print(f"Controller connected: {name}")
                break

    kb_mask = 0xFF
    pad_mask = 0xFF
    stick_mask = 0xFF
    DEADZONE = 12000

    kb_rewind = False
    fast_forward = False
    event = sdl2.SDL_Event()
    frame = 0
    window_start = time.perf_counter()

    try:
        while running:
            frame_start = time.perf_counter()

            while sdl2.SDL_PollEvent(ctypes.byref(event)) != 0:
                if event.type == sdl2.SDL_QUIT:
                    running = False
                    continue

                if overlay.handle_event(event):
                    continue

                key_map = overlay.bindings.key_map
                pad_btn_map = overlay.bindings.pad_btn_map

                if event.type == sdl2.SDL_KEYDOWN:
                    sym = event.key.keysym.sym
                    if sym in key_map:
                        kb_mask &= ~key_map[sym]
                    elif sym == sdl2.SDLK_BACKSPACE:
                        kb_rewind = True
                    elif sym == sdl2.SDLK_TAB:
                        fast_forward = True
                    elif sym == sdl2.SDLK_F5:
                        handle_save_state()
                    elif sym == sdl2.SDLK_F8:
                        handle_load_state()

                elif event.type == sdl2.SDL_KEYUP:
                    sym = event.key.keysym.sym
                    if sym in key_map:
                        kb_mask |= key_map[sym]
                    elif sym == sdl2.SDLK_BACKSPACE:
                        kb_rewind = False
                    elif sym == sdl2.SDLK_TAB:
                        fast_forward = False
                elif event.type == sdl2.SDL_CONTROLLERDEVICEADDED and controller is None:
                    controller = sdl2.SDL_GameControllerOpen(event.cdevice.which)
                    if controller:
                        name = sdl2.SDL_GameControllerName(controller).decode("utf-8", errors="replace")
                        print(f"Controller connected: {name}")

                elif event.type == sdl2.SDL_CONTROLLERDEVICEREMOVED and controller is not None:
                    inst_id = sdl2.SDL_JoystickInstanceID(
                        sdl2.SDL_GameControllerGetJoystick(controller)
                    )
                    if event.cdevice.which == inst_id:
                        sdl2.SDL_GameControllerClose(controller)
                        controller = None
                        pad_mask = 0xFF
                        stick_mask = 0xFF
                        print("Controller disconnected")

                elif event.type == sdl2.SDL_CONTROLLERBUTTONDOWN:
                    btn = event.cbutton.button
                    if btn in pad_btn_map:
                        pad_mask &= ~pad_btn_map[btn]

                elif event.type == sdl2.SDL_CONTROLLERBUTTONUP:
                    btn = event.cbutton.button
                    if btn in pad_btn_map:
                        pad_mask |= pad_btn_map[btn]

                elif event.type == sdl2.SDL_CONTROLLERAXISMOTION:
                    axis = event.caxis.axis
                    val = event.caxis.value
                    if axis == sdl2.SDL_CONTROLLER_AXIS_LEFTX:
                        stick_mask = (stick_mask | 0x0C) & ~(
                            0x04 if val < -DEADZONE else (0x08 if val > DEADZONE else 0)
                        )
                    elif axis == sdl2.SDL_CONTROLLER_AXIS_LEFTY:
                        stick_mask = (stick_mask | 0x03) & ~(
                            0x01 if val < -DEADZONE else (0x02 if val > DEADZONE else 0)
                        )

            pad_state = kb_mask & pad_mask & stick_mask
            is_idle = not core.game_loaded
            is_paused = overlay.paused or is_idle
            is_rewinding = kb_rewind and not is_paused

            if not is_paused:
                if is_rewinding:
                    if rewind_buffer and frame % 2 == 0:
                        if core.deserialize_state(rewind_buffer.pop()):
                            core.step_frame()
                else:
                    core.apply_vyper_pad_mask(pad_state, port=0)
                    core.step_frame()
                    if frame % 10 == 0:
                        snap = core.serialize_state(compress_level=1)
                        if snap:
                            rewind_buffer.append(snap)

            if overlay.video.scanline_alpha != cur_scanline_alpha:
                cur_scanline_alpha = overlay.video.scanline_alpha
                sdl2.SDL_DestroyTexture(scanline_tex)
                scanline_tex = build_scanline_texture(renderer, tex_h, opacity=cur_scanline_alpha)

            if is_idle:
                # 1. Step tiny fire grid on CPU & upload small texture to GPU
                fire_small = doom_fire.step()
                sdl2.SDL_UpdateTexture(
                    fire_tex, None, fire_small.ctypes.data_as(ctypes.c_void_p), doom_fire.fw * 3
                )

                # 2. Update foreground sheen only during active sweep frames
                cycle = frame % (165 + 125)
                if cycle < 165:
                    shimmer_rgb = render_boot_logo_frame(logo_base, logo_mask, logo_diag_grid, frame)
                    fg_rgba_work[:, :, :3] = shimmer_rgb
                    sdl2.SDL_UpdateTexture(
                        texture, None, fg_rgba_work.ctypes.data_as(ctypes.c_void_p), tex_w * 4
                    )
                elif cycle == 165:
                    # Reset once at end of sweep; zero uploads during 125-frame pause
                    sdl2.SDL_UpdateTexture(
                        texture, None, fg_rgba_base.ctypes.data_as(ctypes.c_void_p), tex_w * 4
                    )
            else:
                cur_fmt = get_sdl_pixel_format(core.pixel_format)
                need_recreate = (
                    (core.frame_width != tex_w)
                    or (core.frame_height != tex_h)
                    or (cur_fmt != tex_fmt)
                    or (overlay.video.linear_filter != cur_linear)
                )
                if need_recreate:
                    tex_w = core.frame_width
                    tex_h = core.frame_height
                    tex_fmt = cur_fmt
                    cur_linear = overlay.video.linear_filter
                    sdl2.SDL_DestroyTexture(texture)
                    sdl2.SDL_DestroyTexture(scanline_tex)
                    texture = create_stream_texture(
                        renderer, tex_fmt, tex_w, tex_h, linear=cur_linear
                    )
                    scanline_tex = build_scanline_texture(
                        renderer, tex_h, opacity=cur_scanline_alpha
                    )
                    logical_h = tex_h // 2 if tex_h > 240 else tex_h
                    sdl2.SDL_RenderSetLogicalSize(renderer, 320, logical_h)

                if core.frame_buffer:
                    sdl2.SDL_UpdateTexture(texture, None, core.frame_buffer, core.frame_pitch)

            sdl2.SDL_RenderClear(renderer)
            if is_idle:
                sdl2.SDL_RenderCopy(renderer, fire_tex, None, None)
            sdl2.SDL_RenderCopy(renderer, texture, None, None)
            if overlay.video.scanlines:
                sdl2.SDL_RenderCopy(renderer, scanline_tex, None, None)


            rom_label = current_rom.name if current_rom is not None else "No ROM Loaded"
            overlay.render(rom_label, last_fps, rewinding=is_rewinding)
            sdl2.SDL_RenderPresent(renderer)

            if audio_dev > 0:
                if is_paused or is_rewinding or fast_forward:
                    sdl2.SDL_ClearQueuedAudio(audio_dev)
                elif core.audio_buffer:
                    audio_bytes = bytes(core.audio_buffer)
                    sdl2.SDL_QueueAudio(audio_dev, audio_bytes, len(audio_bytes))
                    while sdl2.SDL_GetQueuedAudioSize(audio_dev) > max_queued_bytes:
                        time.sleep(0.001)

            if is_paused or is_rewinding:
                target_dt = 1.0 / 60.0
                elapsed = time.perf_counter() - frame_start
                if elapsed < target_dt - 0.001:
                    time.sleep(target_dt - elapsed - 0.0005)

            frame += 1
            if frame % 60 == 0:
                now = time.perf_counter()
                last_fps = 60.0 / max(1e-6, now - window_start)
                window_start = now
                if current_rom is not None and core.game_loaded and frame % 300 == 0:
                    core.save_sram(current_rom.with_suffix(".srm"))

    finally:
        if current_rom is not None and core.game_loaded:
            core.save_sram(current_rom.with_suffix(".srm"))
        overlay.shutdown()
        if controller is not None:
            sdl2.SDL_GameControllerClose(controller)
        if audio_dev > 0:
            sdl2.SDL_CloseAudioDevice(audio_dev)
        sdl2.SDL_DestroyTexture(fire_tex)
        sdl2.SDL_DestroyTexture(texture)
        sdl2.SDL_DestroyTexture(scanline_tex)
        sdl2.SDL_DestroyRenderer(renderer)
        sdl2.SDL_DestroyWindow(window)
        sdl2.SDL_Quit()
        core.close()


if __name__ == "__main__":
    rom_arg = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else None
    core_arg = sys.argv[2] if len(sys.argv) > 2 else "/usr/lib/libretro/genesis_plus_gx_libretro.so"
    run_vyperdrive(rom_arg, core_arg)



'''def main(rom_path: str, core_path: str = "/usr/lib/libretro/genesis_plus_gx_libretro.so"):
    # 1. Initialize Genesis Plus GX Core & Load ROM
    core = GenesisPlusGXCore(core_path)
    av_info = core.load_rom(rom_path)

    fps = av_info.timing.fps if av_info.timing.fps > 0 else 59.92274
    sample_rate = int(av_info.timing.sample_rate) if av_info.timing.sample_rate > 0 else 44100
    target_frame_time = 1.0 / fps

    # 2. Initialize SDL2 Video + Audio
    if sdl2.SDL_Init(sdl2.SDL_INIT_VIDEO | sdl2.SDL_INIT_AUDIO) != 0:
        raise RuntimeError(f"SDL_Init failed: {sdl2.SDL_GetError().decode()}")

    # Nearest-neighbor crisp pixel scaling
    sdl2.SDL_SetHint(sdl2.SDL_HINT_RENDER_SCALE_QUALITY, b"0")

    scale = 3
    window = sdl2.SDL_CreateWindow(
        b"Genesis Plus GX - PySDL2",
        sdl2.SDL_WINDOWPOS_CENTERED,
        sdl2.SDL_WINDOWPOS_CENTERED,
        320 * scale,
        224 * scale,
        sdl2.SDL_WINDOW_SHOWN | sdl2.SDL_WINDOW_RESIZABLE,
    )

    # Note: Omit SDL_RENDERER_PRESENTVSYNC so audio queue pacing controls timing cleanly
    renderer = sdl2.SDL_CreateRenderer(window, -1, sdl2.SDL_RENDERER_ACCELERATED)
    sdl2.SDL_RenderSetLogicalSize(renderer, 320, 224)

    # 3. Initialize SDL2 Audio Queue (16-bit signed stereo PCM)
    desired_spec = sdl2.SDL_AudioSpec(
        freq=sample_rate,
        aformat=sdl2.AUDIO_S16LSB,
        channels=2,
        samples=1024,
    )
    obtained_spec = sdl2.SDL_AudioSpec(0, 0, 0, 0)
    audio_dev = sdl2.SDL_OpenAudioDevice(None, 0, desired_spec, obtained_spec, 0)
    if audio_dev == 0:
        raise RuntimeError(f"SDL_OpenAudioDevice failed: {sdl2.SDL_GetError().decode()}")

    # Start audio playback (unpause)
    sdl2.SDL_PauseAudioDevice(audio_dev, 0)

    # Bytes per second = sample_rate * 2 channels * 2 bytes per sample
    bytes_per_sec = obtained_spec.freq * 2 * 2
    # Keep ~3 frames (~50ms) of audio buffered to prevent underruns without adding lag
    max_queued_bytes = int(bytes_per_sec * (3.0 / fps))

    # 4. Initial Streaming Texture
    tex_w = core.frame_width
    tex_h = core.frame_height
    tex_fmt = get_sdl_pixel_format(core.pixel_format)
    texture = create_stream_texture(renderer, tex_fmt, tex_w, tex_h)

    event = sdl2.SDL_Event()
    running = True
    fast_forward = False

    try:
        while running:
            frame_start = time.perf_counter()

            # --- Poll SDL Events ---
            while sdl2.SDL_PollEvent(ctypes.byref(event)) != 0:
                if event.type == sdl2.SDL_QUIT:
                    running = False
                elif event.type in (sdl2.SDL_KEYDOWN, sdl2.SDL_KEYUP):
                    is_down = event.type == sdl2.SDL_KEYDOWN
                    sym = event.key.keysym.sym

                    if sym == sdl2.SDLK_ESCAPE and is_down:
                        running = False
                    elif sym == sdl2.SDLK_TAB:
                        fast_forward = is_down
                    elif sym in KEYMAP:
                        core.set_button(0, KEYMAP[sym], is_down)

            # --- Run 1 Emulated Frame ---
            core.step_frame()

            # --- Dynamic Resolution / Pixel Format Check ---
            cur_fmt = get_sdl_pixel_format(core.pixel_format)
            if (core.frame_width != tex_w) or (core.frame_height != tex_h) or (cur_fmt != tex_fmt):
                tex_w = core.frame_width
                tex_h = core.frame_height
                tex_fmt = cur_fmt
                sdl2.SDL_DestroyTexture(texture)
                texture = create_stream_texture(renderer, tex_fmt, tex_w, tex_h)
                # Update logical aspect ratio (handle 448px interlaced mode cleanly)
                logical_h = tex_h // 2 if tex_h > 240 else tex_h
                sdl2.SDL_RenderSetLogicalSize(renderer, 320, logical_h)

            # --- Upload Framebuffer to GPU Texture ---
            if core.frame_buffer:
                sdl2.SDL_UpdateTexture(
                    texture,
                    None,
                    core.frame_buffer,
                    core.frame_pitch,
                )

            sdl2.SDL_RenderClear(renderer)
            sdl2.SDL_RenderCopy(renderer, texture, None, None)
            sdl2.SDL_RenderPresent(renderer)

            # --- Queue Audio & Sync Timing ---
            if core.audio_buffer:
                if fast_forward:
                    # Drop queued audio during fast-forward so pitch doesn't lag behind
                    sdl2.SDL_ClearQueuedAudio(audio_dev)
                else:
                    audio_bytes = bytes(core.audio_buffer)
                    sdl2.SDL_QueueAudio(audio_dev, audio_bytes, len(audio_bytes))

                    # Audio-driven pacing: yield briefly while audio queue has >3 frames buffered
                    while sdl2.SDL_GetQueuedAudioSize(audio_dev) > max_queued_bytes:
                        time.sleep(0.001)

            # Fallback sleep cap if audio device wasn't throttling (e.g., muted/dummy driver)
            if not fast_forward:
                elapsed = time.perf_counter() - frame_start
                remaining = target_frame_time - elapsed
                if remaining > 0.001:
                    time.sleep(remaining - 0.0005)

    finally:
        sdl2.SDL_CloseAudioDevice(audio_dev)
        sdl2.SDL_DestroyTexture(texture)
        sdl2.SDL_DestroyRenderer(renderer)
        sdl2.SDL_DestroyWindow(window)
        sdl2.SDL_Quit()
        core.close()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python run_gpgx.py <path_to_rom.md> [path_to_core.so]")
        sys.exit(1)

    rom = sys.argv[1]
    core_so = sys.argv[2] if len(sys.argv) > 2 else "/usr/lib/libretro/genesis_plus_gx_libretro.so"
    main(rom, core_so)
'''