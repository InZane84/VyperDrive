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
import sdl2
from .netplay_client import NetplayClient

# Standard Libretro JOYPAD bit positions (matches Genesis 3/6-button mapping)
RETRO_B      = 0
RETRO_Y      = 1
RETRO_SELECT = 2
RETRO_START  = 3
RETRO_UP     = 4
RETRO_DOWN   = 5
RETRO_LEFT   = 6
RETRO_RIGHT  = 7
RETRO_A      = 8
RETRO_X      = 9

KEY_MAP = {
    sdl2.SDL_SCANCODE_UP:     RETRO_UP,
    sdl2.SDL_SCANCODE_DOWN:   RETRO_DOWN,
    sdl2.SDL_SCANCODE_LEFT:   RETRO_LEFT,
    sdl2.SDL_SCANCODE_RIGHT:  RETRO_RIGHT,
    sdl2.SDL_SCANCODE_Z:      RETRO_Y,       # Genesis A
    sdl2.SDL_SCANCODE_X:      RETRO_B,       # Genesis B
    sdl2.SDL_SCANCODE_C:      RETRO_A,       # Genesis C
    sdl2.SDL_SCANCODE_RETURN: RETRO_START,   # Genesis Start
    sdl2.SDL_SCANCODE_RSHIFT: RETRO_SELECT,  # Genesis Mode
}


def read_keyboard_mask() -> int:
    numkeys = ctypes.c_int()
    state = sdl2.SDL_GetKeyboardState(ctypes.byref(numkeys))
    mask = 0
    for scancode, bit in KEY_MAP.items():
        if scancode < numkeys.value and state[scancode]:
            mask |= (1 << bit)
    return mask

def main():
    sdl2.SDL_Init(sdl2.SDL_INIT_VIDEO | sdl2.SDL_INIT_AUDIO | sdl2.SDL_INIT_GAMECONTROLLER)

    window = sdl2.SDL_CreateWindow(
        b"VyperSync Guest Client (Localhost Test)",
        sdl2.SDL_WINDOWPOS_CENTERED,
        sdl2.SDL_WINDOWPOS_CENTERED,
        960,
        672,
        sdl2.SDL_WINDOW_SHOWN | sdl2.SDL_WINDOW_RESIZABLE,
    )
    renderer = sdl2.SDL_CreateRenderer(
        window, -1, sdl2.SDL_RENDERER_ACCELERATED | sdl2.SDL_RENDERER_PRESENTVSYNC
    )

    tex_w, tex_h = 320, 224
    texture = sdl2.SDL_CreateTexture(
        renderer,
        sdl2.SDL_PIXELFORMAT_RGB565,
        sdl2.SDL_TEXTUREACCESS_STREAMING,
        tex_w,
        tex_h,
    )

    client = NetplayClient(host_ip="127.0.0.1", port=27015, player_name="LocalGuest")
    event = sdl2.SDL_Event()
    running = True

    while running:
        while sdl2.SDL_PollEvent(ctypes.byref(event)) != 0:
            if event.type == sdl2.SDL_QUIT:
                running = False

        # 1. Poll incoming video/audio from Host
        fb = client.poll()

        # 2. Upload new RGB565 frame to SDL2 streaming texture
        if fb is not None:
            h, w = fb.shape
            if (w, h) != (tex_w, tex_h):
                sdl2.SDL_DestroyTexture(texture)
                tex_w, tex_h = w, h
                texture = sdl2.SDL_CreateTexture(
                    renderer,
                    sdl2.SDL_PIXELFORMAT_RGB565,
                    sdl2.SDL_TEXTUREACCESS_STREAMING,
                    tex_w,
                    tex_h,
                )
            sdl2.SDL_UpdateTexture(texture, None, fb.ctypes.data, tex_w * 2)

        # 3. Send local P2 controller mask + ACK back to Host
        mask = read_keyboard_mask()
        client.send_input(mask)

        # 4. Present frame
        sdl2.SDL_RenderClear(renderer)
        sdl2.SDL_RenderCopy(renderer, texture, None, None)
        sdl2.SDL_RenderPresent(renderer)

        # Update window title with live telemetry
        sdl2.SDL_SetWindowTitle(
            window,
            f"VyperSync Guest | Connected: {client.stats['connected']} | "
            f"In: {client.stats['kbps_in']:.1f} kbps | Frame: {client.stats['frame_id']}".encode(),
        )

    client.close()
    sdl2.SDL_DestroyTexture(texture)
    sdl2.SDL_DestroyRenderer(renderer)
    sdl2.SDL_DestroyWindow(window)
    sdl2.SDL_Quit()


if __name__ == "__main__":
    main()
