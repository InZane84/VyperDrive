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
    ("left", BTN_LEFT, 0),
    ("jump_right", BTN_RIGHT, BTN_B),
    ("jump_left", BTN_LEFT, BTN_B),
    ("whip_right", BTN_RIGHT, BTN_Y),
    ("whip_left", BTN_LEFT, BTN_Y),
    ("stairs_up", BTN_UP | BTN_RIGHT, 0),
    ("stairs_down", BTN_DOWN | BTN_LEFT, 0),
]

def _grab_playfield_gray(core) -> Optional[np.ndarray]:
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
    return cv2.cvtColor(bgr[top:, :], cv2.COLOR_BGR2GRAY).astype(np.float32)

def _measure_2d_delta(g0: Optional[np.ndarray], g1: Optional[np.ndarray]) -> tuple[int, int, float]:
    if g0 is None or g1 is None or g0.shape != g1.shape:
        return (0, 0, 0.0)
    try:
        (sx, sy), resp = cv2.phaseCorrelate(g0, g1)
        dx, dy = int(round(-sx)), int(round(-sy))
        if abs(dx) > 180 or abs(dy) > 140 or resp < 0.08:
            return (0, 0, float(resp))
        return (dx, dy, float(resp))
    except Exception:
        return (0, 0, 0.0)

def _scout_worker(idx: int, core_so: str, rom_path: str, core_opts: dict, state_shm_name: str, max_state: int, res_shm_name: str, go_evt, done_evt, stop_evt) -> None:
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
        res_arr = np.ndarray((12,), dtype=np.int32, buffer=res_shm.buf)
        while not stop_evt.is_set():
            if not go_evt.wait(timeout=0.05):
                continue
            go_evt.clear()
            sz = int.from_bytes(state_shm.buf[:4], "little")
            burst_frames = int.from_bytes(state_shm.buf[4:8], "little") or 36
            x0 = int.from_bytes(state_shm.buf[8:12], "little", signed=True)
            y0 = int.from_bytes(state_shm.buf[12:16], "little", signed=True)
            if sz <= 0 or sz > max_state or not shadow.deserialize_state(bytes(state_shm.buf[16 : 16 + sz])):
                res_arr[0] = 0
                done_evt.set()
                continue
            shadow.step_frame()
            g0 = _grab_playfield_gray(shadow)
            act_idx = (idx + rng.randrange(len(MACRO_ACTIONS))) % len(MACRO_ACTIONS)
            _, hold_bits, tap_bits = MACRO_ACTIONS[act_idx]
            for f in range(burst_frames):
                bits = hold_bits | (tap_bits if (f % 14) in (2, 3) else 0)
                for b in range(16):
                    shadow.set_button(0, b, bool((bits >> b) & 1))
                shadow.step_frame()
            getattr(shadow, "audio_buffer", []).clear()
            g1 = _grab_playfield_gray(shadow)
            dx, dy, resp = _measure_2d_delta(g0, g1)
            if dx == 0 and dy == 0:
                dx = 16 if (hold_bits & BTN_RIGHT) else (-16 if (hold_bits & BTN_LEFT) else 0)
                dy = -12 if ((tap_bits & BTN_B) or (hold_bits & BTN_UP)) else (12 if (hold_bits & BTN_DOWN) else 0)
            x1, y1 = x0 + dx, y0 + dy
            out_raw = shadow.serialize_state(compress_level=0)
            out_sz = len(out_raw) if out_raw else 0
            slot_off = 16 + (idx + 1) * max_state
            if 0 < out_sz <= max_state and (slot_off + out_sz) <= len(state_shm.buf):
                state_shm.buf[slot_off : slot_off + out_sz] = out_raw
            else:
                out_sz = 0
            res_arr[0] = 1
            res_arr[1], res_arr[2], res_arr[3], res_arr[4] = 1, x0, y0, 0
            res_arr[5], res_arr[6], res_arr[7], res_arr[8] = 1, x1, y1, int(resp * 100)
            res_arr[9], res_arr[10] = act_idx, out_sz
            done_evt.set()
    finally:
        try:
            shadow.close()
        except Exception:
            pass
        w_so.unlink(missing_ok=True)
        shutil.rmtree(saves, ignore_errors=True)

class ScoutEngine:
    def __init__(self, workers: int = 4, max_state_bytes: int = 4194304) -> None:
        self.active = False
        self.mode_label = ""
        self.n = workers
        self.max_state = max_state_bytes
        self._state_shm: Optional[shared_memory.SharedMemory] = None
        self._res_shms: list[shared_memory.SharedMemory] = []
        self._res_arrays: list[np.ndarray] = []
        self._go_evts: list = []
        self._done_evts: list = []
        self._stop_evt = None
        self._procs: list[mp.Process] = []
        self._in_flight = False
        self.nodes: dict[tuple[int, int, int], dict] = {}
        self.edges: set[tuple[tuple[int, int, int], tuple[int, int, int]]] = set()
        self.frontier: list[tuple[bytes, int, int]] = []
        self.player_node: Optional[tuple[int, int, int]] = (1, 0, 0)
        self.graph_path: Optional[Path] = None
        self._live_x, self._live_y = 0, 0
        self._prev_gray: Optional[np.ndarray] = None

    @staticmethod
    def _quantize(stage: int, x: int, y: int) -> tuple[int, int, int]:
        return (stage, int(round(x / 16.0)), int(round(y / 16.0)))

    def start(self, core_path: Path, rom_path: Path, root_state: bytes, core_options: Optional[dict] = None, mode_label: str = "IDLE SCOUT", graph_path: Optional[Path] = None) -> bool:
        if not root_state or len(root_state) > self.max_state:
            return False
        self.stop()
        self.graph_path = graph_path
        if graph_path and graph_path.exists():
            self._load_graph(graph_path)
        ctx = mp.get_context("spawn")
        self._state_shm = shared_memory.SharedMemory(create=True, size=16 + (self.n + 1) * self.max_state)
        self._res_shms = [shared_memory.SharedMemory(create=True, size=48) for _ in range(self.n)]
        self._res_arrays = [np.ndarray((12,), dtype=np.int32, buffer=s.buf) for s in self._res_shms]
        self._go_evts = [ctx.Event() for _ in range(self.n)]
        self._done_evts = [ctx.Event() for _ in range(self.n)]
        self._stop_evt = ctx.Event()
        self._procs = [
            ctx.Process(target=_scout_worker, daemon=True, args=(i, str(core_path), str(rom_path), dict(core_options or {}), self._state_shm.name, self.max_state, self._res_shms[i].name, self._go_evts[i], self._done_evts[i], self._stop_evt))
            for i in range(self.n)
        ]
        for p in self._procs:
            p.start()
        k_start = self._quantize(1, self._live_x, self._live_y)
        self.nodes.setdefault(k_start, {"stage": 1, "gx": k_start[1], "gy": k_start[2], "kind": "path"})
        self.frontier = [(root_state, self._live_x, self._live_y)]
        self.active = True
        self.mode_label = mode_label
        self._in_flight = False
        return True

    def stop(self) -> None:
        if self.active and self.graph_path:
            self._save_graph(self.graph_path)
        self.active = False
        self.mode_label = ""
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

    def step(self) -> None:
        if not self.active or self._state_shm is None:
            return
        if self._in_flight and all(e.is_set() for e in self._done_evts):
            for e in self._done_evts:
                e.clear()
            self._in_flight = False
            for i in range(self.n):
                arr = self._res_arrays[i]
                if int(arr[0]) != 1:
                    continue
                x0, y0, x1, y1, resp = int(arr[2]), int(arr[3]), int(arr[6]), int(arr[7]), int(arr[8])
                k0, k1 = self._quantize(1, x0, y0), self._quantize(1, x1, y1)
                kind = "door" if resp < 12 else ("wall" if k0 == k1 else "path")
                is_new = k1 not in self.nodes
                self.nodes.setdefault(k0, {"stage": 1, "gx": k0[1], "gy": k0[2], "kind": "path"})
                self.nodes[k1] = {"stage": 1, "gx": k1[1], "gy": k1[2], "kind": kind}
                if k0 != k1:
                    self.edges.add((k0, k1))
                out_sz = int(arr[10])
                if (is_new or len(self.frontier) < 6) and 0 < out_sz <= self.max_state and len(self.frontier) < 48:
                    off = 16 + (i + 1) * self.max_state
                    self.frontier.append((bytes(self._state_shm.buf[off : off + out_sz]), x1, y1))
        if not self._in_flight and self.frontier:
            seed, sx, sy = self.frontier.pop() if len(self.frontier) > 1 else self.frontier[0]
            sz = len(seed)
            self._state_shm.buf[:4] = sz.to_bytes(4, "little")
            self._state_shm.buf[4:8] = (36).to_bytes(4, "little")
            self._state_shm.buf[8:12] = int(sx).to_bytes(4, "little", signed=True)
            self._state_shm.buf[12:16] = int(sy).to_bytes(4, "little", signed=True)
            self._state_shm.buf[16 : 16 + sz] = seed
            for e in self._go_evts:
                e.set()
            self._in_flight = True

    def update_live_player(self, core) -> None:
        g = _grab_playfield_gray(core)
        if g is not None and self._prev_gray is not None:
            dx, dy, _ = _measure_2d_delta(self._prev_gray, g)
            if dx != 0 or dy != 0:
                self._live_x += dx
                self._live_y += dy
                k = self._quantize(1, self._live_x, self._live_y)
                if self.player_node is not None and self.player_node != k:
                    self.edges.add((self.player_node, k))
                self.nodes.setdefault(k, {"stage": 1, "gx": k[1], "gy": k[2], "kind": "path"})
        self._prev_gray = g
        self.player_node = self._quantize(1, self._live_x, self._live_y)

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
