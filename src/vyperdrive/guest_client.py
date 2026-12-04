import ctypes
import sys
import time
import sdl2

from vyperdrive.netplay_client import NetplayClient

# --- Keyboard & GameController Mappings (Libretro Joypad Bit Positions) ---
# Bits: B=0, Y=1, SELECT=2, START=3, UP=4, DOWN=5, LEFT=6, RIGHT=7, A=8, X=9, L=10, R=11
KEY_MAP = {
    sdl2.SDL_SCANCODE_UP: 4,
    sdl2.SDL_SCANCODE_DOWN: 5,
    sdl2.SDL_SCANCODE_LEFT: 6,
    sdl2.SDL_SCANCODE_RIGHT: 7,
    sdl2.SDL_SCANCODE_Z: 1,       # Genesis A
    sdl2.SDL_SCANCODE_X: 0,       # Genesis B
    sdl2.SDL_SCANCODE_C: 8,       # Genesis C
    sdl2.SDL_SCANCODE_A: 10,      # Genesis X
    sdl2.SDL_SCANCODE_S: 9,       # Genesis Y
    sdl2.SDL_SCANCODE_D: 11,      # Genesis Z
    sdl2.SDL_SCANCODE_RETURN: 3,  # Genesis Start
    sdl2.SDL_SCANCODE_RSHIFT: 2,  # Genesis Mode
}

PAD_BTN_MAP = {
    sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP: 4,
    sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN: 5,
    sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT: 6,
    sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT: 7,
    sdl2.SDL_CONTROLLER_BUTTON_X: 1,              # Genesis A (West face button)
    sdl2.SDL_CONTROLLER_BUTTON_A: 0,              # Genesis B (South face button)
    sdl2.SDL_CONTROLLER_BUTTON_B: 8,              # Genesis C (East face button)
    sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER: 10,  # Genesis X
    sdl2.SDL_CONTROLLER_BUTTON_Y: 9,              # Genesis Y (North face button)
    sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER: 11, # Genesis Z
    sdl2.SDL_CONTROLLER_BUTTON_START: 3,          # Genesis Start
    sdl2.SDL_CONTROLLER_BUTTON_BACK: 2,           # Genesis Mode
}

STICK_DEADZONE = 12000


def read_keyboard_mask() -> int:
    numkeys = ctypes.c_int()
    state = sdl2.SDL_GetKeyboardState(ctypes.byref(numkeys))
    mask = 0
    for sc, bit in KEY_MAP.items():
        if sc < numkeys.value and state[sc]:
            mask |= 1 << bit
    return mask


def read_controller_mask(controller) -> int:
    if not controller:
        return 0
    mask = 0
    for btn, bit in PAD_BTN_MAP.items():
        if sdl2.SDL_GameControllerGetButton(controller, btn):
            mask |= 1 << bit

    lx = sdl2.SDL_GameControllerGetAxis(controller, sdl2.SDL_CONTROLLER_AXIS_LEFTX)
    ly = sdl2.SDL_GameControllerGetAxis(controller, sdl2.SDL_CONTROLLER_AXIS_LEFTY)
    if lx < -STICK_DEADZONE:
        mask |= 1 << 6  # Left
    elif lx > STICK_DEADZONE:
        mask |= 1 << 7  # Right
    if ly < -STICK_DEADZONE:
        mask |= 1 << 4  # Up
    elif ly > STICK_DEADZONE:
        mask |= 1 << 5  # Down
    return mask


def create_stream_texture(renderer, width: int, height: int, linear: bool):
    sdl2.SDL_SetHint(sdl2.SDL_HINT_RENDER_SCALE_QUALITY, b"linear" if linear else b"nearest")
    return sdl2.SDL_CreateTexture(
        renderer,
        sdl2.SDL_PIXELFORMAT_RGB565,
        sdl2.SDL_TEXTUREACCESS_STREAMING,
        width,
        height,
    )


def main():
    host_puid = sys.argv[1].strip() if len(sys.argv) > 1 else input("Enter Host PUID: ").strip()

    sdl2.SDL_Init(sdl2.SDL_INIT_VIDEO | sdl2.SDL_INIT_AUDIO | sdl2.SDL_INIT_GAMECONTROLLER)
    window = sdl2.SDL_CreateWindow(
        b"VyperSync Guest Client (EOS P2P)",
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
    linear_filter = False
    texture = create_stream_texture(renderer, tex_w, tex_h, linear=linear_filter)
    sdl2.SDL_RenderSetLogicalSize(renderer, 320, tex_h)

    controller = None
    pad_name = "Keyboard"
    for idx in range(sdl2.SDL_NumJoysticks()):
        if sdl2.SDL_IsGameController(idx):
            controller = sdl2.SDL_GameControllerOpen(idx)
            if controller:
                pad_name = sdl2.SDL_GameControllerName(controller).decode("utf-8", errors="replace")
                print(f"[INPUT] Controller connected: {pad_name}")
                break

    print("[EOS] Logging in via Device ID...")
    client = NetplayClient(host_puid=host_puid)
    print(f"[EOS] Guest ready (Local PUID: {client.local_puid}). Connecting to Host...")

    event = sdl2.SDL_Event()
    running = True
    last_input_send = 0.0

    while running:
        while sdl2.SDL_PollEvent(ctypes.byref(event)) != 0:
            if event.type == sdl2.SDL_QUIT:
                running = False

            elif event.type == sdl2.SDL_KEYDOWN:
                if event.key.keysym.sym == sdl2.SDLK_F2:
                    linear_filter = not linear_filter
                    sdl2.SDL_DestroyTexture(texture)
                    texture = create_stream_texture(renderer, tex_w, tex_h, linear=linear_filter)
                    if client.latest_fb is not None:
                        sdl2.SDL_UpdateTexture(
                            texture, None, client.latest_fb.ctypes.data, tex_w * 2
                        )
                elif event.key.keysym.sym == sdl2.SDL_SCANCODE_F11:
                    flags = sdl2.SDL_GetWindowFlags(window)
                    is_fs = bool(flags & sdl2.SDL_WINDOW_FULLSCREEN_DESKTOP)
                    sdl2.SDL_SetWindowFullscreen(
                        window, 0 if is_fs else sdl2.SDL_WINDOW_FULLSCREEN_DESKTOP
                    )

            elif event.type == sdl2.SDL_CONTROLLERDEVICEADDED and controller is None:
                controller = sdl2.SDL_GameControllerOpen(event.cdevice.which)
                if controller:
                    pad_name = sdl2.SDL_GameControllerName(controller).decode("utf-8", errors="replace")
                    print(f"[INPUT] Controller connected: {pad_name}")

            elif event.type == sdl2.SDL_CONTROLLERDEVICEREMOVED and controller is not None:
                inst_id = sdl2.SDL_JoystickInstanceID(
                    sdl2.SDL_GameControllerGetJoystick(controller)
                )
                if event.cdevice.which == inst_id:
                    sdl2.SDL_GameControllerClose(controller)
                    controller = None
                    pad_name = "Keyboard"
                    print("[INPUT] Controller disconnected")

        fb = client.poll()
        if fb is not None:
            h, w = fb.shape
            if (w, h) != (tex_w, tex_h):
                sdl2.SDL_DestroyTexture(texture)
                tex_w, tex_h = w, h
                texture = create_stream_texture(renderer, tex_w, tex_h, linear=linear_filter)
                sdl2.SDL_RenderSetLogicalSize(renderer, 320, tex_h // 2 if tex_h > 240 else tex_h)
            sdl2.SDL_UpdateTexture(texture, None, fb.ctypes.data, tex_w * 2)

        # Combine keyboard + controller bitmasks, rate-limited to 60 Hz
        now = time.monotonic()
        if fb is not None or (now - last_input_send) >= (1.0 / 60.0):
            combined_mask = read_keyboard_mask() | read_controller_mask(controller)
            client.send_input(combined_mask)
            last_input_send = now

        sdl2.SDL_RenderClear(renderer)
        sdl2.SDL_RenderCopy(renderer, texture, None, None)
        sdl2.SDL_RenderPresent(renderer)

        filt_label = "Linear" if linear_filter else "Nearest"
        status_str = (
            f"Ping: {client.stats['rtt_ms']:.1f}ms (±{client.stats['jitter_ms']:.1f}ms)"
            if client.stats["connected"]
            else "Connecting..."
        )
        sdl2.SDL_SetWindowTitle(
            window,
            f"VyperSync Guest | {status_str} | In: {client.stats['kbps_in']:.1f} kbps | "
            f"Filter [F2]: {filt_label} | Pad: {pad_name}".encode(),
        )

    client.close()
    if controller is not None:
        sdl2.SDL_GameControllerClose(controller)
    sdl2.SDL_DestroyTexture(texture)
    sdl2.SDL_DestroyRenderer(renderer)
    sdl2.SDL_DestroyWindow(window)
    sdl2.SDL_Quit()


if __name__ == "__main__":
    main()
