# SPDX-License-Identifier: MIT

import io, struct, time, zlib
from pathlib import Path

MAGIC = b"VXOR2\x00\x00\x00"
REC_KEYFRAME = 1
REC_DELTA = 2

def _apply_inputs(core, p1_bits: int, p2_bits: int) -> None:
    for btn in range(16):
        core.set_button(0, btn, pressed=bool(p1_bits & (1 << btn)))
        core.set_button(1, btn, pressed=bool(p2_bits & (1 << btn)))

class VxorReplaySession:
    def __init__(self, keyframe_interval: int = 120):
        self.keyframe_interval = max(1, int(keyframe_interval))
        self.frames = []  # dicts: idx, kind, state, p1, p2, dlen
        self.recording = False
        self.scrubbing = False
        self.playing_live = False
        self.just_took_over = False
        self.tas_rerecord = False
        self.rerecord_count = 0
        self._resume_state: bytes | None = None
        self.cursor = 0
        self.total_bytes = 0
        self.delta_bytes = 0
        self.delta_count = 0
        self.keyframe_count = 0
        self.status_msg = "Idle"

    def clear(self):
        self.frames.clear()
        self.playing_live = False
        self._resume_state = None
        self.cursor = 0
        self.total_bytes = self.delta_bytes = self.delta_count = self.keyframe_count = self.rerecord_count = 0

    def start_recording(self):
        self.clear()
        self.scrubbing = False
        self.recording = True
        self.status_msg = "Recording .vxor..."

    def save_resume_point(self, core) -> None:
        if core is None or not getattr(core, "game_loaded", False) or self._resume_state is not None:
            return
        try:
            self._resume_state = core.serialize_state(compress_level=0)
        except Exception as exc:
            self.status_msg = f"Resume snapshot skipped: {exc}"

    def stop_recording(self, core=None):
        self.recording = False
        self.cursor = max(0, len(self.frames) - 1)
        self.status_msg = f"Recorded {len(self.frames)} frames"

    def resume_live_gameplay(self, core) -> bool:
        if core is None or not getattr(core, "game_loaded", False) or not self._resume_state:
            return False
        try:
            ok = core.deserialize_state(self._resume_state)
        except Exception as exc:
            self.status_msg = f"Resume failed: {exc}"
            return False
        if hasattr(core, "audio_buffer") and core.audio_buffer:
            core.audio_buffer.clear()
        self._resume_state = None
        self.scrubbing = False
        self.playing_live = False
        self.recording = False
        self.status_msg = "Returned to paused live gameplay"
        return bool(ok)

    def capture_frame(self, core, p1_bits: int = 0, p2_bits: int = 0) -> None:
        if not self.recording or core is None or not getattr(core, "game_loaded", False):
            return
        idx = len(self.frames)
        is_kf = (idx % self.keyframe_interval == 0)
        if is_kf:
            try:
                state_blob = core.serialize_state(compress_level=0)
            except Exception as exc:
                self.recording = False
                self.status_msg = f"Recording stopped (serialize error: {exc})"
                return
            if not state_blob:
                self.recording = False
                self.status_msg = "Recording stopped (core returned empty savestate)"
                return
            self.frames.append({"idx": idx, "kind": REC_KEYFRAME, "state": state_blob, "p1": p1_bits, "p2": p2_bits, "dlen": 4})
            self.keyframe_count += 1
            self.total_bytes += len(state_blob) + 12
        else:
            self.frames.append({"idx": idx, "kind": REC_DELTA, "state": None, "p1": p1_bits, "p2": p2_bits, "dlen": 4})
            self.delta_bytes += 4
            self.delta_count += 1
            self.total_bytes += 8
        self.cursor = idx

    def _restore_to_frame(self, core, target_idx: int) -> int:
        if core is None or not getattr(core, "game_loaded", False) or not self.frames:
            return 0
        target = max(0, min(int(target_idx), len(self.frames) - 1))
        kf_idx = target
        while kf_idx > 0 and self.frames[kf_idx]["kind"] != REC_KEYFRAME:
            kf_idx -= 1
        kf = self.frames[kf_idx]
        if kf["state"]:
            core.deserialize_state(kf["state"])
        for i in range(kf_idx + 1, target + 1):
            f = self.frames[i]
            _apply_inputs(core, f["p1"], f["p2"])
            core.step_frame()
        if hasattr(core, "audio_buffer") and core.audio_buffer:
            core.audio_buffer.clear()
        self.cursor = target
        return kf_idx

    def seek_preview(self, core, target_idx: int) -> None:
        if not self.frames:
            return
        self.save_resume_point(core)
        self.recording = False
        self.playing_live = False
        self.scrubbing = True
        kf_idx = self._restore_to_frame(core, target_idx)
        self.status_msg = f"Scrubbed to frame {self.cursor + 1}/{len(self.frames)} (KF #{kf_idx + 1})"

    def start_playback(self, core) -> bool:
        if not self.frames:
            return False
        self.save_resume_point(core)
        if self.cursor >= len(self.frames) - 1:
            self.cursor = 0
        self.recording = False
        self.scrubbing = False
        self.playing_live = True
        self._restore_to_frame(core, self.cursor)
        self.status_msg = f"Playing .vxor ({self.cursor + 1}/{len(self.frames)})"
        return True

    def step_playback(self, core) -> None:
        if not (self.playing_live and not self.scrubbing and not self.recording and self.frames):
            return
        if self.cursor < len(self.frames) - 1:
            self.cursor += 1
            f = self.frames[self.cursor]
            if f["kind"] == REC_KEYFRAME and f["state"]:
                core.deserialize_state(f["state"])
            else:
                _apply_inputs(core, f["p1"], f["p2"])
                core.step_frame()
            self.status_msg = f"Playing .vxor ({self.cursor + 1}/{len(self.frames)})"
        else:
            self.playing_live = False
            self.scrubbing = True
            self.status_msg = f"Finished playback ({len(self.frames)} frames)"

    def _recalc_stats(self) -> None:
        self.total_bytes = 0
        self.delta_bytes = 0
        self.delta_count = 0
        self.keyframe_count = 0
        for f in self.frames:
            if f["kind"] == REC_KEYFRAME:
                st_len = len(f["state"]) if f["state"] else 0
                self.keyframe_count += 1
                self.total_bytes += st_len + 12
            else:
                self.delta_bytes += 4
                self.delta_count += 1
                self.total_bytes += 8

    def take_over_live(self, core) -> bool:
        if not self.frames:
            return False
        kf_idx = self._restore_to_frame(core, self.cursor)
        self._resume_state = None
        self.scrubbing = False
        self.playing_live = False
        self.just_took_over = True
        if self.tas_rerecord:
            del self.frames[self.cursor + 1 :]
            self._recalc_stats()
            self.rerecord_count += 1
            self.recording = True
            self.status_msg = f"TAS re-recording #{self.rerecord_count} from frame {self.cursor + 1} (KF #{kf_idx + 1})"
        else:
            self.recording = False
            self.status_msg = f"Took over live at frame {self.cursor + 1} (KF #{kf_idx + 1})"
        return True

    def pause_at_current(self) -> None:
        if self.frames:
            self.playing_live = False
            self.scrubbing = True
            self.status_msg = f"Paused at frame {self.cursor + 1}/{len(self.frames)}"

    def tick_live(self) -> None:
        pass

    def save_file(self, path_str: str) -> str:
        p = Path(path_str).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        buf = io.BytesIO()
        buf.write(MAGIC)
        buf.write(struct.pack("<III", self.keyframe_interval, len(self.frames), self.rerecord_count))
        for f in self.frames:
            st = f["state"] or b""
            buf.write(struct.pack("<BHHII", f["kind"], f["p1"] & 0xFFFF, f["p2"] & 0xFFFF, len(st), 0))
            if st:
                buf.write(st)
        p.write_bytes(buf.getvalue())
        self.status_msg = f"Saved {len(self.frames)} frames ({p.stat().st_size / 1024:.1f} KB)"
        return self.status_msg

    def load_file(self, path_str: str) -> str:
        p = Path(path_str).expanduser()
        raw = p.read_bytes()
        if len(raw) < 20 or raw[:8] != MAGIC:
            raise ValueError("Invalid .vxor header (re-record with updated format)")
        kf_int, count, rr_cnt = struct.unpack("<III", raw[8:20])
        self.clear()
        self.keyframe_interval = kf_int
        self.rerecord_count = rr_cnt
        off = 20
        for idx in range(count):
            kind, p1, p2, st_len, _ = struct.unpack("<BHHII", raw[off : off + 13])
            off += 13
            st = raw[off : off + st_len] if st_len else None
            off += st_len
            self.frames.append({"idx": idx, "kind": kind, "state": st, "p1": p1, "p2": p2, "dlen": 4})
            if kind == REC_KEYFRAME:
                self.keyframe_count += 1
                self.total_bytes += st_len + 12
            else:
                self.delta_bytes += 4
                self.delta_count += 1
                self.total_bytes += 8
        self.cursor = 0
        self.scrubbing = bool(self.frames)
        self.status_msg = f"Loaded {len(self.frames)} frames from {p.name}"
        return self.status_msg
