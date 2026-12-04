# SPDX-FileCopyrightText: 2026 <InZane>
# SPDX-License-Identifier: GPL-2.0-only

import ctypes
import os
import struct
import time

FRAG_MAGIC = 0xFE
FRAG_HEADER_FMT = "<BIBB"  # magic(1), msg_seq(4), chunk_idx(1), total_chunks(1)
FRAG_HEADER_SIZE = struct.calcsize(FRAG_HEADER_FMT)


class EOSTransport:
    def __init__(self,
                 product_id: str | None = None,
                 sandbox_id: str | None = None,
                 deployment_id: str | None = None,
                 client_id: str | None = None,
                 client_secret: str | None = None,
                 force_relays: bool = False,
                 ):

        if not os.getenv("EOS_PRODUCT_ID"):
            env_path = os.path.abspath(
                os.path.join(os.path.dirname(__file__), "..", "..", ".env")
            )
            if os.path.exists(env_path):
                with open(env_path, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line and not line.startswith("#") and "=" in line:
                            k, v = line.split("=", 1)
                            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        
        product_id = product_id or os.getenv("EOS_PRODUCT_ID", "")
        sandbox_id = sandbox_id or os.getenv("EOS_SANDBOX_ID", "")
        deployment_id = deployment_id or os.getenv("EOS_DEPLOYMENT_ID", "")
        client_id = client_id or os.getenv("EOS_CLIENT_ID", "")
        client_secret = client_secret or os.getenv("EOS_CLIENT_SECRET", "")

        if not all([product_id, sandbox_id, deployment_id, client_id, client_secret]):
            raise ValueError("Missing EOS credentials! Set EOS_* environment variables.")
	    
        lib_dir = os.path.dirname(os.path.abspath(__file__))
        lib_path = os.path.join(lib_dir, "eos_shim.dll" if os.name == "nt" else "libeos_shim.so")
        self.lib = ctypes.CDLL(lib_path)

        self.lib.eos_init.argtypes = [ctypes.c_char_p] * 5
        self.lib.eos_init.restype = ctypes.c_int
        self.lib.eos_get_local_puid.restype = ctypes.c_char_p
        self.lib.eos_send_raw.argtypes = [
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_int,
        ]
        self.lib.eos_send_fragmented.argtypes = [
            ctypes.c_char_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
        ]
        self.lib.eos_recv_packet.argtypes = [
            ctypes.c_uint8,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.c_char_p,
        ]
        self.lib.eos_recv_packet.restype = ctypes.c_int

        self.lib.eos_set_force_relays.argtypes = [ctypes.c_int]
        self.lib.eos_set_force_relays.restype = None

        self.lib.eos_get_outgoing_queue_bytes.argtypes = []
        self.lib.eos_get_outgoing_queue_bytes.restype = ctypes.c_uint64

        self.force_relays = False
        if self.force_relays or os.getenv("EOS_FORCE_RELAYS", "0") == "1":
            self.set_force_relays(True)

        res = self.lib.eos_init(
            product_id.encode("ascii"),
            sandbox_id.encode("ascii"),
            deployment_id.encode("ascii"),
            client_id.encode("ascii"),
            client_secret.encode("ascii"),
        )
        if res != 0:
            raise RuntimeError(f"EOS init failed with code {res}")

        self._recv_buf = ctypes.create_string_buffer(1200)
        self._sender_buf = ctypes.create_string_buffer(64)
        self._bytes_read = ctypes.c_uint32(0)
        self._msg_seq = 0
        self._reassembly = {}

    def wait_until_ready(self, timeout: float = 30.0) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.lib.eos_tick()
            puid = self.lib.eos_get_local_puid()
            if puid:
                return puid.decode("ascii")
            time.sleep(0.01)
        raise TimeoutError("Timed out waiting for EOS Device ID login")

    def tick(self):
        self.lib.eos_tick()

    def outgoing_queue_bytes(self) -> int:
        return int(self.lib.eos_get_outgoing_queue_bytes())


    def set_force_relays(self, force: bool):
        self.force_relays = bool(force)
        self.lib.eos_set_force_relays(1 if self.force_relays else 0)


    def send_control(self, remote_puid: str, data: bytes, reliable: bool = False):
        self.lib.eos_send_raw(
            remote_puid.encode("ascii"), data, len(data), 1 if reliable else 0
        )

    def send_frame_packet(self, remote_puid: str, packet_bytes: bytes) -> int:
        self._msg_seq = (self._msg_seq + 1) & 0xFFFFFFFF
        return self.lib.eos_send_fragmented(
            remote_puid.encode("ascii"), self._msg_seq, packet_bytes, len(packet_bytes)
        )

    def recv_control(self):
        while (
            self.lib.eos_recv_packet(
                0,
                self._recv_buf,
                1200,
                ctypes.byref(self._bytes_read),
                self._sender_buf,
            )
            == 0
        ):
            yield (
                self._recv_buf.raw[: self._bytes_read.value],
                self._sender_buf.value.decode("ascii"),
            )

    def recv_reassembled_frames(self):
        now = time.monotonic()
        while (
            self.lib.eos_recv_packet(
                1,
                self._recv_buf,
                1200,
                ctypes.byref(self._bytes_read),
                self._sender_buf,
            )
            == 0
        ):
            raw = self._recv_buf.raw[: self._bytes_read.value]
            if len(raw) < FRAG_HEADER_SIZE or raw[0] != FRAG_MAGIC:
                continue

            _, seq, idx, total = struct.unpack(FRAG_HEADER_FMT, raw[:FRAG_HEADER_SIZE])
            payload = raw[FRAG_HEADER_SIZE:]

            if total == 1:
                yield payload
                continue

            entry = self._reassembly.get(seq)
            if entry is None:
                entry = {"total": total, "chunks": {}, "ts": now}
                self._reassembly[seq] = entry

            entry["chunks"][idx] = payload
            if len(entry["chunks"]) == total:
                full_pkt = b"".join(entry["chunks"][i] for i in range(total))
                del self._reassembly[seq]
                yield full_pkt

        stale = [k for k, v in self._reassembly.items() if (now - v["ts"]) > 0.15]
        for k in stale:
            del self._reassembly[k]

    def close(self):
        self.lib.eos_shutdown()
