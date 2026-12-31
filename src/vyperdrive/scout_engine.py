# SPDX-License-Identifier: MIT
from __future__ import annotations
import json, multiprocessing as mp, os, random, shutil, tempfile
from multiprocessing import shared_memory
from pathlib import Path
from typing import Optional
import cv2, numpy as np
from .core_loader import load_emulation_core
from .ghost import _buf_to_bgr

BTN_Y, BTN_B = (1 << 1), (1 << 0)
BTN_UP, BTN_DOWN, BTN_LEFT, BTN_RIGHT = (1 << 4), (1 << 5), (1 << 6), (1 << 7)

MACRO_ACTIONS = [
    ("right", BTN_RIGHT, 0),
    ("right_fast", BTN_RIGHT, 0),
    ("jump_right", BTN_RIGHT, BTN_B),
    ("jump_right2", BTN_RIGHT, BTN_B),
    ("stairs_up", BTN_UP | BTN_RIGHT, 0),
    ("stairs_down", BTN_DOWN | BTN_RIGHT, 0),
    ("left", BTN_LEFT, 0),
    ("whip_right", BTN_RIGHT, BTN_Y),
]

TILE_W, TILE_H = 64, 44
TILE_BYTES = TILE_W * TILE_H * 3

def _grab_playfield_bgr(core) -> Optional[np.ndarray]:
    buf = getattr(core, "frame_buffer", None)
    w = int(getattr(core, "frame_width", 0) or 0)
    h = int(getattr(core, "frame_height", 0) or 0)
    pitch = int(getattr(core, "frame_pitch", 0) or 0)
    fmt = int(getattr(core, "pixel_format", 0) or 0)
    if not buf or w <= 32 or h <= 48:
        return None
    bgr = _buf_to_bgr(buf, w, h, pitch, fmt)
    if bgr is None:
        return None
    top = int(h * 0.22)
    return bgr[top:, :]

def _measure_scroll(b0: Optional[np.ndarray], b1: Optional[np.ndarray]) -> tuple[int, int, float]:
    if b0 is None or b1 is None or b0.shape != b1.shape:
        return (0, 0, 0.0)
    try:
        g0 = cv2.cvtColor(b0, cv2.COLOR_BGR2GRAY).astype(np.float32)
        g1 = cv2.cvtColor(b1, cv2.COLOR_BGR2GRAY).astype(np.float32)
        (sx, sy), resp = cv2.phaseCorrelate(g0, g1)
        dx, dy = int(round(-sx)), int(round(-sy))
        if abs(dx) > 220 or abs(dy) > 180 or resp < 0.06:
            return (0, 0, float(resp))
        return (dx, dy, float(resp))
    except Exception:
        return (0, 0, 0.0)

def _scout_worker(idx: int, core_so: str, rom_path: str, core_opts: dict, state_shm_name: str, max_state: int, res_shm_name: str, tile_shm_name: str, go_evt, done_evt, stop_evt) -> None:
    tmp_dir = Path(tempfile.gettempdir()) / "vyperdrive_scout"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    w_so = tmp_dir / f"scout_{os.getpid()}_{idx}_{Path(core_so).name}"
    shutil.copyfile(core_so, w_so)
    saves = tmp_dir / f"saves_{idx}"
    saves.mkdir(parents=True, exist_ok=True)
    shadow = load_emulation_core(str(w_so), save_dir=saves)
    rng = random.Random(os.getpid() + idx * 1337)
    try:
        for k, v in (core_opts or {}).items():
            shadow.set_core_option(k, v)
        shadow.load_rom(Path(rom_path))
        state_shm = shared_memory.SharedMemory(name=state_shm_name)
        res_shm = shared_memory.SharedMemory(name=res_shm_name)
        tile_shm = shared_memory.SharedMemory(name=tile_shm_name)
        res_arr = np.ndarray((12,), dtype=np.int32, buffer=res_shm.buf)
        while not stop_evt.is_set():
            if not go_evt.wait(timeout=0.05):
                continue
            go_evt.clear()
            sz = int.from_bytes(state_shm.buf[:4], "little")
            burst_frames = int.from_bytes(state_shm.buf[4:8], "little") or 60
            x0 = int.from_bytes(state_shm.buf[8:12], "little", signed=True)
            y0 = int.from_bytes(state_shm.buf[12:16], "little", signed=True)
            if sz <= 0 or sz > max_state or not shadow.deserialize_state(bytes(state_shm.buf[16 : 16 + sz])):
                res_arr[0] = 0
                done_evt.set()
                continue
            shadow.step_frame()
            b0 = _grab_playfield_bgr(shadow)
            act_idx = (idx + rng.randrange(len(MACRO_ACTIONS))) % len(MACRO_ACTIONS)
            _, hold_bits, tap_bits = MACRO_ACTIONS[act_idx]
            dx_acc, dy_acc = 0, 0
            prev_b = b0
            for f in range(burst_frames):
                bits = hold_bits | (tap_bits if (f % 18) in (2, 3, 4) else 0)
                for b in range(16):
                    shadow.set_button(0, b, bool((bits >> b) & 1))
                shadow.step_frame()
                if (f % 15) == 14:
                    cur_b = _grab_playfield_bgr(shadow)
                    ddx, ddy, _ = _measure_scroll(prev_b, cur_b)
                    dx_acc += ddx
                    dy_acc += ddy
                    prev_b = cur_b
            getattr(shadow, "audio_buffer", []).clear()
            b1 = _grab_playfield_bgr(shadow)
            is_cut = False
            if b1 is not None and float(np.mean(b1)) < 10.0:
                is_cut = True
            x1, y1 = x0 + dx_acc, y0 + dy_acc
            if b1 is not None:
                thumb = cv2.resize(b1, (TILE_W, TILE_H), interpolation=cv2.INTER_AREA)
                t_off = idx * TILE_BYTES
                tile_shm.buf[t_off : t_off + TILE_BYTES] = thumb.tobytes()
            out_raw = shadow.serialize_state(compress_level=0)
            out_sz = len(out_raw) if out_raw else 0
            slot_off = 16 + (idx + 1) * max_state
            if 0 < out_sz <= max_state and (slot_off + out_sz) <= len(state_shm.buf):
                state_shm.buf[slot_off : slot_off + out_sz] = out_raw
            else:
                out_sz = 0
            res_arr[0] = 1
            res_arr[1], res_arr[2], res_arr[3], res_arr[4] = 1, x0, y0, 1 if is_cut else 0
            res_arr[5], res_arr[6], res_arr[7], res_arr[8] = 1, x1, y1, 1 if b1 is not None else 0
            res_arr[9], res_arr[10] = act_idx, out_sz
            done_evt.set()
    finally:
        try:
            shadow.close()
        except Exception:
            pass
        w_so.unlink(missing_ok=True)
        shutil.rmtree(saves, ignore_errors=True)

def _pano_subprocess_worker(core_so: str, rom_path: str, core_opts: dict, in_q, out_q, stop_evt) -> None:
    from .maps.snes.cv4.stage_1 import STAGE_1_HEIGHT, STAGE_1_WIDTH, get_stage_1_rgba

    tmp_dir = Path(tempfile.gettempdir()) / f"vyperdrive_pano_{os.getpid()}"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    shadows = []
    try:
        w_so = tmp_dir / f"pano_0_{Path(core_so).name}"
        shutil.copyfile(core_so, w_so)
        saves = tmp_dir / "saves_0"
        saves.mkdir(parents=True, exist_ok=True)
        sh = load_emulation_core(str(w_so), save_dir=saves)
        for k, v in (core_opts or {}).items():
            sh.set_core_option(k, v)
        # Disable SNES OBJ/sprite layer in shadow core so no player/enemy sprites pollute the map
        for opt_k, opt_v in (
            ("snes9x_layer_5", "disabled"),
            ("snes9x_layer_obj", "disabled"),
            ("mesen_snes_hide_sprites", "true"),
            ("mesen_snes_disable_sprites", "true"),
        ):
            sh.set_core_option(opt_k, opt_v)
        sh.load_rom(Path(rom_path))
        shadows.append(sh)

        base_rgba = get_stage_1_rgba()
        ref_rgb = base_rgba[:, :, :3]
        ref_small = cv2.resize(
            cv2.cvtColor(ref_rgb, cv2.COLOR_RGB2GRAY),
            (STAGE_1_WIDTH // 2, STAGE_1_HEIGHT // 2),
            interpolation=cv2.INTER_AREA,
        )
        prev_rects: list[tuple[int, int, int, int]] = []

        while not stop_evt.is_set():
            try:
                job = in_q.get(timeout=0.05)
            except Exception:
                continue
            if job is None:
                break
            snap, _live_x, _live_pb = job
            if not sh.deserialize_state(snap):
                continue
            for b in range(16):
                sh.set_button(0, b, False)
            sh.step_frame()
            getattr(sh, "audio_buffer", []).clear()
            pb = _grab_playfield_bgr(sh)

            work_rgba = base_rgba.copy()
            dirty_boxes: list[tuple[int, int, int, int]] = list(prev_rects)
            prev_rects.clear()

            if pb is not None:
                mean_luma = float(np.mean(pb))
                if 18.0 <= mean_luma <= 235.0:
                    sh_h, sh_w = pb.shape[:2]
                    crop = pb[16 : sh_h - 16, 24 : sh_w - 24]
                    patch_sm = cv2.resize(
                        cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY),
                        (crop.shape[1] // 2, crop.shape[0] // 2),
                        interpolation=cv2.INTER_AREA,
                    )
                    ph, pw = patch_sm.shape[:2]
                    if ph < ref_small.shape[0] and pw < ref_small.shape[1]:
                        res = cv2.matchTemplate(ref_small, patch_sm, cv2.TM_CCOEFF_NORMED)
                        _, max_val, _, max_loc = cv2.minMaxLoc(res)
                        if max_val >= 0.52:
                            mx = max_loc[0] * 2 - 24
                            my = max_loc[1] * 2 - 16
                            x0, y0 = max(0, mx), max(0, my)
                            x1, y1 = min(STAGE_1_WIDTH, mx + sh_w), min(STAGE_1_HEIGHT, my + sh_h)
                            if x1 > x0 and y1 > y0:
                                live_rgb = cv2.cvtColor(pb[(y0 - my) : (y1 - my), (x0 - mx) : (x1 - mx)], cv2.COLOR_BGR2RGB)
                                ref_sub = base_rgba[y0:y1, x0:x1, :3]
                                diff = np.max(np.abs(live_rgb.astype(np.int16) - ref_sub.astype(np.int16)), axis=2)
                                fg_mask = (diff > 28) & (base_rgba[y0:y1, x0:x1, 3] > 0)
                                if np.any(fg_mask):
                                    dst = work_rgba[y0:y1, x0:x1]
                                    dst[fg_mask, :3] = live_rgb[fg_mask]
                                    dst[fg_mask, 3] = 255
                                    prev_rects.append((x0, y0, x1, y1))
                                    dirty_boxes.append((x0, y0, x1, y1))

            new_patches: list[tuple[int, int, np.ndarray]] = []
            if dirty_boxes:
                ux0 = min(b[0] for b in dirty_boxes)
                uy0 = min(b[1] for b in dirty_boxes)
                ux1 = max(b[2] for b in dirty_boxes)
                uy1 = max(b[3] for b in dirty_boxes)
                if ux1 > ux0 and uy1 > uy0:
                    new_patches.append((ux0, uy0, work_rgba[uy0:uy1, ux0:ux1].copy()))

            if new_patches:
                while out_q.full():
                    try:
                        out_q.get_nowait()
                    except Exception:
                        break
                try:
                    out_q.put_nowait(new_patches)
                except Exception:
                    pass
    finally:
        for sh in shadows:
            try:
                sh.close()
            except Exception:
                pass
        shutil.rmtree(tmp_dir, ignore_errors=True)

class ScoutEngine:
    def __init__(self, workers: int = 4, max_state_bytes: int = 4194304) -> None:
        self.active = False
        self.mode_label = ""
        self.n = workers
        self.max_state = max_state_bytes
        self._state_shm: Optional[shared_memory.SharedMemory] = None
        self._tile_shm: Optional[shared_memory.SharedMemory] = None
        self._res_shms: list[shared_memory.SharedMemory] = []
        self._res_arrays: list[np.ndarray] = []
        self._go_evts: list = []
        self._done_evts: list = []
        self._stop_evt = None
        self._procs: list[mp.Process] = []
        self._in_flight = False
        self.nodes: dict[tuple[int, int, int], dict] = {}
        self.edges: set[tuple[tuple[int, int, int], tuple[int, int, int]]] = set()
        self.tiles: dict[tuple[int, int], np.ndarray] = {}
        self.frontier: list[tuple[bytes, int, int]] = []
        self.player_node: Optional[tuple[int, int, int]] = (1, 0, 0)
        self.graph_path: Optional[Path] = None
        self._live_x, self._live_y = 88, 384
        self._wram_room_base_x, self._wram_room_base_y = 0, 224
        self._last_simon_x: Optional[int] = None
        self._last_simon_y: Optional[int] = None
        self._prev_bgr: Optional[np.ndarray] = None
        self.canvas_dirty = True
        import atexit
        atexit.register(self._close_pano_shadows)

    @staticmethod
    def _quantize(x: int, y: int) -> tuple[int, int, int]:
        return (1, int(round(x / 32.0)), int(round(y / 22.0)))

    def clear_all(self) -> None:
        self.nodes.clear()
        self.edges.clear()
        self.tiles.clear()
        self.frontier.clear()
        self._live_x, self._live_y = 88, 384
        self._wram_room_base_x, self._wram_room_base_y = 0, 224
        self._last_simon_x = None
        self._last_simon_y = None
        self.player_node = (1, 0, 0)
        self.canvas_dirty = True

    def start(self, core_path: Path, rom_path: Path, root_state: bytes, core_options: Optional[dict] = None, mode_label: str = "LIVE MAP", graph_path: Optional[Path] = None) -> bool:
        self.stop()
        self.graph_path = graph_path
        k_start = self._quantize(self._live_x, self._live_y)
        self.nodes.setdefault(k_start, {"stage": 1, "gx": k_start[1], "gy": k_start[2], "kind": "path", "live": True})
        self.active = True
        self.mode_label = "LIVE MAP"
        self._in_flight = False
        return True

    def _disabled_worker_start(self, core_path: Path, rom_path: Path, root_state: bytes, core_options: Optional[dict] = None, mode_label: str = "IDLE SCOUT", graph_path: Optional[Path] = None) -> bool:
        if not root_state or len(root_state) > self.max_state:
            return False
        self.stop()
        self.graph_path = graph_path
        if graph_path and graph_path.exists():
            self._load_graph(graph_path)
        ctx = mp.get_context("spawn")
        self._state_shm = shared_memory.SharedMemory(create=True, size=16 + (self.n + 1) * self.max_state)
        self._tile_shm = shared_memory.SharedMemory(create=True, size=self.n * TILE_BYTES)
        self._res_shms = [shared_memory.SharedMemory(create=True, size=48) for _ in range(self.n)]
        self._res_arrays = [np.ndarray((12,), dtype=np.int32, buffer=s.buf) for s in self._res_shms]
        self._go_evts = [ctx.Event() for _ in range(self.n)]
        self._done_evts = [ctx.Event() for _ in range(self.n)]
        self._stop_evt = ctx.Event()
        self._procs = [
            ctx.Process(target=_scout_worker, daemon=True, args=(i, str(core_path), str(rom_path), dict(core_options or {}), self._state_shm.name, self.max_state, self._res_shms[i].name, self._tile_shm.name, self._go_evts[i], self._done_evts[i], self._stop_evt))
            for i in range(self.n)
        ]
        for p in self._procs:
            p.start()
        k_start = self._quantize(self._live_x, self._live_y)
        self.nodes.setdefault(k_start, {"stage": 1, "gx": k_start[1], "gy": k_start[2], "kind": "path"})
        self.frontier = [(root_state, self._live_x, self._live_y)]
        self.active = True
        self.mode_label = mode_label
        self._in_flight = False
        return True

    def stop(self) -> None:
        self._close_pano_shadows()
        if self.active and self.graph_path:
            self._save_graph(self.graph_path)
        self.active = False
        self.mode_label = ""
        if self._stop_evt is not None:
            self._stop_evt.set()
        for p in self._procs:
            p.join(timeout=0.3)
        self._procs.clear()
        for shm in (self._state_shm, self._tile_shm, *self._res_shms):
            if shm is not None:
                try:
                    shm.close()
                    shm.unlink()
                except Exception:
                    pass
        self._state_shm = None
        self._tile_shm = None
        self._res_shms.clear()
        self._res_arrays.clear()

    def step(self) -> None:
        return
        if not self.active or self._state_shm is None or self._tile_shm is None:
            return
        if self._in_flight and all(e.is_set() for e in self._done_evts):
            for e in self._done_evts:
                e.clear()
            self._in_flight = False
            for i in range(self.n):
                arr = self._res_arrays[i]
                if int(arr[0]) != 1:
                    continue
                x0, y0, is_cut = int(arr[2]), int(arr[3]), bool(arr[4])
                x1, y1, has_tile = int(arr[6]), int(arr[7]), bool(arr[8])
                k0 = self._quantize(x0, y0)
                k1 = self._quantize(x1, y1)
                kind = "door" if is_cut else ("wall" if k0 == k1 else "path")
                is_new = k1 not in self.nodes
                self.nodes.setdefault(k0, {"stage": 1, "gx": k0[1], "gy": k0[2], "kind": "path"})
                if not self.nodes.get(k1, {}).get("live", False):
                    if self.nodes.get(k1, {}).get("kind") == "door":
                        kind = "door"
                    self.nodes[k1] = {"stage": 1, "gx": k1[1], "gy": k1[2], "kind": kind}
                    if has_tile and (is_new or (k1[1], k1[2]) not in self.tiles):
                        t_off = i * TILE_BYTES
                        raw_t = bytes(self._tile_shm.buf[t_off : t_off + TILE_BYTES])
                        img_t = np.frombuffer(raw_t, dtype=np.uint8).reshape((TILE_H, TILE_W, 3)).copy()
                        self.tiles[(k1[1], k1[2])] = img_t
                        self.canvas_dirty = True
                if k0 != k1:
                    self.edges.add((k0, k1))
                out_sz = int(arr[10])
                dist_sq = (x1 - self._live_x) ** 2 + (y1 - self._live_y) ** 2
                if dist_sq <= 640 ** 2 and (is_new or is_cut or len(self.frontier) < 6) and 0 < out_sz <= self.max_state and len(self.frontier) < 64:
                    off = 16 + (i + 1) * self.max_state
                    self.frontier.append((bytes(self._state_shm.buf[off : off + out_sz]), x1, y1))
        if not self._in_flight and self.frontier:
            self.frontier = [f for f in self.frontier if (f[1] - self._live_x) ** 2 + (f[2] - self._live_y) ** 2 <= 640 ** 2]
        if not self._in_flight and self.frontier:
            best_i = min(range(len(self.frontier)), key=lambda j: (self.frontier[j][1] - self._live_x) ** 2 + (self.frontier[j][2] - self._live_y) ** 2) if len(self.frontier) > 1 else 0
            seed, sx, sy = self.frontier.pop(best_i) if len(self.frontier) > 1 else self.frontier[0]
            sz = len(seed)
            self._state_shm.buf[:4] = sz.to_bytes(4, "little")
            self._state_shm.buf[4:8] = (60).to_bytes(4, "little")
            self._state_shm.buf[8:12] = int(sx).to_bytes(4, "little", signed=True)
            self._state_shm.buf[12:16] = int(sy).to_bytes(4, "little", signed=True)
            self._state_shm.buf[16 : 16 + sz] = seed
            for e in self._go_evts:
                e.set()
            self._in_flight = True

    def _close_pano_shadows(self) -> None:
        stop_evt = getattr(self, "_pano_stop_evt", None)
        if stop_evt is not None:
            try:
                stop_evt.set()
            except Exception:
                pass
        for q in (getattr(self, "_pano_in_q", None), getattr(self, "_pano_out_q", None)):
            if q is not None:
                try:
                    q.cancel_join_thread()
                    q.close()
                except Exception:
                    pass
        proc = getattr(self, "_pano_proc", None)
        if proc is not None:
            if proc.is_alive():
                proc.join(timeout=0.25)
                if proc.is_alive():
                    proc.terminate()
                    proc.join(timeout=0.2)
        self._pano_proc = None
        self._pano_stop_evt = None
        self._pano_in_q = None
        self._pano_out_q = None

    def pop_pano_patches(self) -> list[tuple[int, int, np.ndarray]]:
        patches = getattr(self, "_s1_patches", None)
        if not patches:
            return []
        res = list(patches)
        patches.clear()
        return res

    def update_live_panorama(self, core, core_path: Optional[Path], rom_path: Optional[Path], enabled: bool) -> None:
        if getattr(self, "_pano_proc", None) is not None:
            self._close_pano_shadows()
        if not enabled:
            return
        tick = getattr(self, "_pano_tick", 0) + 1
        self._pano_tick = tick
        if (tick % 2) != 0:
            return

        pb = _grab_playfield_bgr(core)
        if pb is None:
            return
        mean_luma = float(np.mean(pb))
        if mean_luma < 18.0 or mean_luma > 235.0:
            return

        from .maps.snes.cv4.stage_1 import STAGE_1_HEIGHT, STAGE_1_WIDTH, get_stage_1_rgba

        base_rgba = getattr(self, "_s1_base_rgba", None)
        ref_small = getattr(self, "_s1_ref_small", None)
        if base_rgba is None or ref_small is None:
            base_rgba = get_stage_1_rgba()
            ref_small = cv2.resize(
                cv2.cvtColor(base_rgba[:, :, :3], cv2.COLOR_RGB2GRAY),
                (STAGE_1_WIDTH // 2, STAGE_1_HEIGHT // 2),
                interpolation=cv2.INTER_AREA,
            )
            self._s1_base_rgba = base_rgba
            self._s1_ref_small = ref_small

        sh_h, sh_w = pb.shape[:2]
        crop = pb[16 : sh_h - 16, 24 : sh_w - 24]
        patch_sm = cv2.resize(
            cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY),
            (crop.shape[1] // 2, crop.shape[0] // 2),
            interpolation=cv2.INTER_AREA,
        )
        ph, pw = patch_sm.shape[:2]
        if ph >= ref_small.shape[0] or pw >= ref_small.shape[1]:
            return

        last_mx = getattr(self, "_s1_last_mx", None)
        if last_mx is not None:
            x_min = max(0, (last_mx // 2) - 160)
            x_max = min(STAGE_1_WIDTH // 2, (last_mx // 2) + pw + 160)
        else:
            x_min, x_max = 0, STAGE_1_WIDTH // 2

        if (x_max - x_min) <= pw:
            x_min, x_max = 0, STAGE_1_WIDTH // 2

        res = cv2.matchTemplate(ref_small[:, x_min:x_max], patch_sm, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if max_val < 0.55 and (x_min > 0 or x_max < STAGE_1_WIDTH // 2):
            res = cv2.matchTemplate(ref_small, patch_sm, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(res)
            x_min = 0
        if max_val < 0.55:
            return

        mx = (x_min + max_loc[0]) * 2 - 24
        my = max_loc[1] * 2 - 16
        self._s1_last_mx = mx

        # Exact screen-to-map Simon position so the player marker matches the live frame 1:1
        sx_scr = int(getattr(self, "_last_simon_x", 128) or 128) & 0xFF
        sy_scr = int(getattr(self, "_last_simon_y", 160) or 160) & 0xFF
        top_crop = int(int(getattr(core, "frame_height", 224) or 224) * 0.22)
        sy_pb = max(0, min(sh_h - 1, sy_scr - top_crop))
        self._live_x = max(0, min(STAGE_1_WIDTH - 1, mx + sx_scr))
        self._live_y = max(0, min(STAGE_1_HEIGHT - 1, my + sy_pb))

        x0, y0 = max(0, mx), max(0, my)
        x1, y1 = min(STAGE_1_WIDTH, mx + sh_w), min(STAGE_1_HEIGHT, my + sh_h)
        if x1 <= x0 or y1 <= y0:
            return

        live_rgb = cv2.cvtColor(pb[(y0 - my) : (y1 - my), (x0 - mx) : (x1 - mx)], cv2.COLOR_BGR2RGB)
        ref_sub = base_rgba[y0:y1, x0:x1, :3]
        gain = float(np.mean(ref_sub) + 1.0) / float(np.mean(live_rgb) + 1.0)
        norm_rgb = np.clip(live_rgb.astype(np.float32) * gain, 0, 255).astype(np.uint8)

        # Direct 1:1 live screen composite over valid stage pixels (no Simon cutout, no parallax ghosting)
        work_sub = base_rgba[y0:y1, x0:x1].copy()
        valid = work_sub[:, :, 3] > 0
        work_sub[valid, :3] = norm_rgb[valid]
        work_sub[valid, 3] = 255

        prev_box = getattr(self, "_s1_prev_box", None)
        self._s1_prev_box = (x0, y0, x1, y1)
        patches = getattr(self, "_s1_patches", None)
        if patches is None:
            patches = []
            self._s1_patches = patches
        patches.clear()
        if prev_box is not None and prev_box != (x0, y0, x1, y1):
            px0, py0, px1, py1 = prev_box
            patches.append((px0, py0, base_rgba[py0:py1, px0:px1].copy()))
        patches.append((x0, y0, work_sub))

    def update_live_player(self, core) -> None:
        wram_ok = False
        try:
            view = core.get_memory_view(2) if hasattr(core, "get_memory_view") else None
            if view is not None and len(view) >= 0x0560:
                sx = int.from_bytes(view[0x054A:0x054C], "little")
                sy = int.from_bytes(view[0x054E:0x0550], "little")
                cx = int.from_bytes(view[0x001C:0x001E], "little")
                if 0 < sx < 7431 and 0 < sy < 2048:
                    # Smooth 1:1 world X from camera scroll + screen offset (fallback to room accumulator)
                    if 0 <= cx < 7431 and abs((cx + (sx & 0xFF)) - self._live_x) < 320:
                        self._live_x = cx + (sx & 0xFF)
                    else:
                        if self._last_simon_x is not None and abs(sx - self._last_simon_x) > 160:
                            if sx < 96 and self._last_simon_x > 160:
                                self._wram_room_base_x += self._last_simon_x
                            elif sx > 160 and self._last_simon_x < 96:
                                self._wram_room_base_x = max(0, self._wram_room_base_x - sx)
                        self._live_x = self._wram_room_base_x + sx
                    self._last_simon_x = sx
                    self._last_simon_y = sy
                    self._live_y = self._wram_room_base_y + sy
                    wram_ok = True
        except Exception:
            wram_ok = False
        if not wram_ok:
            b = _grab_playfield_bgr(core)
            if b is not None and self._prev_bgr is not None:
                dx, dy, _ = _measure_scroll(self._prev_bgr, b)
                if dx != 0 or dy != 0:
                    self._live_x += dx
                    self._live_y += dy
            self._prev_bgr = b
        self.player_node = self._quantize(self._live_x, self._live_y)

    def build_stitched_rgba(self) -> Optional[np.ndarray]:
        if not self.tiles:
            return None
        gxs = [gx for (gx, _) in self.tiles.keys()]
        gys = [gy for (_, gy) in self.tiles.keys()]
        min_gx, max_gx = min(gxs), max(gxs)
        min_gy, max_gy = min(gys), max(gys)
        step_x = max(8, TILE_W // 4)
        step_y = max(6, TILE_H // 4)
        w = min(1024, (max_gx - min_gx) * step_x + TILE_W)
        h = min(512, (max_gy - min_gy) * step_y + TILE_H)
        canvas = np.zeros((h, w, 4), dtype=np.uint8)
        for (gx, gy), bgr in sorted(self.tiles.items()):
            px = (gx - min_gx) * step_x
            py = (gy - min_gy) * step_y
            if px < 0 or py < 0 or px + TILE_W > w or py + TILE_H > h:
                continue
            rgba = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGBA)
            canvas[py : py + TILE_H, px : px + TILE_W] = rgba
        return canvas

    def _save_graph(self, path: Path) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"nodes": list(self.nodes.values()), "edges": [[list(a), list(b)] for a, b in self.edges]}))
        except Exception:
            pass

    def _load_graph(self, path: Path) -> None:
        try:
            data = json.loads(path.read_text())
            self.nodes = {(n["stage"], n["gx"], n["gy"]): n for n in data.get("nodes", [])}
            self.edges = {(tuple(a), tuple(b)) for a, b in data.get("edges", [])}
        except Exception:
            pass
