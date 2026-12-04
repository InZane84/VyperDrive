import ctypes
import socket
import struct
import sys
import time
import zlib
import numpy as np
import sdl2

# --- Protocol Constants ---
MSG_HELLO     = 0x00
MSG_WELCOME   = 0x01
MSG_KEYFRAME  = 0x02
MSG_DELTA     = 0x03
MSG_INPUT_ACK = 0x04
MSG_BYE       = 0x05

CODEC_ZLIB = 2
VIDEO_HEADER_FMT = "<BBIIHHHII"
VIDEO_HEADER_SIZE = struct.calcsize(VIDEO_HEADER_FMT)
INPUT_PACKET_FMT = "<BHII"

HISTORY_BUFFER_SIZE = 32
HELLO_RETRY_SEC = 0.5
HOST_TIMEOUT_SEC = 5.0

# --- Vectorized Mu-Law Audio Decoder ---
_MU = 255.0
_LOG_1_PLUS_MU = np.log1p(_MU)


def decode_audio(adpcm_bytes: bytes) -> bytes:
    if not adpcm_bytes:
        return b""
    encoded = np.frombuffer(adpcm_bytes, dtype=np.int8).astype(np.float32) / 127.0
    mag = (np.expm1(np.abs(encoded) * _LOG_1_PLUS_MU)) / _MU
    samples = np.clip(np.sign(encoded) * mag * 32767.0, -32768, 32767).astype(np.int16)
    return samples.tobytes()


# --- SDL2 Audio Jitter Buffer ---
class AudioJitterBuffer:
    def __init__(self, sample_rate: int = 44100):
        self.sample_rate = sample_rate
        self.bytes_per_sample = 4
        self.device_id = 0
        self._open_device(sample_rate)

    def _open_device(self, sample_rate: int):
        if self.device_id:
            sdl2.SDL_CloseAudioDevice(self.device_id)
        self.sample_rate = sample_rate
        bytes_per_sec = sample_rate * self.bytes_per_sample
        self.target_bytes = int(bytes_per_sec * 0.055)
        self.max_bytes = int(bytes_per_sec * 0.130)
        self.min_bytes = int(bytes_per_sec * 0.015)

        want = sdl2.SDL_AudioSpec(
            freq=sample_rate, aformat=sdl2.AUDIO_S16LSB, channels=2, samples=512
        )
        have = sdl2.SDL_AudioSpec(0, 0, 0, 0)
        self.device_id = sdl2.SDL_OpenAudioDevice(None, 0, want, have, 0)
        if self.device_id:
            sdl2.SDL_PauseAudioDevice(self.device_id, 0)

    def set_sample_rate(self, sample_rate: int):
        if sample_rate != self.sample_rate and sample_rate > 0:
            self._open_device(sample_rate)

    def push_pcm(self, pcm_bytes: bytes):
        if not self.device_id or not pcm_bytes:
            return
        queued = sdl2.SDL_GetQueuedAudioSize(self.device_id)
        if queued > self.max_bytes:
            sdl2.SDL_ClearQueuedAudio(self.device_id)
            queued = 0
        if queued < self.min_bytes:
            pad_len = max(0, self.target_bytes - queued)
            pad_len -= pad_len % self.bytes_per_sample
            if pad_len > 0:
                sdl2.SDL_QueueAudio(self.device_id, b"\x00" * pad_len, pad_len)
        sdl2.SDL_QueueAudio(self.device_id, pcm_bytes, len(pcm_bytes))

    def close(self):
        if self.device_id:
            sdl2.SDL_CloseAudioDevice(self.device_id)


# --- Netplay Client ---
class NetplayClient:
    def __init__(self, host_ip: str, port: int = 27015, player_name: str = "RemoteGuest"):
        self.host_addr = (host_ip, port)
        self.player_name = player_name[:32]
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self.connected = False
        self.last_hello_time = 0.0
        self.last_host_seen = 0.0
        self.frame_history = {}
        self.latest_frame_id = -1
        self.latest_fb = None
        self.audio = AudioJitterBuffer(44100)
        self.stats = {"connected": False, "kbps_in": 0.0, "frame_id": -1, "rtt_ms": 0.0, "jitter_ms": 0.0}
        self._bytes_recv = 0
        self._last_stat = time.monotonic()

    def connect(self):
        now = time.monotonic()
        if (now - self.last_hello_time) >= HELLO_RETRY_SEC:
            pkt = struct.pack("<BB", MSG_HELLO, 1) + self.player_name.encode("utf-8")
            try:
                self.sock.sendto(pkt, self.host_addr)
            except OSError:
                pass
            self.last_hello_time = now

    def send_input(self, joypad_mask: int):
        if not self.connected:
            self.connect()
            return
        now_ms = int(time.monotonic() * 1000) & 0xFFFFFFFF
        pkt = struct.pack(
            INPUT_PACKET_FMT, MSG_INPUT_ACK, joypad_mask & 0xFFFF, max(0, self.latest_frame_id), now_ms
        )
        try:
            self.sock.sendto(pkt, self.host_addr)
        except OSError:
            pass

    def poll(self):
        now = time.monotonic()
        if not self.connected:
            self.connect()
        new_frame = False

        while True:
            try:
                data, _ = self.sock.recvfrom(65535)
            except (BlockingIOError, OSError):
                break
            if not data:
                continue

            self._bytes_recv += len(data)
            msg_type = data[0]

            if msg_type == MSG_WELCOME and len(data) >= 6:
                _, _, sample_rate = struct.unpack("<BBI", data[:6])
                self.connected = True
                self.last_host_seen = now
                self.frame_history.clear()
                self.latest_frame_id = -1
                self.audio.set_sample_rate(sample_rate)
                self.stats["connected"] = True

            elif msg_type in (MSG_KEYFRAME, MSG_DELTA) and len(data) >= VIDEO_HEADER_SIZE:
                self.connected = True
                self.last_host_seen = now
                _, _, fid, base_id, w, h, raw_audio_len, comp_len, echoed_ts = struct.unpack(
                    VIDEO_HEADER_FMT, data[:VIDEO_HEADER_SIZE]
                )

                if echoed_ts > 0:
                    rtt = float(((int(now * 1000) & 0xFFFFFFFF) - echoed_ts) & 0xFFFFFFFF)
                    if 0.0 <= rtt < 5000.0:
                        prev_rtt = self.stats["rtt_ms"] or rtt
                        self.stats["rtt_ms"] = 0.85 * prev_rtt + 0.15 * rtt
                        self.stats["jitter_ms"] = 0.85 * self.stats["jitter_ms"] + 0.15 * abs(rtt - prev_rtt)

                if len(data) < VIDEO_HEADER_SIZE + comp_len or fid <= self.latest_frame_id:
                    continue

                decompressed = zlib.decompress(
                    data[VIDEO_HEADER_SIZE : VIDEO_HEADER_SIZE + comp_len]
                )
                audio_bytes = decompressed[:raw_audio_len]
                raw_video = decompressed[raw_audio_len:]

                if audio_bytes:
                    self.audio.push_pcm(decode_audio(audio_bytes))

                incoming = np.frombuffer(raw_video, dtype=np.uint16).reshape((h, w))
                if msg_type == MSG_KEYFRAME:
                    reconstructed = incoming.copy()
                else:
                    base_fb = self.frame_history.get(base_id)
                    if base_fb is None or base_fb.shape != (h, w):
                        continue
                    reconstructed = np.bitwise_xor(base_fb, incoming)

                self.frame_history[fid] = reconstructed
                for k in [k for k in self.frame_history if k < fid - HISTORY_BUFFER_SIZE]:
                    del self.frame_history[k]

                self.latest_frame_id = fid
                self.latest_fb = reconstructed
                self.stats["frame_id"] = fid
                new_frame = True

            elif msg_type == MSG_BYE:
                self.connected = False
                self.stats["connected"] = False
                break

        if self.connected and (now - self.last_host_seen) > HOST_TIMEOUT_SEC:
            self.connected = False
            self.stats["connected"] = False

        if (now - self._last_stat) >= 1.0:
            self.stats["kbps_in"] = (self._bytes_recv * 8.0) / ((now - self._last_stat) * 1000.0)
            self._bytes_recv = 0
            self._last_stat = now

        return self.latest_fb if new_frame else None

    def close(self):
        if self.connected:
            try:
                self.sock.sendto(struct.pack("<B", MSG_BYE), self.host_addr)
            except OSError:
                pass
        self.audio.close()
        self.sock.close()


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
            mask |= (1 << bit)
    return mask


def read_controller_mask(controller) -> int:
    if not controller:
        return 0
    mask = 0
    for btn, bit in PAD_BTN_MAP.items():
        if sdl2.SDL_GameControllerGetButton(controller, btn):
            mask |= (1 << bit)

    lx = sdl2.SDL_GameControllerGetAxis(controller, sdl2.SDL_CONTROLLER_AXIS_LEFTX)
    ly = sdl2.SDL_GameControllerGetAxis(controller, sdl2.SDL_CONTROLLER_AXIS_LEFTY)
    if lx < -STICK_DEADZONE:
        mask |= (1 << 6)  # Left
    elif lx > STICK_DEADZONE:
        mask |= (1 << 7)  # Right
    if ly < -STICK_DEADZONE:
        mask |= (1 << 4)  # Up
    elif ly > STICK_DEADZONE:
        mask |= (1 << 5)  # Down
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
    host_ip = sys.argv[1] if len(sys.argv) > 1 else input("Enter Host IP: ").strip()
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 27015

    sdl2.SDL_Init(sdl2.SDL_INIT_VIDEO | sdl2.SDL_INIT_AUDIO | sdl2.SDL_INIT_GAMECONTROLLER)
    window = sdl2.SDL_CreateWindow(
        b"VyperSync Guest Client",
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

    # Open first connected controller if already plugged in
    controller = None
    pad_name = "Keyboard"
    for idx in range(sdl2.SDL_NumJoysticks()):
        if sdl2.SDL_IsGameController(idx):
            controller = sdl2.SDL_GameControllerOpen(idx)
            if controller:
                pad_name = sdl2.SDL_GameControllerName(controller).decode("utf-8", errors="replace")
                print(f"[INPUT] Controller connected: {pad_name}")
                break

    client = NetplayClient(host_ip=host_ip, port=port)
    event = sdl2.SDL_Event()
    running = True

    while running:
        while sdl2.SDL_PollEvent(ctypes.byref(event)) != 0:
            if event.type == sdl2.SDL_QUIT:
                running = False

            elif event.type == sdl2.SDL_KEYDOWN:
                if event.key.keysym.sym == sdl2.SDLK_F2:
                    # Toggle Nearest <-> Linear scaling filter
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

        # Combine keyboard + controller bitmasks seamlessly
        combined_mask = read_keyboard_mask() | read_controller_mask(controller)
        client.send_input(combined_mask)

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