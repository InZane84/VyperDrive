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


import struct
import threading
import queue
import time
import numpy as np

from .adpcm import encode_stereo_adpcm
from .eos_transport import EOSTransport


# i don't think we want to use lz4 if its present....
# Prefer LZ4 (~0.15ms/frame, GIL-free); fall back to built-in zlib level 1 (~1.5ms/frame)
try:
    import lz4.frame
    CODEC_ID = 1
    def compress_bytes(data: bytes) -> bytes:
        return lz4.frame.compress(data, compression_level=3)
except ImportError:
    import zlib
    CODEC_ID = 2
    def compress_bytes(data: bytes) -> bytes:
        return zlib.compress(data, level=1)


# Packet Types
MSG_HELLO     = 0x00  # Client -> Host: join request
MSG_WELCOME   = 0x01  # Host -> Client: accept + session config
MSG_KEYFRAME  = 0x02  # Host -> Client: full RGB565 frame + audio
MSG_DELTA     = 0x03  # Host -> Client: XOR delta frame + audio
MSG_INPUT_ACK = 0x04  # Client -> Host: P2 16-bit button mask + last_received_frame_id
MSG_BYE       = 0x05  # Either -> Either: clean disconnect

# Header: msg_type(B), codec(B), frame_id(I), base_frame_id(I), width(H), height(H), audio_len(H), video_len(I), echoed_client_ts(I)
VIDEO_HEADER_FMT = "<BBIIbHHHII"
VIDEO_HEADER_SIZE = struct.calcsize(VIDEO_HEADER_FMT)

# Client Input Packet: msg_type(B), button_mask(H), ack_frame_id(I), client_ts_ms(I)
INPUT_PACKET_FMT = "<BHII"
INPUT_PACKET_SIZE = struct.calcsize(INPUT_PACKET_FMT)

KEYFRAME_INTERVAL = 240       # Periodic keyframe every 3s
MAX_UNACKED_FRAMES = 24       # Force keyframe if client lags >4 frames (~66ms)
HISTORY_BUFFER_SIZE = 90     # Keep last 32 frames for exact base_frame XOR matching
CLIENT_TIMEOUT_SEC = 8.0     # Drop client if silent for 5s
SEND_EVERY_N_FRAMES = 2


class NetplayHost:
    def __init__(self, bind_ip: str = "0.0.0.0", port: int = 27015, sample_rate: int = 44100):
        self.bind_ip = bind_ip
        self.port = port
        self.sample_rate = sample_rate

        self.eos = None
        self.local_puid = ""
        self.force_relays = False
        self._applied_force_relays = False

        # Shared state read/written across threads
        self.client_addr = None
        self.client_name = ""
        self.last_client_seen = 0.0
        self.last_client_ts = 0
        self.p2_input_mask = 0        # Atomic int read by main thread for Port 2
        self.client_acked_frame = -1  # Latest frame_id confirmed by client
        self._last_keyframe_id = -1

        # Producer-Consumer queue (main thread -> network worker)
        self.tx_queue = queue.Queue(maxsize=2)

        # Worker-only state
        self.frame_id = 0
        self.frame_history = {}       # {frame_id: np.ndarray(uint16)}
        self.running = False
        self._pending_audio = bytearray()
        self.worker_thread = None

        # Live telemetry stats (for your ImGui overlay)
        self.stats = {
            "connected": False,
            "local_puid": "",
            "client_addr": None,
            "client_name": "",
            "kbps_out": 0.0,
            "last_pkt_bytes": 0,
            "codec": "LZ4" if CODEC_ID == 1 else "ZLIB",
        }
        self._bytes_sent_window = 0
        self._last_stat_time = time.monotonic()

    def start(self):
        if self.running:
            return
        self.running = True
        self.worker_thread = threading.Thread(
            target=self._worker_loop, name="VyperSync-HostNet", daemon=True
        )
        self.worker_thread.start()

    def stop(self):
        self.running = False
        if self.worker_thread:
            self.worker_thread.join(timeout=1.0)


    def get_p2_input(self) -> int:
        """Called from main 60Hz thread inside retro_input_state_t for port 1."""
        return self.p2_input_mask if self.client_addr is not None else 0

    def push_frame(self, fb_uint16: np.ndarray, audio_pcm_bytes: bytes):
        """
        Called from main 60Hz thread right after retro_run().
        Never blocks the main emulation loop.
        """
        if self.client_addr is None:
            return
        try:
            # Must copy fb_uint16 because libretro reuses its internal framebuffer memory!
            self.tx_queue.put_nowait((fb_uint16.copy(), audio_pcm_bytes))
        except queue.Full:
            # Drop outbound frame if network thread is saturated
            pass

    def push_raw_frame(
        self,
        fb_bytes: bytes,
        width: int,
        height: int,
        pitch: int,
        is_xrgb8888: bool,
        audio_pcm_bytes: bytes,
    ):
        """Called from main 60Hz thread; pushes raw bytes without doing any NumPy math on main thread."""
        if self.client_addr is None:
            return
        try:
            self.tx_queue.put_nowait((fb_bytes, width, height, pitch, is_xrgb8888, audio_pcm_bytes))
        except queue.Full:
            pass


    def _poll_incoming(self):
        """Drain all pending EOS P2P control packets from client."""
        if self.eos is None:
            return

        # Sync live Force Relays toggle from ImGui thread onto worker thread
        if self.force_relays != self._applied_force_relays:
            self.eos.set_force_relays(self.force_relays)
            self._applied_force_relays = self.force_relays

        self.eos.tick()
        now = time.monotonic()

        for data, sender_puid in self.eos.recv_control():
            if not data:
                continue

            msg_type = data[0]

            if msg_type == MSG_HELLO:
                # Client handshake: [0x00][proto_ver:B][name_utf8...]
                proto_ver = data[1] if len(data) > 1 else 1
                if proto_ver != 1:
                    continue
                name = data[2:34].decode("utf-8", errors="ignore").strip() or "Player 2"
                self.client_addr = sender_puid
                self.client_name = name
                self.last_client_seen = now
                self.p2_input_mask = 0
                self.client_acked_frame = -1
                self._last_keyframe_id = -1
                self.frame_history.clear()
                self._pending_audio.clear()

                # Send WELCOME: [0x01][codec:B][sample_rate:I]
                welcome_pkt = struct.pack("<BBI", MSG_WELCOME, CODEC_ID, self.sample_rate // 2)
                self.eos.send_control(sender_puid, welcome_pkt, reliable=True)

                self.stats["connected"] = True
                self.stats["client_addr"] = sender_puid
                self.stats["client_name"] = name

            elif msg_type == MSG_INPUT_ACK and sender_puid == self.client_addr:
                if len(data) >= INPUT_PACKET_SIZE:
                    _, mask, ack_id, client_ts = struct.unpack(INPUT_PACKET_FMT, data[:INPUT_PACKET_SIZE])
                    self.p2_input_mask = mask
                    self.last_client_ts = client_ts
                    if ack_id > self.client_acked_frame:
                        self.client_acked_frame = ack_id
                    self.last_client_seen = now

            elif msg_type == MSG_BYE and sender_puid == self.client_addr:
                self._disconnect_client()

        # Check client timeout
        if self.client_addr is not None and (now - self.last_client_seen) > CLIENT_TIMEOUT_SEC:
            self._disconnect_client()

    def _disconnect_client(self):
        self.client_addr = None
        self.client_name = ""
        self.p2_input_mask = 0
        self.client_acked_frame = -1
        self.frame_history.clear()
        self.stats["connected"] = False
        self.stats["client_addr"] = None
        self.stats["client_name"] = ""
        self.stats["kbps_out"] = 0.0

    def _worker_loop(self):


        self.eos = EOSTransport()
        self.local_puid = self.eos.wait_until_ready()
        self.stats["local_puid"] = self.local_puid
        print(f"[VyperSync] Host PUID: {self.local_puid}")

        try:
            while self.running:
                self._poll_incoming()

                try:
                    item = self.tx_queue.get(timeout=0.008)
                except queue.Empty:
                    self._update_stats()
                    continue

                if self.client_addr is None:
                    continue

                fb_bytes, w, h, pitch, is_xrgb8888, audio_bytes = item
                fid = self.frame_id
                self.frame_id += 1
                

                # Always encode & buffer ADPCM audio so audio stays continuous even at 30 FPS video
                if audio_bytes:
                    pcm = np.frombuffer(audio_bytes, dtype=np.int16).reshape(-1, 2)
                    # Trim to even frame count and average adjacent pairs (44100 Hz -> 22050 Hz)
                    even_len = (len(pcm) // 2) * 2
                    if even_len > 0:
                        pcm_22k = ((pcm[:even_len:2].astype(np.int32) + pcm[1:even_len:2].astype(np.int32)) >> 1).astype(np.int16)
                        self._pending_audio.extend(encode_stereo_adpcm(pcm_22k.tobytes()))

                # 1. Cadence pacing (1 = 60 FPS, 2 = 30 FPS)
                if (fid % SEND_EVERY_N_FRAMES) != 0:
                    self._update_stats()
                    continue

                # 2. Adaptive 60 -> 30 FPS pacing + hard backpressure cap
                queued_bytes = self.eos.outgoing_queue_bytes()
                if self.client_acked_frame >= 0 and queued_bytes > 65536:
                    self._update_stats()
                    continue
                if self.client_acked_frame >= 0 and queued_bytes > 12288 and (fid % 2) != 0:
                    self._update_stats()
                    continue

                if is_xrgb8888:
                    raw_32 = np.frombuffer(fb_bytes, dtype=np.uint32).reshape((h, pitch // 4))[:, :w]
                    fb = (
                        (((raw_32 >> 19) & 0x1F) << 11)
                        | (((raw_32 >> 10) & 0x3F) << 5)
                        | ((raw_32 >> 3) & 0x1F)
                        ).astype(np.uint16)
                else:
                    fb = np.frombuffer(fb_bytes, dtype=np.uint16).reshape((h, pitch // 2))[:, :w]
                
                    

                 # Pick the newest reference frame (either client's ACK or our most recent keyframe)
                candidate_base = max(self.client_acked_frame, self._last_keyframe_id)
                base_fb = self.frame_history.get(candidate_base)

                stale_ack = (fid - self.client_acked_frame) > MAX_UNACKED_FRAMES
                cooldown_ok = (fid - self._last_keyframe_id) >= 30

                need_keyframe = (
                    base_fb is None
                    or base_fb.shape != fb.shape
                    or (fid % KEYFRAME_INTERVAL == 0)
                    or (stale_ack and cooldown_ok)
                )

                if need_keyframe:
                    msg_type = MSG_KEYFRAME
                    base_id = fid
                    best_dx = 0
                    raw_video = fb.tobytes()
                    self._last_keyframe_id = fid
                else:
                    msg_type = MSG_DELTA
                    base_id = candidate_base
                     # Fast 1D horizontal scroll search on middle scanline
                    mid = h // 2
                    best_dx = 0
                    initial_score = int(np.count_nonzero(fb[mid] != base_fb[mid]))
                    best_score = initial_score
                    if initial_score > (w // 4):
                        for cand_dx in (-8, -6, -4, -3, -2, -1, 1, 2, 3, 4, 6, 8):
                            if cand_dx > 0:
                                sc = int(np.count_nonzero(fb[mid, cand_dx:] != base_fb[mid, :-cand_dx]))
                            else:
                                sc = int(np.count_nonzero(fb[mid, :cand_dx] != base_fb[mid, -cand_dx:]))
                            if sc < best_score:
                                best_score = sc
                                best_dx = cand_dx
                        if best_score > (initial_score // 2):
                            best_dx = 0
                    # Vectorized XOR against the newest confirmed/keyframe reference
                    ref_fb = np.roll(base_fb, best_dx, axis=1) if best_dx != 0 else base_fb
                    delta = np.bitwise_xor(fb, ref_fb)
                    raw_video = delta.tobytes()


                # ADPCM is already 4:1 compressed (~367 B/frame at 22.05 kHz); send raw without LZ4 overhead
                raw_adpcm = bytes(self._pending_audio)
                self._pending_audio.clear()

                # Skip video payload completely (0 bytes) when zero pixels changed
                if msg_type == MSG_DELTA and not np.any(delta):
                    comp_video = b""
                else:
                    comp_video = compress_bytes(raw_video)

                header = struct.pack(
                    VIDEO_HEADER_FMT,
                    msg_type,
                    CODEC_ID,
                    fid,
                    base_id,
                    best_dx,
                    w,
                    h,
                    len(raw_adpcm),          # Compressed ADPCM audio byte length
                    len(comp_video),          # Compressed video byte length (0 if unchanged)
                    self.last_client_ts,
                )
                packet = header + raw_adpcm + comp_video

                # Store frame in sliding history window for future ACKed deltas
                self.frame_history[fid] = fb
                oldest_allowed = fid - HISTORY_BUFFER_SIZE
                if oldest_allowed in self.frame_history:
                    del self.frame_history[oldest_allowed]

                if len(packet) < 65000:
                    try:
                        sent = self.eos.send_frame_packet(self.client_addr, packet)
                        self._bytes_sent_window += sent
                        self.stats["last_pkt_bytes"] = sent
                    except OSError:
                        pass

                self._update_stats()
        finally:
            if self.client_addr:
                self.eos.send_control(self.client_addr, struct.pack("<B", MSG_BYE), reliable=True)
            self.eos.close()
            self.eos = None


    def _update_stats(self):
        now = time.monotonic()
        elapsed = now - self._last_stat_time
        if elapsed >= 1.0:
            self.stats["kbps_out"] = (self._bytes_sent_window * 8.0) / (elapsed * 1000.0)
            self._bytes_sent_window = 0
            self._last_stat_time = now
