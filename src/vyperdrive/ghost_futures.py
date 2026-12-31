# SPDX-License-Identifier: MIT
from __future__ import annotations
import multiprocessing as mp
from multiprocessing import shared_memory
import os, shutil, tempfile
from pathlib import Path
from typing import Optional
import cv2, numpy as np

from .core_loader import load_emulation_core
from .ghost import GhostTuneSettings, _buf_to_bgr, composite_ghost_frame

JUMP_MASK = (1 << 0) | (1 << 8)  # RetroPad B + A
RUN_MASK = (1 << 1)               # RetroPad Y
BTN_LEFT = 1 << 6
BTN_RIGHT = 1 << 7

BTN_Y = 1 << 1
BTN_B = 1 << 0
BTN_A = 1 << 8
BTN_DOWN = 1 << 5
BRANCHES = [
    ("dash_whip", 0),   # idx 0: Advance + Whip attack
    ("jump_now", 1),    # idx 1: Immediate Jump + Air Whip
    ("delay_jump", 2),  # idx 2: Run 6f then Jump
    ("evade", 3),       # idx 3: Step back / Crouch guard
]


def _apply_hide_bg(shadow) -> None:
    try:
        opts = getattr(shadow, "core_options", {})
        labels = getattr(shadow, "option_labels", {})
        choices_map = getattr(shadow, "option_choices", {})
        for k in list(opts.keys()):
            lbl = str(labels.get(k, k)).lower()
            combined = f"{k.lower()} {lbl}"
            if any(term in combined for term in ("hide bg", "hide_bg", "layer", "background", "bg_", "bg1", "bg2", "bg3", "bg4", "bga", "bgb", "win")) and "sprite" not in combined and "obj" not in combined:
                ch = [str(c) for c in choices_map.get(k, [])]
                is_negative = any(neg in combined for neg in ("hide", "disable", "skip", "off"))
                wanted = ("enabled", "true", "on", "yes", "1") if is_negative else ("disabled", "false", "off", "no", "0")
                match = next((c for c in ch if c.lower() in wanted), None)
                if match and opts.get(k) != match:
                    shadow.set_core_option(k, match)
    except Exception:
        pass


def _worker_main(idx: int, core_so: str, rom_path: str, core_opts: dict, state_shm_name: str, max_state: int, res_shm_name: str, buf_shm_name: str, max_buf: int, steps: int, go_evt, done_evt, stop_evt) -> None:
    tmp_dir = Path(tempfile.gettempdir()) / "vyperdrive_futures"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    w_so = tmp_dir / f"fut_{os.getpid()}_{idx}_{Path(core_so).name}"
    shutil.copyfile(core_so, w_so)
    saves = tmp_dir / f"saves_{idx}"
    saves.mkdir(parents=True, exist_ok=True)
    shadow = load_emulation_core(str(w_so), save_dir=saves)
    try:
        for k, v in (core_opts or {}).items():
            shadow.set_core_option(k, v)
        _apply_hide_bg(shadow)
        shadow.load_rom(Path(rom_path))
        _apply_hide_bg(shadow)

        state_shm = shared_memory.SharedMemory(name=state_shm_name)
        res_shm = shared_memory.SharedMemory(name=res_shm_name)
        buf_shm = shared_memory.SharedMemory(name=buf_shm_name)
        res_arr = np.ndarray((10,), dtype=np.int32, buffer=res_shm.buf)
        branch_id = BRANCHES[idx][1]

        while not stop_evt.is_set():
            if not go_evt.wait(timeout=0.05):
                continue
            go_evt.clear()
            sz = int.from_bytes(state_shm.buf[:4], "little")
            live_bits = int.from_bytes(state_shm.buf[4:8], "little")
            if sz <= 0 or sz > max_state or not shadow.deserialize_state(bytes(state_shm.buf[16 : 16 + sz])):
                res_arr[0] = 0
                done_evt.set()
                continue

            horizon = int.from_bytes(state_shm.buf[8:12], "little") or steps
            fwd_dir = BTN_LEFT if (live_bits & BTN_LEFT) else BTN_RIGHT
            back_dir = BTN_RIGHT if fwd_dir == BTN_LEFT else BTN_LEFT
            orig_vid = getattr(shadow, "_video_cb", None)
            nop_vid = getattr(shadow, "_nop_video_cb", None)
            if nop_vid is None and orig_vid is not None:
                import ctypes as _ct
                nop_vid = type(orig_vid)(lambda *a: None)
                shadow._nop_video_cb = nop_vid
            for s in range(horizon):
                cyc = s % 24
                if branch_id == 0:
                    atk = (BTN_Y | BTN_B) if cyc in (4, 5, 16, 17) else 0
                    bits = fwd_dir | atk
                elif branch_id == 1:
                    jmp = BTN_A if (1 <= cyc <= 14) else 0
                    atk = BTN_Y if cyc in (8, 9) else 0
                    bits = fwd_dir | jmp | atk
                elif branch_id == 2:
                    jmp = BTN_A if (10 <= cyc <= 22) else 0
                    atk = BTN_Y if cyc in (2, 3) else 0
                    bits = fwd_dir | jmp | atk
                else:
                    bits = (back_dir if cyc < 10 else fwd_dir) | (BTN_Y if cyc in (14, 15) else 0)
                for b in range(16):
                    shadow.set_button(0, b, bool((bits >> b) & 1))
                if nop_vid is not None and hasattr(shadow, "lib"):
                    shadow.lib.retro_set_video_refresh(nop_vid if s < horizon - 1 else orig_vid)
                shadow.step_frame()

            getattr(shadow, "audio_buffer", []).clear()

            fb = getattr(shadow, "frame_buffer", None)
            w, h = shadow.frame_width, shadow.frame_height
            if fb and len(fb) <= max_buf and w > 0 and h > 0:
                bgr = _buf_to_bgr(fb, w, h, shadow.frame_pitch, shadow.pixel_format)
                failed = False
                if bgr is not None:
                    hud_top = int(h * 0.12)
                    sub = bgr[hud_top:, :].astype(np.int16)
                    row_bg = np.median(sub, axis=1, keepdims=True).astype(np.int16)
                    g_diff = np.max(np.abs(sub - row_bg), axis=2)
                    mask = (g_diff > 6).astype(np.uint8) * 255
                    pts = cv2.findNonZero(mask)
                    if pts is None or len(pts) < 15:
                        failed = True
                    else:
                        coords = pts.reshape(-1, 2)
                        max_y = int(np.max(coords[:, 1])) + hud_top
                        failed = max_y >= (h - 4)

                buf_len = len(fb)
                buf_shm.buf[:buf_len] = fb
                res_arr[0] = 1          # valid
                res_arr[1] = 1 if failed else 0
                res_arr[2] = w
                res_arr[3] = h
                res_arr[4] = shadow.frame_pitch
                res_arr[5] = shadow.pixel_format
                res_arr[6] = buf_len
                dir_sign = -1 if (fwd_dir & BTN_LEFT) else 1
                scale = max(1.0, horizon / 18.0)
                dx_map = {0: int(dir_sign * 46), 1: int(dir_sign * 72), 2: int(dir_sign * 22), 3: int(-dir_sign * 28)}
                res_arr[7] = branch_id
                res_arr[8] = int(dx_map.get(branch_id, dir_sign * 32))
                res_arr[9] = 0
            else:
                res_arr[0] = 0

            done_evt.set()
    finally:
        try:
            shadow.close()
        except Exception:
            pass
        w_so.unlink(missing_ok=True)
        shutil.rmtree(saves, ignore_errors=True)


class GhostFuturesEngine:
    def __init__(self, max_state_bytes: int = 8388608, max_buf_bytes: int = 2097152, steps: int = 18) -> None:
        self.active = False
        self.max_state = max_state_bytes
        self.max_buf = max_buf_bytes
        self.steps = steps
        self.n = len(BRANCHES)
        self._state_shm: Optional[shared_memory.SharedMemory] = None
        self._res_shms: list[shared_memory.SharedMemory] = []
        self._res_arrays: list[np.ndarray] = []
        self._buf_shms: list[shared_memory.SharedMemory] = []
        self._go_evts: list = []
        self._done_evts: list = []
        self._stop_evt = None
        self._procs: list[mp.Process] = []
        self._in_flight = False
        self._frame_tick = 0
        self._cached_ghosts: list[dict] = []
        self._cached_overlay: Optional[tuple[int, int, np.ndarray, np.ndarray]] = None
        self._comp_buf: Optional[np.ndarray] = None

    def start(self, core_path: Path, rom_path: Path, core_options: Optional[dict] = None) -> None:
        self.stop()
        ctx = mp.get_context("spawn")
        self._state_shm = shared_memory.SharedMemory(create=True, size=16 + self.max_state)
        self._res_shms = [shared_memory.SharedMemory(create=True, size=40) for _ in range(self.n)]
        self._res_arrays = [np.ndarray((10,), dtype=np.int32, buffer=s.buf) for s in self._res_shms]
        self._buf_shms = [shared_memory.SharedMemory(create=True, size=self.max_buf) for _ in range(self.n)]
        self._go_evts = [ctx.Event() for _ in range(self.n)]
        self._done_evts = [ctx.Event() for _ in range(self.n)]
        self._stop_evt = ctx.Event()
        self._procs = [
            ctx.Process(
                target=_worker_main,
                daemon=True,
                args=(i, str(core_path), str(rom_path), dict(core_options or {}), self._state_shm.name, self.max_state, self._res_shms[i].name, self._buf_shms[i].name, self.max_buf, self.steps, self._go_evts[i], self._done_evts[i], self._stop_evt),
            )
            for i in range(self.n)
        ]
        for p in self._procs:
            p.start()
        self.active = True
        self._in_flight = False
        self._cached_ghosts = []
        print(f"[FUTURES] Started {self.n} shadow sprite ghost workers.")

    def stop(self) -> None:
        self.active = False
        if self._stop_evt is not None:
            self._stop_evt.set()
        for p in self._procs:
            p.join(timeout=0.3)
        self._procs.clear()
        if self._state_shm is not None:
            try:
                self._state_shm.close()
                self._state_shm.unlink()
            except Exception:
                pass
            self._state_shm = None
        for s in self._res_shms:
            try:
                s.close()
                s.unlink()
            except Exception:
                pass
        self._res_shms.clear()
        self._res_arrays.clear()
        for b in self._buf_shms:
            try:
                b.close()
                b.unlink()
            except Exception:
                pass
        self._buf_shms.clear()
        self._cached_ghosts.clear()

    def step(self, core, live_bits: int) -> None:
        if not self.active or self._state_shm is None:
            return
        if self._in_flight and all(e.is_set() for e in self._done_evts):
            for e in self._done_evts:
                e.clear()
            self._in_flight = False
            new_ghosts = []
            for i in range(self.n):
                arr = self._res_arrays[i]
                if int(arr[0]) == 1:
                    new_ghosts.append({
                        "failed": bool(arr[1]),
                        "width": int(arr[2]),
                        "height": int(arr[3]),
                        "pitch": int(arr[4]),
                        "pixel_format": int(arr[5]),
                        "buf": bytes(self._buf_shms[i].buf[: int(arr[6])]),
                        "branch_id": int(arr[7]),
                        "is_jump": bool(arr[7]),
                        "cam_dx": int(arr[8]),
                        "cam_dy": int(arr[9]),
                    })
            self._cached_ghosts = new_ghosts
            self._cached_overlay = None

        self._frame_tick += 1
        if not self._in_flight and (self._frame_tick % 5 == 0):
            roll_h = 20 + ((self._frame_tick // 4) % 12)
            raw = core.serialize_state(compress_level=0)
            if raw and len(raw) <= self.max_state:
                sz = len(raw)
                self._state_shm.buf[:4] = sz.to_bytes(4, "little")
                self._state_shm.buf[4:8] = int(live_bits).to_bytes(4, "little")
                self._state_shm.buf[8:12] = int(roll_h).to_bytes(4, "little")
                self._state_shm.buf[16 : 16 + sz] = raw
                for e in self._go_evts:
                    e.set()
                self._in_flight = True

    def composite_futures(self, live_buf: bytes, width: int, height: int, pitch: int, pixel_format: int, opacity: float = 0.65) -> bytes:
        if not self._cached_ghosts or not live_buf or width <= 0 or height <= 0:
            return live_buf
        is_32 = pixel_format == 1
        stride = pitch // (4 if is_32 else 2)
        if len(live_buf) < height * pitch:
            return live_buf
        if is_32:
            live_raw = np.frombuffer(live_buf, dtype=np.uint8).reshape((height, pitch))
            live_bgr = live_raw[:, : width * 4].reshape((height, width, 4))[:, :, :3]
        else:
            live_raw = np.frombuffer(live_buf, dtype=np.uint16).reshape((height, stride))
            l16 = live_raw[:, :width]
            live_bgr = np.empty((height, width, 3), dtype=np.uint8)
            if pixel_format == 0:
                live_bgr[:, :, 2] = ((l16 >> 10) & 0x1F) << 3
                live_bgr[:, :, 1] = ((l16 >> 5) & 0x1F) << 3
                live_bgr[:, :, 0] = (l16 & 0x1F) << 3
            else:
                live_bgr[:, :, 2] = ((l16 >> 11) & 0x1F) << 3
                live_bgr[:, :, 1] = ((l16 >> 5) & 0x3F) << 2
                live_bgr[:, :, 0] = (l16 & 0x1F) << 3

        eff_op = max(0.2, min(0.9, float(opacity)))
        inv = 1.0 - eff_op
        if self._cached_overlay is not None and self._cached_overlay[0] == width and self._cached_overlay[1] == height:
            ov_mask, ov_bgr = self._cached_overlay[2], self._cached_overlay[3]
            if not np.any(ov_mask):
                return live_buf
            out_bgr = live_bgr.astype(np.float32)
            out_bgr[ov_mask] = out_bgr[ov_mask] * inv + ov_bgr[ov_mask] * eff_op
            out_u8 = np.clip(out_bgr, 0, 255).astype(np.uint8)
            if is_32:
                if self._comp_buf is None or self._comp_buf.shape != (height, pitch):
                    self._comp_buf = np.empty((height, pitch), dtype=np.uint8)
                self._comp_buf[:] = live_raw
                self._comp_buf[:, : width * 4].reshape((height, width, 4))[:, :, :3] = out_u8
                return self._comp_buf.tobytes()
            if self._comp_buf is None or self._comp_buf.shape != (height, stride):
                self._comp_buf = np.empty((height, stride), dtype=np.uint16)
            self._comp_buf[:] = live_raw
            rc, gc, bc = out_u8[:, :, 2].astype(np.uint16), out_u8[:, :, 1].astype(np.uint16), out_u8[:, :, 0].astype(np.uint16)
            if pixel_format == 0:
                self._comp_buf[:, :width] = ((rc >> 3) << 10) | ((gc >> 3) << 5) | (bc >> 3)
            else:
                self._comp_buf[:, :width] = ((rc >> 3) << 11) | ((gc >> 2) << 5) | (bc >> 3)
            return self._comp_buf.tobytes()

        hud_top = int(height * 0.16)
        ov_mask_full = np.zeros((height, width), dtype=bool)
        ov_bgr_full = np.zeros((height, width, 3), dtype=np.float32)
        out_bgr = live_bgr.astype(np.float32)
        tints = [(1.35, 1.15, 0.35), (0.30, 0.30, 1.45), (0.25, 1.35, 1.45), (0.35, 1.45, 0.35)]
        drew = False

        for g in self._cached_ghosts:
            if g["width"] != width or g["height"] != height:
                continue
            gbgr = _buf_to_bgr(g["buf"], width, height, pitch, pixel_format)
            if gbgr is None:
                continue
            sub_g = gbgr[hud_top:, :].astype(np.int16)
            row_bg = np.median(sub_g[:, ::4, :], axis=1, keepdims=True).astype(np.int16)
            raw_sub = (np.max(np.abs(sub_g - row_bg), axis=2) > 8).astype(np.uint8) * 255
            raw_sub[:, :8] = 0
            raw_sub[:, -8:] = 0
            merged = cv2.dilate(raw_sub, np.ones((9, 9), np.uint8), iterations=1)
            num_l, labels, stats, _ = cv2.connectedComponentsWithStats(merged, connectivity=8)
            best_lbl, best_area = -1, 0
            for lbl in range(1, num_l):
                area = int(stats[lbl, cv2.CC_STAT_AREA])
                if 180 <= area <= 6500 and area > best_area:
                    best_lbl, best_area = lbl, area
            if best_lbl < 0:
                continue
            player_mask = (raw_sub > 0) & (labels == best_lbl)
            dx = int(g.get("cam_dx", 0))
            lx0, lx1 = max(0, dx), min(width, width + dx)
            gx0, gx1 = lx0 - dx, lx1 - dx
            if lx1 <= lx0:
                continue
            sm = player_mask[:, gx0:gx1]
            if not np.any(sm):
                continue
            drew = True
            tb, tg, tr = tints[int(g.get("branch_id", 0)) % 4]
            gs = sub_g[:, gx0:gx1].astype(np.float32)
            luma = 0.114 * gs[:, :, 0] + 0.587 * gs[:, :, 1] + 0.299 * gs[:, :, 2]
            hb = np.minimum(255.0, luma * tb + (40.0 if tb > 0.8 else 8.0))
            hg = np.minimum(255.0, luma * tg + (30.0 if tg > 0.8 else 8.0))
            hr = np.minimum(255.0, luma * tr + (40.0 if tr > 0.8 else 8.0))
            ov_mask_full[hud_top:, lx0:lx1] |= sm
            ov_sub = ov_bgr_full[hud_top:, lx0:lx1]
            ov_sub[:, :, 0][sm] = hb[sm]
            ov_sub[:, :, 1][sm] = hg[sm]
            ov_sub[:, :, 2][sm] = hr[sm]
            ls = out_bgr[hud_top:, lx0:lx1]
            ls[:, :, 0][sm] = ls[:, :, 0][sm] * inv + hb[sm] * eff_op
            ls[:, :, 1][sm] = ls[:, :, 1][sm] * inv + hg[sm] * eff_op
            ls[:, :, 2][sm] = ls[:, :, 2][sm] * inv + hr[sm] * eff_op

        self._cached_overlay = (width, height, ov_mask_full, ov_bgr_full)
        if not drew:
            return live_buf
        out_u8 = np.clip(out_bgr, 0, 255).astype(np.uint8)
        if is_32:
            if self._comp_buf is None or self._comp_buf.shape != (height, pitch):
                self._comp_buf = np.empty((height, pitch), dtype=np.uint8)
            self._comp_buf[:] = live_raw
            self._comp_buf[:, : width * 4].reshape((height, width, 4))[:, :, :3] = out_u8
            return self._comp_buf.tobytes()
        if self._comp_buf is None or self._comp_buf.shape != (height, stride):
            self._comp_buf = np.empty((height, stride), dtype=np.uint16)
        self._comp_buf[:] = live_raw
        rc, gc, bc = out_u8[:, :, 2].astype(np.uint16), out_u8[:, :, 1].astype(np.uint16), out_u8[:, :, 0].astype(np.uint16)
        if pixel_format == 0:
            self._comp_buf[:, :width] = ((rc >> 3) << 10) | ((gc >> 3) << 5) | (bc >> 3)
        else:
            self._comp_buf[:, :width] = ((rc >> 3) << 11) | ((gc >> 2) << 5) | (bc >> 3)
        return self._comp_buf.tobytes()
