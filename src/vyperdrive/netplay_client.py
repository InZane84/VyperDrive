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


import socket
import struct
import time
import zlib
import numpy as np
import sdl2

try:
    import lz4.frame
    HAS_LZ4 = True
except ImportError:
    HAS_LZ4 = False

from .adpcm import decode_stereo_adpcm
from .eos_transport import EOSTransport


# Packet Types (must match netplay_host.py)
MSG_HELLO     = 0x00
MSG_WELCOME   = 0x01
MSG_KEYFRAME  = 0x02
MSG_DELTA     = 0x03
MSG_INPUT_ACK = 0x04
MSG_BYE       = 0x05

CODEC_LZ4  = 1
CODEC_ZLIB = 2

VIDEO_HEADER_FMT = "<BBIIbHHHII"
VIDEO_HEADER_SIZE = struct.calcsize(VIDEO_HEADER_FMT)

INPUT_PACKET_FMT = "<BHII"
HISTORY_BUFFER_SIZE = 64
HELLO_RETRY_SEC = 0.5
HOST_TIMEOUT_SEC = 5.0


def decompress_video(codec: int, data: bytes) -> bytes:
    if codec == CODEC_LZ4:
        if not HAS_LZ4:
            raise RuntimeError("Host is using LZ4, install 'lz4' package on client.")
        return lz4.frame.decompress(data)
    elif codec == CODEC_ZLIB:
        return zlib.decompress(data)
    raise ValueError(f"Unknown codec ID: {codec}")


class AudioJitterBuffer:
    """
    Smooths UDP audio delivery into SDL_QueueAudio without letting latency drift upward.
    Target cushion: ~2.5 frames (~42ms at 60Hz).
    """
    def __init__(self, sample_rate: int = 44100, channels: int = 2):
        self.sample_rate = sample_rate
        self.channels = channels
        self.bytes_per_sample = 2 * channels  # 16-bit stereo = 4 bytes/sample
        self.bytes_per_sec = sample_rate * self.bytes_per_sample

        # Target ~45ms cushion; flush excess if network spike pushes queue past ~110ms
        self.target_bytes = int(self.bytes_per_sec * 0.045)
        self.max_bytes = int(self.bytes_per_sec * 0.110)
        self.min_bytes = int(self.bytes_per_sec * 0.015)

        self.device_id = 0
        self._open_device(sample_rate)

    def _open_device(self, sample_rate: int):
        if self.device_id:
            sdl2.SDL_CloseAudioDevice(self.device_id)

        self.sample_rate = sample_rate
        self.bytes_per_sec = sample_rate * self.bytes_per_sample
        self.target_bytes = int(self.bytes_per_sec * 0.045)
        self.max_bytes = int(self.bytes_per_sec * 0.110)
        self.min_bytes = int(self.bytes_per_sec * 0.015)

        want = sdl2.SDL_AudioSpec(
            freq=sample_rate,
            aformat=sdl2.AUDIO_S16LSB,
            channels=self.channels,
            samples=512,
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

        # If a burst of delayed packets backed up audio >110ms, trim down to target cushion
        if queued > self.max_bytes:
            sdl2.SDL_ClearQueuedAudio(self.device_id)
            queued = 0

        # If buffer ran completely dry (underrun), pre-pad silence up to target cushion
        if queued < self.min_bytes:
            pad_len = max(0, self.target_bytes - queued)
            # Align to 4-byte stereo sample boundary
            pad_len -= pad_len % self.bytes_per_sample
            if pad_len > 0:
                sdl2.SDL_QueueAudio(self.device_id, b"\x00" * pad_len, pad_len)

        sdl2.SDL_QueueAudio(self.device_id, pcm_bytes, len(pcm_bytes))

    def close(self):
        if self.device_id:
            sdl2.SDL_CloseAudioDevice(self.device_id)
            self.device_id = 0


class NetplayClient:
    def __init__(self, host_puid: str = "", port: int = 27015, player_name: str = "Player 2"):
        self.host_puid = host_puid.strip()
        self.player_name = player_name[:32]

        self.eos = EOSTransport()
        self.local_puid = self.eos.wait_until_ready()
        self.connected = False
        self.last_hello_time = 0.0
        self.last_host_seen = 0.0

        # Frame reconstruction ring buffer: {frame_id: np.ndarray(uint16)}
        self.frame_history = {}
        self.latest_frame_id = -1
        self.latest_fb = None

        self.audio = AudioJitterBuffer(sample_rate=44100)

        # Telemetry for ImGui overlay
        self.stats = {
            "connected": False,
            "local_puid": self.local_puid,
            "host_puid": self.host_puid,
            "host_addr": self.host_puid,  # Kept for backwards-compatible overlay labels
            "kbps_in": 0.0,
            "frame_id": -1,
            "dropped_deltas": 0,
            "codec": "N/A",
            "rtt_ms": 0.0,
            "jitter_ms": 0.0,
        }
        self._bytes_recv_window = 0
        self._last_stat_time = time.monotonic()

    def connect(self):
        """Initiate or retry handshake with host over EOS P2P."""
        if not self.host_puid:
            return
        now = time.monotonic()
        if (now - self.last_hello_time) >= HELLO_RETRY_SEC:
            name_bytes = self.player_name.encode("utf-8")
            pkt = struct.pack("<BB", MSG_HELLO, 1) + name_bytes
            self.eos.send_control(self.host_puid, pkt, reliable=False)
            self.last_hello_time = now

    def send_input(self, joypad_mask: int):
        """Send Player 2 16-bit button mask + latest acknowledged frame_id."""
        if not self.connected:
            self.connect()
            return

        ack_id = max(0, self.latest_frame_id)
        now_ms = int(time.monotonic() * 1000) & 0xFFFFFFFF
        pkt = struct.pack(INPUT_PACKET_FMT, MSG_INPUT_ACK, joypad_mask & 0xFFFF, ack_id, now_ms)
        self.eos.send_control(self.host_puid, pkt, reliable=False)

    def _handle_frame_packet(self, data: bytes, now: float) -> bool:
        if len(data) < VIDEO_HEADER_SIZE:
            return False

        msg_type = data[0]
        if msg_type not in (MSG_KEYFRAME, MSG_DELTA):
            return False

        self.connected = True
        self.last_host_seen = now

        (
            _,
            codec_id,
            fid,
            base_id,
            dx,
            w,
            h,
            raw_audio_len,
            comp_payload_len,
            echoed_ts,
        ) = struct.unpack(VIDEO_HEADER_FMT, data[:VIDEO_HEADER_SIZE])

        if echoed_ts > 0:
            rtt = float(((int(now * 1000) & 0xFFFFFFFF) - echoed_ts) & 0xFFFFFFFF)
            if 0.0 <= rtt < 5000.0:
                prev_rtt = self.stats["rtt_ms"] or rtt
                self.stats["rtt_ms"] = 0.85 * prev_rtt + 0.15 * rtt
                self.stats["jitter_ms"] = 0.85 * self.stats["jitter_ms"] + 0.15 * abs(rtt - prev_rtt)

        expected_len = VIDEO_HEADER_SIZE + raw_audio_len + comp_payload_len
        if len(data) < expected_len:
            return False

        # Ignore stale out-of-order frames older than what we already displayed
        if fid <= self.latest_frame_id:
            return False

        comp_audio = data[VIDEO_HEADER_SIZE : VIDEO_HEADER_SIZE + raw_audio_len]
        comp_video = data[
            VIDEO_HEADER_SIZE + raw_audio_len : VIDEO_HEADER_SIZE + raw_audio_len + comp_payload_len
        ]

        # Decompress & queue audio immediately so audio stays continuous even on static video frames
        if comp_audio:
            adpcm_bytes = decompress_video(codec_id, comp_audio)
            self.audio.push_pcm(decode_stereo_adpcm(adpcm_bytes))

        if msg_type == MSG_KEYFRAME:
            raw_video = decompress_video(codec_id, comp_video)
            reconstructed = np.frombuffer(raw_video, dtype=np.uint16).reshape((h, w)).copy()
        else:
            base_fb = self.frame_history.get(base_id)
            if base_fb is None or base_fb.shape != (h, w):
                # Missing reference frame due to packet loss; wait for host's auto-keyframe
                self.stats["dropped_deltas"] += 1
                return False

            if not comp_video:
                # 0-byte video delta: screen is pixel-identical to base_fb
                reconstructed = base_fb
            else:
                raw_video = decompress_video(codec_id, comp_video)
                incoming_arr = np.frombuffer(raw_video, dtype=np.uint16).reshape((h, w))
                ref_fb = np.roll(base_fb, dx, axis=1) if dx != 0 else base_fb
                reconstructed = np.bitwise_xor(ref_fb, incoming_arr)

        # Store in sliding history ring buffer
        self.frame_history[fid] = reconstructed
        cutoff = fid - HISTORY_BUFFER_SIZE
        for old_id in [k for k in self.frame_history.keys() if k < cutoff]:
            del self.frame_history[old_id]

        self.latest_frame_id = fid
        self.latest_fb = reconstructed
        self.stats["frame_id"] = fid
        return True

    def poll(self):
        """
        Tick EOS P2P and drain all incoming control + reassembled frame packets from host.
        Returns the newest reconstructed (height, width) uint16 RGB565 frame, or None if no new frame arrived.
        """
        self.eos.tick()
        now = time.monotonic()
        if not self.connected:
            self.connect()

        new_frame_ready = False

        # 1. Drain Channel 0 control packets (MSG_WELCOME, MSG_BYE)
        for data, sender_puid in self.eos.recv_control():
            if not data or sender_puid != self.host_puid:
                continue

            self._bytes_recv_window += len(data)
            msg_type = data[0]

            if msg_type == MSG_WELCOME and len(data) >= 6:
                _, codec_id, sample_rate = struct.unpack("<BBI", data[:6])
                self.connected = True
                self.last_host_seen = now
                self.frame_history.clear()
                self.latest_frame_id = -1
                self.audio.set_sample_rate(sample_rate)

                self.stats["connected"] = True
                self.stats["codec"] = "LZ4" if codec_id == CODEC_LZ4 else "ZLIB"

            elif msg_type == MSG_BYE:
                self._disconnect()
                break

        # 2. Drain Channel 1 reassembled video/audio frames (MSG_KEYFRAME, MSG_DELTA)
        for frame_pkt in self.eos.recv_reassembled_frames():
            self._bytes_recv_window += len(frame_pkt)
            if self._handle_frame_packet(frame_pkt, now):
                new_frame_ready = True

        if self.connected and (now - self.last_host_seen) > HOST_TIMEOUT_SEC:
            self._disconnect()

        self._update_stats(now)
        return self.latest_fb if new_frame_ready else None

    def _disconnect(self):
        self.connected = False
        self.frame_history.clear()
        self.latest_frame_id = -1
        self.stats["connected"] = False
        self.stats["kbps_in"] = 0.0

    def _update_stats(self, now: float):
        elapsed = now - self._last_stat_time
        if elapsed >= 1.0:
            self.stats["kbps_in"] = (self._bytes_recv_window * 8.0) / (elapsed * 1000.0)
            self._bytes_recv_window = 0
            self._last_stat_time = now

    def close(self):
        if self.connected and self.host_puid:
            self.eos.send_control(self.host_puid, struct.pack("<B", MSG_BYE), reliable=True)
            self.eos.tick()
        self.audio.close()
        self.eos.close()
