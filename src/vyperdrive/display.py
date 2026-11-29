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
import numpy as np
import sdl2
import sdl2.ext


class VyperDisplay:
    """
    PySDL2 live window showing:
      - Left:  320x224 rendered VDP output (Neural VDP or fallback)
      - Right: 32x64 grid of all 2,048 8x8 4bpp VRAM tiles
    Controls:
      - Keys 1, 2, 3, 4: Switch CRAM palette line (0-3) for the VRAM tile viewer
      - ESC / Close Window: Quit
    """

    def __init__(self, title: str = "VyperDrive - Mega Drive Neural Emulator"):
        sdl2.SDL_Init(sdl2.SDL_INIT_VIDEO | sdl2.SDL_INIT_EVENTS)

        # Window layout: 640x448 (2x main screen) + 256x448 (VRAM tile sheet) = 896x448
        self.win_w = 896
        self.win_h = 448
        self.window = sdl2.SDL_CreateWindow(
            title.encode("utf-8"),
            sdl2.SDL_WINDOWPOS_CENTERED,
            sdl2.SDL_WINDOWPOS_CENTERED,
            self.win_w,
            self.win_h,
            sdl2.SDL_WINDOW_SHOWN,
        )
        self.renderer = sdl2.SDL_CreateRenderer(
            self.window,
            -1,
            sdl2.SDL_RENDERER_ACCELERATED | sdl2.SDL_RENDERER_PRESENTVSYNC,
        )

        # Streaming textures for zero-copy NumPy buffer uploads (RGB24)
        self.main_tex = sdl2.SDL_CreateTexture(
            self.renderer,
            sdl2.SDL_PIXELFORMAT_RGB24,
            sdl2.SDL_TEXTUREACCESS_STREAMING,
            320,
            224,
        )
        self.vram_tex = sdl2.SDL_CreateTexture(
            self.renderer,
            sdl2.SDL_PIXELFORMAT_RGB24,
            sdl2.SDL_TEXTUREACCESS_STREAMING,
            256,
            512,
        )

        self.main_rect = sdl2.SDL_Rect(0, 0, 640, 448)
        self.vram_rect = sdl2.SDL_Rect(640, 0, 256, 448)

        self.active_palette = 0  # CRAM palette line 0..3
        self.running = True

    def poll_events(self, bus) -> bool:
        """Processes window events and maps keyboard keys to Mega Drive Joypad 1."""
        event = sdl2.SDL_Event()
        while sdl2.SDL_PollEvent(ctypes.byref(event)) != 0:
            if event.type == sdl2.SDL_QUIT:
                self.running = False
            elif event.type == sdl2.SDL_KEYDOWN:
                sym = event.key.keysym.sym
                if sym == sdl2.SDLK_ESCAPE:
                    self.running = False
                elif sym == sdl2.SDLK_1:
                    self.active_palette = 0
                elif sym == sdl2.SDLK_2:
                    self.active_palette = 1
                elif sym == sdl2.SDLK_3:
                    self.active_palette = 2
                elif sym == sdl2.SDLK_4:
                    self.active_palette = 3

        # Map standard directional + Start/A/B/C keys to bus.pad1_state (active-low)
        keys = sdl2.SDL_GetKeyboardState(None)
        pad = 0xFF
        if keys[sdl2.SDL_SCANCODE_UP]:
            pad &= ~0x01
        if keys[sdl2.SDL_SCANCODE_DOWN]:
            pad &= ~0x02
        if keys[sdl2.SDL_SCANCODE_LEFT]:
            pad &= ~0x04
        if keys[sdl2.SDL_SCANCODE_RIGHT]:
            pad &= ~0x08
        if keys[sdl2.SDL_SCANCODE_Z]:  # Button B
            pad &= ~0x10
        if keys[sdl2.SDL_SCANCODE_X]:  # Button C
            pad &= ~0x20
        if keys[sdl2.SDL_SCANCODE_A]:  # Button A
            pad &= ~0x40
        if keys[sdl2.SDL_SCANCODE_RETURN]:  # Start
            pad &= ~0x80
        bus.pad1_state = pad

        return self.running

    def _decode_cram_palette(self, cram: np.ndarray, palette_line: int) -> np.ndarray:
        """Converts 16 Genesis BGR 3-3-3 colors in CRAM into an (16, 3) uint8 RGB LUT."""
        start = (palette_line & 0x03) * 32
        raw_bytes = cram[start : start + 32].reshape(16, 2)
        words = (raw_bytes[:, 0].astype(np.uint16) << 8) | raw_bytes[:, 1].astype(np.uint16)

        # If CRAM is still all zeros during early boot, fall back to a visible grayscale ramp
        if np.all(words == 0):
            ramp = np.linspace(0, 255, 16, dtype=np.uint8)
            return np.stack([ramp, ramp, ramp], axis=-1)

        r = (((words >> 1) & 0x07) * 36).astype(np.uint8)
        g = (((words >> 5) & 0x07) * 36).astype(np.uint8)
        b = (((words >> 9) & 0x07) * 36).astype(np.uint8)
        return np.stack([r, g, b], axis=-1)

    def decode_vram_sheet(self, vram: np.ndarray, cram: np.ndarray) -> np.ndarray:
        """
        Vectorized 4bpp decoder for all 2,048 Mega Drive tiles (64 KB VRAM -> 256x512 RGB).
        Each 8x8 tile is 32 bytes (8 rows x 4 bytes, 2 pixels per byte).
        """
        # Reshape 65,536 bytes -> (2048 tiles, 8 rows, 4 bytes)
        tiles = vram.reshape(2048, 8, 4)

        # Unpack high nibble (left pixel) and low nibble (right pixel) -> (2048, 8, 8)
        hi = (tiles >> 4) & 0x0F
        lo = tiles & 0x0F
        pixels = np.empty((2048, 8, 8), dtype=np.uint8)
        pixels[:, :, 0::2] = hi
        pixels[:, :, 1::2] = lo

        # Arrange 2,048 tiles into a 64-row x 32-column grid -> (512, 256)
        grid = pixels.reshape(64, 32, 8, 8).transpose(0, 2, 1, 3).reshape(512, 256)

        # Map 4-bit color indices through active CRAM palette -> (512, 256, 3)
        lut = self._decode_cram_palette(cram, self.active_palette)
        return np.ascontiguousarray(lut[grid])

    def update(self, main_frame: np.ndarray, vram: np.ndarray, cram: np.ndarray) -> None:
        """Uploads both RGB buffers to SDL2 textures and presents the window."""
        main_contig = np.ascontiguousarray(main_frame, dtype=np.uint8)
        vram_sheet = self.decode_vram_sheet(vram, cram)

        sdl2.SDL_UpdateTexture(
            self.main_tex,
            None,
            main_contig.ctypes.data_as(ctypes.c_void_p),
            320 * 3,
        )
        sdl2.SDL_UpdateTexture(
            self.vram_tex,
            None,
            vram_sheet.ctypes.data_as(ctypes.c_void_p),
            256 * 3,
        )

        sdl2.SDL_RenderClear(self.renderer)
        sdl2.SDL_RenderCopy(self.renderer, self.main_tex, None, self.main_rect)
        sdl2.SDL_RenderCopy(self.renderer, self.vram_tex, None, self.vram_rect)
        sdl2.SDL_RenderPresent(self.renderer)

    def close(self) -> None:
        sdl2.SDL_DestroyTexture(self.main_tex)
        sdl2.SDL_DestroyTexture(self.vram_tex)
        sdl2.SDL_DestroyRenderer(self.renderer)
        sdl2.SDL_DestroyWindow(self.window)
        sdl2.SDL_Quit()
