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

def _pano_subprocess_worker(core_so: str, rom_path: str, core_opts: dict, shm_name: str, max_state: int, in_q, out_q, stop_evt) -> None:
    tmp_dir = Path(tempfile.gettempdir()) / f'vyperdrive_pano_{os.getpid()}'
    tmp_dir.mkdir(parents=True, exist_ok=True)
    sh = None
    try:
        w_so = tmp_dir / f'pano_1_{Path(core_so).name}'
        shutil.copyfile(core_so, w_so)
        saves = tmp_dir / 'saves_1'
        saves.mkdir(parents=True, exist_ok=True)
        pano_shm = shared_memory.SharedMemory(name=shm_name)
        sh = load_emulation_core(str(w_so), save_dir=saves)
        for k, v in (core_opts or {}).items():
            try:
                sh.set_core_option(k, v)
            except Exception:
                pass
        fg_opts = (
            ('mesen_snes_hide_bg_layer_1', 'disabled'),
            ('mesen_snes_hide_bg_layer_2', 'enabled'),
            ('mesen_snes_hide_bg_layer_3', 'disabled'),
            ('mesen_snes_hide_bg_layer_4', 'enabled'),
            ('mesen_snes_hide_sprites', 'enabled'),
        )
        obj_opts = (
            ('mesen_snes_hide_bg_layer_1', 'enabled'),
            ('mesen_snes_hide_bg_layer_2', 'enabled'),
            ('mesen_snes_hide_bg_layer_3', 'enabled'),
            ('mesen_snes_hide_bg_layer_4', 'enabled'),
            ('mesen_snes_hide_sprites', 'disabled'),
        )
        for opt_k, opt_v in fg_opts:
            sh.set_core_option(opt_k, opt_v)
        sh.load_rom(Path(rom_path))
        for opt_k, opt_v in fg_opts:
            sh.set_core_option(opt_k, opt_v)
        sh.step_frame()
        cur_mode = 'fg'
        while not stop_evt.is_set():
            try:
                msg = in_q.get(timeout=0.03)
            except Exception:
                continue
            if msg is None:
                break
            kind, sz, mx, my = msg
            if sz <= 0 or sz > max_state or not sh.deserialize_state(bytes(pano_shm.buf[:sz])):
                continue
            mode_changed = kind != cur_mode
            if mode_changed:
                opts = fg_opts if kind == 'fg' else obj_opts
                for opt_k, opt_v in opts:
                    sh.set_core_option(opt_k, opt_v)
                cur_mode = kind
            for b in range(16):
                sh.set_button(0, b, False)
            sh.step_frame()
            if mode_changed:
                sh.step_frame()
            getattr(sh, 'audio_buffer', []).clear()
            pb = _grab_playfield_bgr(sh)
            if pb is None or pb.size == 0:
                continue
            if kind == 'fg':
                if float(np.mean(pb)) < 4.0:
                    continue
                rgba = cv2.cvtColor(pb, cv2.COLOR_BGR2RGBA)
                rgba[:, :, 3] = np.where(np.max(pb, axis=2) > 8, 255, 0).astype(np.uint8)
            else:
                bg_c = np.median(pb[::8, ::8].reshape(-1, 3), axis=0).astype(np.int16)
                diff = np.max(np.abs(pb.astype(np.int16) - bg_c), axis=2)
                rgba = cv2.cvtColor(pb, cv2.COLOR_BGR2RGBA)
                rgba[:, :, 3] = np.where(diff > 10, 255, 0).astype(np.uint8)
            try:
                out_q.put_nowait((kind, mx, my, rgba))
            except Exception:
                pass
    except Exception:
        import traceback
        traceback.print_exc()
    finally:
        try:
            pano_shm.close()
        except Exception:
            pass
        if sh is not None:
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

    def stop(self, close_pano: bool = True) -> None:
        if close_pano:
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
        pshm = getattr(self, "_pano_shm", None)
        if pshm is not None:
            try:
                pshm.close()
                pshm.unlink()
            except Exception:
                pass
        self._pano_shm = None
        self._pano_proc = None
        self._pano_stop_evt = None
        self._pano_in_q = None
        self._pano_out_q = None

    def pop_pano_patches(self) -> list[tuple[int, int, np.ndarray]]:
        ap = getattr(self, '_atlas_patches', None)
        if ap:
            res = list(ap)
            ap.clear()
            return res
        patches = getattr(self, "_s1_patches", None)
        if not patches:
            return []
        res = list(patches)
        patches.clear()
        return res

    def _stage_save_path(self, rom_path: Optional[Path], stage_id: int) -> Optional[Path]:
        if rom_path is None:
            return None
        d = Path.home() / '.local' / 'share' / 'vyperdrive' / 'maps'
        d.mkdir(parents=True, exist_ok=True)
        return d / f'{Path(rom_path).stem}_atlas.npz'

    def _load_stage_canvas(self, rom_path: Optional[Path], stage_id: int) -> None:
        if rom_path is not None:
            self._map_rom_path = rom_path
        sid = int(stage_id)
        self._map_stage_id = sid
        self._map_save_path = self._stage_save_path(rom_path or getattr(self, '_map_rom_path', None), sid)
        self._map_bg_rgba[:] = 0
        self._map_rgba[:] = 0
        self._map_prev_obj_box = None
        self._map_last_fg_xy = None
        self._map_full_dirty = True
        self._load_all_stage_bgs(rom_path or getattr(self, '_map_rom_path', None))
        entry = self._atlas_stages.get(sid)
        if isinstance(entry, tuple) and len(entry) in (2, 3):
            c0, r0, sub_arr = (entry[0], 0, entry[1]) if len(entry) == 2 else entry
            if sub_arr is not None and sub_arr.ndim == 3 and sub_arr.shape[2] == 4:
                c0, r0 = max(0, int(c0)), max(0, int(r0))
                w = min(sub_arr.shape[1], self.MAP_W - c0)
                h = min(sub_arr.shape[0], self.MAP_H - r0)
                if w > 0 and h > 0:
                    self._map_bg_rgba[r0 : r0 + h, c0 : c0 + w] = sub_arr[:h, :w]
                    self._map_rgba[r0 : r0 + h, c0 : c0 + w] = sub_arr[:h, :w]
        self._atlas_stages.setdefault(sid, None)
        self._rebuild_atlas()

    def _ensure_live_map_canvas(self, rom_path: Optional[Path] = None, stage_id: int = 0) -> None:
        if getattr(self, '_map_rgba', None) is not None:
            if getattr(self, '_map_stage_id', None) == int(stage_id):
                return
            if getattr(self, '_atlas_stages', None) is not None and getattr(self, '_map_stage_id', None) is not None:
                m = self._map_bg_rgba[:, :, 3] > 0
                cols = np.where(m.any(axis=0))[0]
                rows = np.where(m.any(axis=1))[0]
                if len(cols) > 0 and len(rows) > 0:
                    c0, c1 = max(0, int(cols[0]) - 16), min(self.MAP_W, int(cols[-1]) + 64)
                    r0, r1 = max(0, int(rows[0]) - 16), min(self.MAP_H, int(rows[-1]) + 32)
                    self._atlas_stages[int(self._map_stage_id)] = (c0, r0, self._map_bg_rgba[r0:r1, c0:c1].copy())
                else:
                    self._atlas_stages.pop(int(self._map_stage_id), None)
            self.save_live_map(async_save=True, force=True)
            old_sid = getattr(self, '_map_stage_id', None)
            print(f'[MAP] stage {old_sid} -> {int(stage_id)}', flush=True)
            self._load_stage_canvas(rom_path, stage_id)
            return
        self.MAP_W, self.MAP_H = 4096, 2048
        self._map_bg_rgba = np.zeros((self.MAP_H, self.MAP_W, 4), dtype=np.uint8)
        self._map_rgba = np.zeros((self.MAP_H, self.MAP_W, 4), dtype=np.uint8)
        self._map_prev_pb = None
        self._map_mx, self._map_my = 0, 256
        self._map_rom_path = rom_path
        self._load_stage_canvas(rom_path, stage_id)
        import atexit as _atexit
        _atexit.register(self.save_live_map)

    def save_live_map(self, async_save: bool = False, force: bool = False) -> None:
        dst = getattr(self, '_map_save_path', None)
        if dst is None:
            return
        stages = getattr(self, '_atlas_stages', None) or {}
        cur_sid = getattr(self, '_map_stage_id', None)
        bg = getattr(self, '_map_bg_rgba', None)
        sids_out: list[int] = []
        c0s_out: list[int] = []
        r0s_out: list[int] = []
        payload: dict[str, Any] = {}
        for sid, entry in sorted(list(stages.items())):
            if cur_sid is not None and sid == int(cur_sid) and bg is not None:
                m = bg[:, :, 3] > 0
                cols = np.where(m.any(axis=0))[0]
                rows = np.where(m.any(axis=1))[0]
                if len(cols) > 0 and len(rows) > 0:
                    c0, c1 = max(0, int(cols[0]) - 16), min(self.MAP_W, int(cols[-1]) + 16)
                    r0, r1 = max(0, int(rows[0]) - 16), min(self.MAP_H, int(rows[-1]) + 16)
                    sids_out.append(int(sid))
                    c0s_out.append(int(c0))
                    r0s_out.append(int(r0))
                    payload[f'bg_{int(sid)}'] = bg[r0:r1, c0:c1].copy()
            elif isinstance(entry, tuple) and len(entry) in (2, 3):
                c0, r0, sub_arr = (entry[0], 0, entry[1]) if len(entry) == 2 else entry
                if sub_arr is not None and sub_arr.shape[0] > 0 and sub_arr.shape[1] > 0:
                    sids_out.append(int(sid))
                    c0s_out.append(int(c0))
                    r0s_out.append(int(r0))
                    payload[f'bg_{int(sid)}'] = sub_arr
        if not payload:
            return
        payload['sids'] = np.array(sids_out, dtype=np.int32)
        payload['c0s'] = np.array(c0s_out, dtype=np.int32)
        payload['r0s'] = np.array(r0s_out, dtype=np.int32)
        tmp = dst.with_name(dst.stem + '.tmp.npz')
        def _write() -> None:
            import os as _os
            try:
                with open(tmp, 'wb') as f:
                    np.savez_compressed(f, **payload)
                _os.replace(tmp, dst)
            except Exception:
                try:
                    if tmp.exists():
                        tmp.unlink()
                except Exception:
                    pass
        if async_save:
            import threading as _th
            if force or not getattr(self, '_map_saving', False):
                self._map_saving = True
                def _run() -> None:
                    try:
                        _write()
                    finally:
                        self._map_saving = False
                _th.Thread(target=_run, daemon=True).start()
        else:
            _write()

    def get_live_map_canvas(self) -> Optional[np.ndarray]:
        atl = getattr(self, '_atlas_rgba', None)
        return atl if atl is not None else getattr(self, '_map_rgba', None)

    def get_atlas_size(self) -> tuple[int, int]:
        atl = getattr(self, '_atlas_rgba', None)
        if atl is not None:
            return (int(atl.shape[1]), int(atl.shape[0]))
        return (int(getattr(self, 'MAP_W', 4096)), int(getattr(self, 'MAP_H', 2048)))

    def get_atlas_version(self) -> int:
        return int(getattr(self, '_atlas_ver', 0))

    def get_stage_dividers(self) -> list[tuple[int, int, int, int]]:
        lay = getattr(self, '_atlas_layout', None) or {}
        return [(sid, info[0], info[1], info[5]) for sid, info in sorted(lay.items())]

    def stage_to_atlas_xy(self, stage_id: str | int, x: float, y: float) -> tuple[float, float]:
        try:
            sid = int(stage_id)
        except Exception:
            sid = 0
        lay = getattr(self, '_atlas_layout', None) or {}
        if sid in lay:
            ax0, ay0, sx0, sy0, _, _ = lay[sid]
            return (float(ax0) + (float(x) - float(sx0)), float(ay0) + (float(y) - float(sy0)))
        return (float(x), float(y))

    def get_live_atlas_xy(self) -> tuple[float, float]:
        sid = int(getattr(self, '_map_stage_id', 0) or 0)
        return self.stage_to_atlas_xy(sid, float(getattr(self, '_live_x', 0)), float(getattr(self, '_live_y', 256)))

    def _load_all_stage_bgs(self, rom_path: Optional[Path]) -> None:
        if getattr(self, '_atlas_stages', None) is None:
            self._atlas_stages = {}
        if getattr(self, '_atlas_patches', None) is None:
            self._atlas_patches = []
        if rom_path is None:
            return
        d = Path.home() / '.local' / 'share' / 'vyperdrive' / 'maps'
        if not d.exists():
            return
        ap = self._stage_save_path(rom_path, 0)
        if ap is not None and ap.exists():
            try:
                with np.load(ap) as data:
                    sids = data['sids'] if 'sids' in data else []
                    c0s = data['c0s'] if 'c0s' in data else []
                    r0s = data['r0s'] if 'r0s' in data else [0] * len(sids)
                    for sid_v, c0_v, r0_v in zip(sids, c0s, r0s):
                        sid = int(sid_v)
                        k = f'bg_{sid}'
                        if sid not in self._atlas_stages and k in data:
                            bg = data[k]
                            if bg.ndim == 3 and bg.shape[2] == 4 and bg.shape[0] > 0 and bg.shape[1] > 0:
                                m = bg[:, :, 3] > 0
                                rows = np.where(m.any(axis=1))[0]
                                if len(rows) > 0:
                                    yr0, yr1 = int(rows[0]), int(rows[-1]) + 1
                                    self._atlas_stages[sid] = (max(0, int(c0_v)), max(0, int(r0_v) + yr0), bg[yr0:yr1].copy())
            except Exception:
                pass
        pref = f'{Path(rom_path).stem}_s'
        for f in sorted(d.glob(f'{pref}*_fg.npz')):
            try:
                mid = f.stem[len(pref):]
                sid = int(mid.split('_', 1)[0])
                if sid not in self._atlas_stages:
                    with np.load(f) as data:
                        bg = data['bg_rgba']
                        c0_base = max(0, int(data['c0'])) if 'c0' in data else 0
                        if bg.ndim == 3 and bg.shape[2] == 4 and bg.shape[0] > 0 and bg.shape[1] > 0:
                            m = bg[:, :, 3] > 0
                            cols = np.where(m.any(axis=0))[0]
                            rows = np.where(m.any(axis=1))[0]
                            if len(cols) > 0 and len(rows) > 0:
                                c0, c1 = max(0, int(cols[0]) - 16), min(bg.shape[1], int(cols[-1]) + 32)
                                r0, r1 = max(0, int(rows[0]) - 16), min(bg.shape[0], int(rows[-1]) + 32)
                                self._atlas_stages[sid] = (c0_base + c0, r0, bg[r0:r1, c0:c1].copy())
            except Exception:
                pass

    def _rebuild_atlas(self) -> None:
        stages = getattr(self, '_atlas_stages', None)
        if stages is None:
            stages = {}
            self._atlas_stages = stages
        cur_sid = int(getattr(self, '_map_stage_id', 0) or 0)
        if getattr(self, '_map_rgba', None) is not None and cur_sid not in stages:
            stages[cur_sid] = None
        dag = getattr(self, 'save_dag', None)
        dag_pts: dict[int, list[tuple[int, int]]] = {}
        if dag is not None:
            for n in dag.nodes.values():
                try:
                    ns = int(n.stage_id)
                    dag_pts.setdefault(ns, []).append((int(n.world_pos[0]), int(n.world_pos[1])))
                except Exception:
                    pass
        sids = sorted(set(stages.keys()) | set(dag_pts.keys()))
        if not sids:
            sids = [cur_sid]
        gap_x, gap_y = 24, 16
        max_row_w = 8192
        layout: dict[int, tuple[int, int, int, int, int, int]] = {}
        slices: list[tuple[int, int, int, int, int, int, bool, Any]] = []
        cur_x, cur_y, cur_row_h, max_used_x = 0, 0, 0, 0
        for sid in sids:
            is_cur = (sid == cur_sid and getattr(self, '_map_rgba', None) is not None)
            entry = self._map_rgba if is_cur else stages.get(sid)
            min_x = max_x = min_y = max_y = None
            if is_cur:
                m = entry[:, :, 3] > 0
                cols = np.where(m.any(axis=0))[0]
                rows = np.where(m.any(axis=1))[0]
                if len(cols) > 0 and len(rows) > 0:
                    min_x, max_x = int(cols[0]), int(cols[-1]) + 1
                    min_y, max_y = int(rows[0]), int(rows[-1]) + 1
            elif isinstance(entry, tuple) and len(entry) in (2, 3):
                c0, r0, sub_arr = (entry[0], 0, entry[1]) if len(entry) == 2 else entry
                if sub_arr is not None and sub_arr.shape[0] > 0 and sub_arr.shape[1] > 0:
                    min_x, max_x = int(c0), int(c0) + int(sub_arr.shape[1])
                    min_y, max_y = int(r0), int(r0) + int(sub_arr.shape[0])
            for dx, dy in dag_pts.get(sid, []):
                lx0, lx1 = max(0, dx - 32), min(self.MAP_W, dx + 32)
                ly0, ly1 = max(0, dy - 32), min(self.MAP_H, dy + 32)
                min_x = lx0 if min_x is None else min(min_x, lx0)
                max_x = lx1 if max_x is None else max(max_x, lx1)
                min_y = ly0 if min_y is None else min(min_y, ly0)
                max_y = ly1 if max_y is None else max(max_y, ly1)
            if min_x is None or max_x is None or max_x <= min_x:
                min_x, max_x = 0, 320
            if min_y is None or max_y is None or max_y <= min_y:
                min_y, max_y = 200, 512
            pad_x0 = max(0, min_x - (128 if is_cur else 16))
            pad_x1 = min(self.MAP_W, max_x + (512 if is_cur else 64))
            pad_y0 = max(0, min_y - (256 if is_cur else 16))
            pad_y1 = min(self.MAP_H, max_y + (256 if is_cur else 32))
            w = max(64, pad_x1 - pad_x0)
            h = max(64, pad_y1 - pad_y0)
            if cur_x > 0 and cur_x + w > max_row_w:
                cur_y += cur_row_h + gap_y
                cur_x = 0
                cur_row_h = 0
            layout[sid] = (cur_x, cur_y, pad_x0, pad_y0, w, h)
            slices.append((cur_x, cur_y, pad_x0, pad_y0, w, h, is_cur, entry))
            cur_row_h = max(cur_row_h, h)
            max_used_x = max(max_used_x, cur_x + w)
            cur_x += w + gap_x
        atlas_w = max(1024, max_used_x)
        atlas_h = max(256, cur_y + cur_row_h)
        atl = np.zeros((atlas_h, atlas_w, 4), dtype=np.uint8)
        for ax0, ay0, sx0, sy0, w, h, is_cur, entry in slices:
            if entry is None:
                continue
            if is_cur or not isinstance(entry, tuple):
                atl[ay0 : ay0 + h, ax0 : ax0 + w] = entry[sy0 : sy0 + h, sx0 : sx0 + w]
            else:
                c0, r0, sub_arr = (entry[0], 0, entry[1]) if len(entry) == 2 else entry
                if sub_arr is not None and sub_arr.shape[0] > 0 and sub_arr.shape[1] > 0:
                    ox0 = max(sx0, int(c0))
                    ox1 = min(sx0 + w, int(c0) + int(sub_arr.shape[1]))
                    oy0 = max(sy0, int(r0))
                    oy1 = min(sy0 + h, int(r0) + int(sub_arr.shape[0]))
                    if ox1 > ox0 and oy1 > oy0:
                        atl[ay0 + (oy0 - sy0) : ay0 + (oy1 - sy0), ax0 + (ox0 - sx0) : ax0 + (ox1 - sx0)] = sub_arr[(oy0 - int(r0)) : (oy1 - int(r0)), (ox0 - int(c0)) : (ox1 - int(c0))]
        self._atlas_layout = layout
        self._atlas_rgba = atl
        self._atlas_patches = []
        self._atlas_ver = int(getattr(self, '_atlas_ver', 0)) + 1

    def _sync_atlas_box(self, x0: int, y0: int, x1: int, y1: int) -> None:
        atl = getattr(self, '_atlas_rgba', None)
        lay = getattr(self, '_atlas_layout', None)
        sid = int(getattr(self, '_map_stage_id', 0) or 0)
        if atl is None or lay is None or sid not in lay:
            self._rebuild_atlas()
            return
        ax0, ay0, sx0, sy0, w, h = lay[sid]
        if x0 < sx0 or x1 > sx0 + w or y0 < sy0 or y1 > sy0 + h:
            self._rebuild_atlas()
            return
        sub = self._map_rgba[y0:y1, x0:x1]
        dx0, dx1 = ax0 + (x0 - sx0), ax0 + (x1 - sx0)
        dy0, dy1 = ay0 + (y0 - sy0), ay0 + (y1 - sy0)
        atl[dy0:dy1, dx0:dx1] = sub
        ap = getattr(self, '_atlas_patches', None)
        if ap is None:
            ap = []
            self._atlas_patches = ap
        if len(ap) >= 32:
            ap.clear()
            self._atlas_ver = int(getattr(self, '_atlas_ver', 0)) + 1
        else:
            ap.append((dx0, dy0, sub.copy()))

    def _ensure_pano_shadows(self, core, core_path: Optional[Path], rom_path: Optional[Path]) -> bool:
        proc = getattr(self, '_pano_proc', None)
        if proc is not None and proc.is_alive():
            return True
        if proc is not None:
            self._pano_fails = getattr(self, '_pano_fails', 0) + 1
            print(f'[PANO] worker exited (code={proc.exitcode}, fails={self._pano_fails})', flush=True)
            self._close_pano_shadows()
        if getattr(self, '_pano_fails', 0) >= 2:
            return False
        cp = core_path or getattr(core, 'core_path', None)
        if not cp or not rom_path or not Path(cp).exists():
            return False
        import multiprocessing as _mp
        ctx = _mp.get_context('spawn')
        self._pano_stop_evt = ctx.Event()
        self._pano_in_q = ctx.Queue(maxsize=2)
        self._pano_out_q = ctx.Queue(maxsize=3)
        self._pano_shm = shared_memory.SharedMemory(create=True, size=self.max_state)
        core_opts = dict(getattr(core, 'core_options', None) or {})
        self._pano_proc = ctx.Process(
            target=_pano_subprocess_worker,
            args=(str(cp), str(rom_path), core_opts, self._pano_shm.name, self.max_state, self._pano_in_q, self._pano_out_q, self._pano_stop_evt),
            daemon=True,
        )
        self._pano_rom = str(rom_path)
        self._pano_proc.start()
        print(f'[PANO] started 1 worker pid={self._pano_proc.pid} host={os.getpid()} self={id(self)}', flush=True)
        return True

    def _wram_from_raw(self, raw: Optional[bytes]) -> Optional[bytes]:
        if not raw:
            return None
        try:
            raw = bytes(raw)
            import zlib as _zl
            if len(raw) >= 2 and raw[0] == 0x78 and raw[1] in (0x01, 0x9C, 0xDA):
                raw = _zl.decompress(raw)
            if len(raw) >= 11 and raw[0] == 1 and raw[9] == 0x78:
                csz = int.from_bytes(raw[5:9], 'little')
                if csz > 0 and 9 + csz <= len(raw):
                    raw = _zl.decompress(raw[9 : 9 + csz])
            off = getattr(self, '_mesen_wram_off', None)
            if off is not None and off + 0x20000 <= len(raw):
                return raw[off : off + 0x20000]
            pos = raw.find(b'workRam' + bytes(1))
            if pos >= 0:
                for k in range(pos + 8, min(len(raw) - 4, pos + 20)):
                    if int.from_bytes(raw[k : k + 4], 'little') == 0x20000:
                        self._mesen_wram_off = k + 4
                        print(f'[WRAM] locked Mesen2 workRam off={hex(k+4)} ({k+4})', flush=True)
                        return raw[k + 4 : k + 4 + 0x20000]
        except Exception:
            pass
        return None

    def _extract_wram(self, core) -> Optional[bytes]:
        try:
            view = core.get_memory_view(2) if hasattr(core, 'get_memory_view') else None
            if view is not None and len(view) >= 0x2000:
                return bytes(view)
        except Exception:
            pass
        try:
            try:
                raw = core.serialize_state(compress_level=0)
            except TypeError:
                raw = core.serialize_state()
            return self._wram_from_raw(raw)
        except Exception:
            return None

    def _ensure_save_dag(self, rom_path: Optional[Path]) -> None:
        if rom_path is None:
            return
        rp = str(rom_path)
        if getattr(self, '_dag_rom_str', None) == rp and getattr(self, 'save_dag', None) is not None:
            return
        try:
            import hashlib
            from .save_dag import SaveStateDAG
            sha = hashlib.sha1(Path(rom_path).read_bytes()).hexdigest()[:16]
            root = Path.home() / '.local' / 'share' / 'vyperdrive' / 'saves' / 'dag'
            self.save_dag = SaveStateDAG(root, sha)
            self._dag_rom_str = rp
            self._dag_thumb_cache = {}
            self._dag_diff_txt = ''
        except Exception as e:
            print(f'[DAG] init err: {e}', flush=True)

    def request_dag_commit(self, node_type: str = 'manual', label: str = '') -> None:
        self._dag_commit_req = (node_type, label)

    def request_dag_checkout(self, node_id: str) -> None:
        self._dag_checkout_req = node_id

    def get_dag_thumb_rgba(self, node_id: str) -> Optional[np.ndarray]:
        dag = getattr(self, 'save_dag', None)
        if dag is None or node_id not in dag.nodes:
            return None
        cache = getattr(self, '_dag_thumb_cache', None)
        if cache is None:
            cache = {}
            self._dag_thumb_cache = cache
        if node_id in cache:
            return cache[node_id]
        node = dag.nodes[node_id]
        if not node.thumb_file:
            return None
        tp = dag.blobs_dir / node.thumb_file
        if not tp.exists():
            return None
        try:
            arr = np.frombuffer(tp.read_bytes(), dtype=np.uint8)
            bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if bgr is None:
                return None
            rgba = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGBA)
            if len(cache) > 32:
                cache.pop(next(iter(cache)))
            cache[node_id] = rgba
            return rgba
        except Exception:
            return None


    def _eval_wram_profile(self, core, wram: bytes | memoryview | None = None) -> dict | None:
        from .wram_profile import WramProfileResolver
        res = getattr(self, "_wram_resolver", None)
        if res is None:
            res = WramProfileResolver()
            self._wram_resolver = res
        rp = getattr(self, "_last_rom_path", None)
        prof = res.resolve(rp)
        if prof is None:
            return None
        if wram is None:
            try:
                wram = core.get_memory_view(getattr(prof, "domain_id", 2)) if hasattr(core, "get_memory_view") else None
            except Exception:
                wram = None
        if wram is None:
            return None
        return prof.read(wram)

    def _process_dag_requests(self, core, rom_path: Optional[Path]) -> None:
        dag = getattr(self, 'save_dag', None)
        if dag is None:
            return
        co = getattr(self, '_dag_checkout_req', None)
        if co:
            self._dag_checkout_req = None
            try:
                raw = dag.checkout(co)
                if core.deserialize_state(raw):
                    print(f'[DAG] checkout {co}', flush=True)
                else:
                    print(f'[DAG] checkout failed {co}', flush=True)
            except Exception as e:
                print(f'[DAG] checkout err: {e}', flush=True)
        cm = getattr(self, '_dag_commit_req', None)
        if cm:
            self._dag_commit_req = None
            ntype, lbl = cm
            try:
                try:
                    snap = core.serialize_state(compress_level=0)
                except TypeError:
                    snap = core.serialize_state()
                if not snap:
                    return
                thumb_bytes = None
                pb = _grab_playfield_bgr(core)
                if pb is not None and pb.size > 0:
                    th = cv2.resize(pb, (160, 144), interpolation=cv2.INTER_AREA)
                    ok, enc = cv2.imencode('.png', th)
                    if ok:
                        thumb_bytes = enc.tobytes()
                sid = int(getattr(self, '_map_stage_id', 0) or 0)
                pos = (int(getattr(self, '_live_x', 0)), int(getattr(self, '_live_y', 256)))
                pstate = getattr(self, '_last_profile_state', None) or {}
                stats = {'stage': sid, 'x': pos[0], 'y': pos[1], **{k: v for k, v in pstate.items() if isinstance(v, (int, float, str))}}
                if not lbl and pstate.get('node_tag'):
                    lbl = str(pstate['node_tag'])
                node = dag.commit(snap, sid, pos, node_type=ntype, label=lbl, wram_stats=stats, thumb_bytes=thumb_bytes)
                print(f'[DAG] commit {node.node_id} s={sid} pos={pos} ({node.stored_size}B / {node.raw_size}B, kf={node.is_keyframe})', flush=True)
            except Exception as e:
                print(f'[DAG] commit err: {e}', flush=True)

    def update_live_panorama(self, core, core_path: Optional[Path], rom_path: Optional[Path], enabled: bool) -> None:
        if not enabled or rom_path is None:
            return
        self._ensure_save_dag(rom_path)
        self._process_dag_requests(core, rom_path)
        if getattr(self, '_pano_proc', None) is not None and getattr(self, '_pano_rom', None) not in (None, str(rom_path)):
            self._close_pano_shadows()
        tick = getattr(self, '_pano_tick', 0) + 1
        self._pano_tick = tick
        out_q = getattr(self, '_pano_out_q', None)
        if out_q is not None and getattr(self, '_map_rgba', None) is not None:
            latest_obj = None
            for _ in range(12):
                try:
                    kind, mx_c, my_c, rgba = out_q.get_nowait()
                except Exception:
                    break
                fh, fw = rgba.shape[:2]
                x0, y0 = max(0, mx_c), max(0, my_c)
                x1, y1 = min(self.MAP_W, mx_c + fw), min(self.MAP_H, my_c + fh)
                if x1 <= x0 or y1 <= y0:
                    continue
                sub = rgba[(y0 - my_c):(y1 - my_c), (x0 - mx_c):(x1 - mx_c)]
                if kind == 'fg':
                    m_fg = sub[:, :, 3] > 0
                    if np.any(m_fg):
                        dst_bg = self._map_bg_rgba[y0:y1, x0:x1]
                        dst_bg[m_fg] = sub[m_fg]
                        pob = getattr(self, '_map_prev_obj_box', None)
                        if pob is None or x1 <= pob[0] or x0 >= pob[2] or y1 <= pob[1] or y0 >= pob[3]:
                            dst_live = self._map_rgba[y0:y1, x0:x1]
                            dst_live[m_fg] = sub[m_fg]
                            self._sync_atlas_box(x0, y0, x1, y1)
                else:
                    latest_obj = (x0, y0, x1, y1, sub)
            if latest_obj is not None:
                x0, y0, x1, y1, obj_sub = latest_obj
                pob = getattr(self, '_map_prev_obj_box', None)
                if pob is not None and (not pob == (x0, y0, x1, y1)):
                    px0, py0, px1, py1 = pob
                    rest = self._map_bg_rgba[py0:py1, px0:px1].copy()
                    self._map_rgba[py0:py1, px0:px1] = rest
                    self._sync_atlas_box(px0, py0, px1, py1)
                comp = self._map_bg_rgba[y0:y1, x0:x1].copy()
                mask = obj_sub[:, :, 3] > 0
                comp[mask] = obj_sub[mask]
                self._map_rgba[y0:y1, x0:x1] = comp
                self._map_prev_obj_box = (x0, y0, x1, y1)
                self._sync_atlas_box(x0, y0, x1, y1)
        if (tick % 2) == 0:
            pb = _grab_playfield_bgr(core)
            if pb is None:
                return
            ml = float(np.mean(pb))
            if ml < 18.0 or ml > 235.0:
                self._map_prev_pb = None
                return
            sh_h, sh_w = pb.shape[:2]
            snap = None
            wram = None
            try:
                view = core.get_memory_view(2) if hasattr(core, 'get_memory_view') else None
                if view is not None and len(view) >= 0x2000:
                    wram = view.cast("B") if getattr(view, "format", "B") != "B" else view
            except Exception:
                pass
            if wram is None:
                try:
                    snap = core.serialize_state(compress_level=0)
                except TypeError:
                    snap = core.serialize_state()
                wram = self._wram_from_raw(snap)
            self._last_rom_path = rom_path
            pdata = self._eval_wram_profile(core, wram) if wram is not None else None
            self._last_profile_state = pdata
            if pdata is not None and not pdata.get("active", True):
                return
            if pdata is not None:
                sid = int(pdata["stage_id"])
                self._ensure_live_map_canvas(rom_path, sid)
                cx, cy, sx, sy = int(pdata["cx"]), int(pdata["cy"]), int(pdata["x"]), int(pdata["y"])
                top_crop = int(int(getattr(core, 'frame_height', 224) or 224) * 0.22)
                self._map_mx = max(0, min(self.MAP_W - sh_w, cx))
                self._map_my = max(0, min(self.MAP_H - sh_h, 256 + cy))
                self._live_x = max(0, min(self.MAP_W - 1, sx))
                self._live_y = max(0, min(self.MAP_H - 1, 256 + sy - top_crop))
            elif wram is None or "castlevania" not in str(rom_path).lower() or len(wram) < 0x0560:
                self._ensure_live_map_canvas(rom_path, 0)
            else:
                if not (wram[0x30] == 1 and wram[0x74] == 1):
                    return
                sid = int(wram[0x86])
                self._ensure_live_map_canvas(rom_path, sid)
                cx = int.from_bytes(wram[0x1C:0x1E], 'little')
                cy = int.from_bytes(wram[0x1E:0x20], 'little')
                sx = int.from_bytes(wram[0x54A:0x54C], 'little')
                sy = int.from_bytes(wram[0x54E:0x550], 'little')
                if 0 <= cx < 3840 and 0 <= cy < 512:
                    self._map_mx = max(0, min(self.MAP_W - sh_w, cx))
                    self._map_my = max(0, min(self.MAP_H - sh_h, 256 + cy))
                    top_crop = int(int(getattr(core, 'frame_height', 224) or 224) * 0.22)
                    self._live_x = max(0, min(self.MAP_W - 1, sx))
                    self._live_y = max(0, min(self.MAP_H - 1, 256 + sy - top_crop))
            if getattr(self, '_map_full_dirty', False):
                self._rebuild_atlas()
                self._map_full_dirty = False
            mx, my = int(self._map_mx), int(self._map_my)
            if self._ensure_pano_shadows(core, core_path, rom_path):
                in_q = getattr(self, '_pano_in_q', None)
                if in_q is not None:
                    last_fg = getattr(self, '_map_last_fg_xy', None)
                    need_fg = (last_fg is None or abs(mx - last_fg[0]) >= 48 or abs(my - last_fg[1]) >= 24) and (tick % 6) == 0
                    cur_obj_xy = (mx, my, int(self._live_x), int(self._live_y))
                    need_obj = (tick % 12) == 0 and in_q.empty() and cur_obj_xy != getattr(self, "_map_last_obj_xy", None)
                    pshm = getattr(self, "_pano_shm", None)
                    if (need_fg or need_obj) and pshm is not None and (need_fg or in_q.empty()):
                        if not snap:
                            try:
                                snap = core.serialize_state(compress_level=0)
                            except TypeError:
                                snap = core.serialize_state()
                            except Exception:
                                snap = None
                        sz = len(snap) if snap else 0
                        if 0 < sz <= self.max_state:
                            try:
                                pshm.buf[:sz] = snap
                                if need_fg:
                                    while in_q.full():
                                        try:
                                            in_q.get_nowait()
                                        except Exception:
                                            break
                                    in_q.put_nowait(('fg', sz, mx, my))
                                    self._map_last_fg_xy = (mx, my)
                                else:
                                    in_q.put_nowait(('obj', sz, mx, my))
                                    self._map_last_obj_xy = cur_obj_xy
                            except Exception:
                                pass
        if (tick % 300) == 0:
            self.save_live_map(async_save=True)

    def update_live_player(self, core) -> None:
        wram_ok = False
        try:
            pdata = self._eval_wram_profile(core)
            if pdata is not None:
                self._last_profile_state = pdata
                self._live_x = int(pdata["x"])
                if getattr(self, "_map_rgba", None) is not None:
                    top_crop = int(int(getattr(core, "frame_height", 224) or 224) * 0.22)
                    self._live_y = max(0, min(int(getattr(self, "MAP_H", 2048)) - 1, 256 + int(pdata["y"]) - top_crop))
                else:
                    self._live_y = int(pdata["y"])
                wram_ok = True
        except Exception:
            pass
        try:
            view = None if wram_ok else (core.get_memory_view(2) if hasattr(core, "get_memory_view") else None)
            if view is not None and getattr(view, "format", "B") != "B":
                view = view.cast("B")
            if view is not None and len(view) >= 0x0560 and "castlevania" in str(getattr(self, "_last_rom_path", "") or "").lower():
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
