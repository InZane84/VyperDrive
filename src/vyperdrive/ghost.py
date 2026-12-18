import numpy as np
import gzip
import os
import pickle
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .libretro_core import LibretroCore


@dataclass
class GhostRecording:
    core_name: str
    rom_name: str
    initial_state: bytes
    frames: list[tuple[int, int]] = field(default_factory=list)


class GhostRecorder:
    def __init__(self) -> None:
        self.recording: bool = False
        self.current: Optional[GhostRecording] = None
        self.last_completed: Optional[GhostRecording] = None

    def start(self, core_name: str, rom_name: str, state_bytes: bytes) -> None:
        self.current = GhostRecording(
            core_name=core_name,
            rom_name=rom_name,
            initial_state=state_bytes,
            frames=[],
        )
        self.recording = True
        print(f"[GHOST] Recording started ({len(state_bytes)}B initial state)")

    def record_frame(self, p1_bits: int, p2_bits: int = 0) -> None:
        if self.recording and self.current is not None:
            self.current.frames.append((int(p1_bits) & 0xFFFF, int(p2_bits) & 0xFFFF))

    def stop(self) -> Optional[GhostRecording]:
        if not self.recording or self.current is None:
            return None
        self.recording = False
        if self.current.frames:
            self.last_completed = self.current
            print(f"[GHOST] Recording stopped ({len(self.current.frames)} frames captured)")
        self.current = None
        return self.last_completed

    def save_to_disk(self, path: Path) -> None:
        if self.last_completed is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(path, "wb") as f:
            pickle.dump(self.last_completed, f)
        print(f"[GHOST] Saved ghost run -> {path}")

    def load_from_disk(self, path: Path) -> Optional[GhostRecording]:
        if not path.exists():
            return None
        with gzip.open(path, "rb") as f:
            self.last_completed = pickle.load(f)
        print(f"[GHOST] Loaded ghost run ({len(self.last_completed.frames)} frames) <- {path}")
        return self.last_completed


class GhostPlayer:
    """Runs an isolated shadow LibretroCore instance in lockstep with a GhostRecording."""

    def __init__(self) -> None:
        self.core: Optional[LibretroCore] = None
        self.temp_so: Optional[Path] = None
        self.recording: Optional[GhostRecording] = None
        self.cursor: int = 0
        self.active: bool = False

    def start(
        self,
        core_path: str,
        rom_path: Path,
        recording: GhostRecording,
        core_options: Optional[dict[str, str]] = None,
    ) -> bool:
        self.stop()
        if not recording.frames or not recording.initial_state:
            return False

        src_so = Path(core_path).resolve()
        if not src_so.is_file():
            return False

        tmp_dir = Path(tempfile.gettempdir()) / "vyperdrive_ghost"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        ghost_so = tmp_dir / f"ghost_{os.getpid()}_{src_so.name}"
        shutil.copyfile(src_so, ghost_so)
        self.temp_so = ghost_so

        ghost_saves = tmp_dir / "saves"
        ghost_saves.mkdir(parents=True, exist_ok=True)

        shadow = LibretroCore(str(ghost_so), save_dir=ghost_saves)
        if core_options:
            for k, v in core_options.items():
                shadow.set_core_option(k, v)
        shadow.load_rom(rom_path)
        if not shadow.deserialize_state(recording.initial_state):
            shadow.close()
            self._cleanup_so()
            print("[GHOST] Failed to unserialize initial state in shadow core.")
            return False

        self.core = shadow
        self.recording = recording
        self.cursor = 0
        self.active = True
        print(f"[GHOST] Shadow playback started ({len(recording.frames)} frames @ {shadow.frame_width}x{shadow.frame_height})")
        return True

    def step(self) -> bool:
        if not self.active or self.core is None or self.recording is None:
            return False
        if self.cursor >= len(self.recording.frames):
            self.active = False
            print("[GHOST] Shadow playback finished.")
            return False

        p1_bits, p2_bits = self.recording.frames[self.cursor]
        for btn in range(16):
            self.core.set_button(0, btn, pressed=bool(p1_bits & (1 << btn)))
            self.core.set_button(1, btn, pressed=bool(p2_bits & (1 << btn)))

        self.core.step_frame()
        self.cursor += 1
        return True

    def stop(self) -> None:
        self.active = False
        self.cursor = 0
        self.recording = None
        if self.core is not None:
            try:
                self.core.close()
            except Exception:
                pass
            self.core = None
        self._cleanup_so()

    def _cleanup_so(self) -> None:
        if self.temp_so is not None:
            try:
                self.temp_so.unlink(missing_ok=True)
            except Exception:
                pass
            self.temp_so = None


_COMP_BUF: Optional[np.ndarray] = None


def _compute_parallax_diff_mask(
    live_r: np.ndarray,
    live_g: np.ndarray,
    live_b: np.ndarray,
    ghost_r: np.ndarray,
    ghost_g: np.ndarray,
    ghost_b: np.ndarray,
    hud_top: int,
    ch_thresh: int,
) -> tuple[np.ndarray, int, int]:
    h, w = live_r.shape
    l_luma = (live_r * 77 + live_g * 150 + live_b * 29) >> 8
    g_luma = (ghost_r * 77 + ghost_g * 150 + ghost_b * 29) >> 8

    l_sub = l_luma[hud_top::4, ::4]
    g_sub = g_luma[hud_top::4, ::4]
    sh, sw = l_sub.shape
    sx_max = min(32, int(sw * 0.55))
    sy_max = min(14, int(sh * 0.45))

    best_dx, best_dy = 0, 0
    best_err = 1e9
    for dy in range(-sy_max, sy_max + 1, 2):
        ly0, ly1 = max(0, dy), min(sh, sh + dy)
        gy0, gy1 = max(0, -dy), min(sh, sh - dy)
        if ly1 - ly0 < 6:
            continue
        for dx in range(-sx_max, sx_max + 1, 2):
            lx0, lx1 = max(0, dx), min(sw, sw + dx)
            gx0, gx1 = max(0, -dx), min(sw, sw - dx)
            if lx1 - lx0 < 8:
                continue
            err = float(np.mean(np.abs(l_sub[ly0:ly1, lx0:lx1] - g_sub[gy0:gy1, gx0:gx1])))
            if err < best_err:
                best_err = err
                best_dx, best_dy = dx, dy

    for dy in range(max(-sy_max, best_dy - 1), min(sy_max, best_dy + 1) + 1):
        ly0, ly1 = max(0, dy), min(sh, sh + dy)
        gy0, gy1 = max(0, -dy), min(sh, sh - dy)
        if ly1 - ly0 < 6:
            continue
        for dx in range(max(-sx_max, best_dx - 1), min(sx_max, best_dx + 1) + 1):
            lx0, lx1 = max(0, dx), min(sw, sw + dx)
            gx0, gx1 = max(0, -dx), min(sw, sw - dx)
            if lx1 - lx0 < 8:
                continue
            err = float(np.mean(np.abs(l_sub[ly0:ly1, lx0:lx1] - g_sub[gy0:gy1, gx0:gx1])))
            if err < best_err:
                best_err = err
                best_dx, best_dy = dx, dy

    px_dx, px_dy = best_dx * 4, best_dy * 4
    fine_best = 1e9
    f_dx, f_dy = px_dx, px_dy
    for dy in range(px_dy - 3, px_dy + 4):
        ly0, ly1 = max(hud_top, hud_top + dy), min(h, h + dy)
        gy0, gy1 = ly0 - dy, ly1 - dy
        if ly1 <= ly0:
            continue
        for dx in range(px_dx - 3, px_dx + 4):
            lx0, lx1 = max(0, dx), min(w, w + dx)
            gx0, gx1 = lx0 - dx, lx1 - dx
            if lx1 <= lx0:
                continue
            err = float(np.mean(np.abs(l_luma[ly0:ly1:2, lx0:lx1:2] - g_luma[gy0:gy1:2, gx0:gx1:2])))
            if err < fine_best:
                fine_best = err
                f_dx, f_dy = dx, dy

    mask = np.zeros((h, w), dtype=bool)
    ly0, ly1 = max(hud_top, hud_top + f_dy), min(h, h + f_dy)
    lx0, lx1 = max(0, f_dx), min(w, w + f_dx)
    gy0, gy1 = ly0 - f_dy, ly1 - f_dy
    gx0, gx1 = lx0 - f_dx, lx1 - f_dx
    if ly1 <= ly0 or lx1 <= lx0:
        return mask, f_dx, f_dy

    sub_h, sub_w = ly1 - ly0, lx1 - lx0
    gr_sub = ghost_r[gy0:gy1, gx0:gx1]
    gg_sub = ghost_g[gy0:gy1, gx0:gx1]
    gb_sub = ghost_b[gy0:gy1, gx0:gx1]
    min_diff = np.full((sub_h, sub_w), 9999, dtype=np.int16)

    cand_shifts = {
        (f_dx, f_dy), (f_dx - 1, f_dy), (f_dx + 1, f_dy),
        (f_dx - 2, f_dy), (f_dx + 2, f_dy), (f_dx, f_dy - 1), (f_dx, f_dy + 1),
        (f_dx // 2, f_dy // 2), (f_dx // 2 - 1, f_dy // 2), (f_dx // 2 + 1, f_dy // 2),
        (f_dx // 4, f_dy // 4), (0, 0),
    }

    for cdx, cdy in cand_shifts:
        t_y0, t_x0 = gy0 + cdy, gx0 + cdx
        clip_top = max(0, hud_top - t_y0)
        clip_bot = max(0, (t_y0 + sub_h) - h)
        clip_left = max(0, -t_x0)
        clip_right = max(0, (t_x0 + sub_w) - w)
        sy0, sy1 = clip_top, sub_h - clip_bot
        sx0, sx1 = clip_left, sub_w - clip_right
        if sy1 <= sy0 or sx1 <= sx0:
            continue
        ry0, ry1 = t_y0 + sy0, t_y0 + sy1
        rx0, rx1 = t_x0 + sx0, t_x0 + sx1
        d = (
            np.abs(live_r[ry0:ry1, rx0:rx1] - gr_sub[sy0:sy1, sx0:sx1])
            + np.abs(live_g[ry0:ry1, rx0:rx1] - gg_sub[sy0:sy1, sx0:sx1])
            + np.abs(live_b[ry0:ry1, rx0:rx1] - gb_sub[sy0:sy1, sx0:sx1])
        )
        np.minimum(min_diff[sy0:sy1, sx0:sx1], d, out=min_diff[sy0:sy1, sx0:sx1])

    border_pad = 12
    sub_mask = min_diff > ch_thresh
    if lx0 < border_pad:
        sub_mask[:, : border_pad - lx0] = False
    if lx1 > w - border_pad:
        sub_mask[:, sub_w - (lx1 - (w - border_pad)) :] = False

    if sub_h >= 3 and sub_w >= 3:
        m = sub_mask.astype(np.uint8)
        n3 = (
            m[:-2, :-2] + m[:-2, 1:-1] + m[:-2, 2:]
            + m[1:-1, :-2] + m[1:-1, 1:-1] + m[1:-1, 2:]
            + m[2:, :-2] + m[2:, 1:-1] + m[2:, 2:]
        )
        eroded = np.zeros_like(sub_mask)
        eroded[1:-1, 1:-1] = sub_mask[1:-1, 1:-1] & (n3 >= 6)
        e = eroded.astype(np.uint8)
        d3 = (
            e[:-2, :-2] + e[:-2, 1:-1] + e[:-2, 2:]
            + e[1:-1, :-2] + e[1:-1, 1:-1] + e[1:-1, 2:]
            + e[2:, :-2] + e[2:, 1:-1] + e[2:, 2:]
        )
        cleaned = np.zeros_like(sub_mask)
        cleaned[1:-1, 1:-1] = d3 >= 1
        sub_mask = cleaned

    mask[ly0:ly1, lx0:lx1] = sub_mask
    return mask, f_dx, f_dy


def composite_ghost_frame(
    live_buf: bytes,
    ghost_buf: bytes,
    width: int,
    height: int,
    pitch: int,
    pixel_format: int,
    opacity: float = 0.62,
) -> bytes:
    global _COMP_BUF
    if not live_buf or not ghost_buf or width <= 0 or height <= 0 or len(live_buf) != len(ghost_buf):
        return live_buf

    hud_top = min(44, height // 5)
    is_32 = pixel_format == 1
    stride = pitch // (4 if is_32 else 2)
    if stride < width or len(live_buf) < height * pitch:
        return live_buf

    if is_32:
        live_raw = np.frombuffer(live_buf, dtype=np.uint8).reshape((height, pitch))
        ghost_raw = np.frombuffer(ghost_buf, dtype=np.uint8).reshape((height, pitch))
        l_img = live_raw[:, : width * 4].reshape((height, width, 4))
        g_img = ghost_raw[:, : width * 4].reshape((height, width, 4))
        lb, lg, lr = l_img[:, :, 0].astype(np.int16), l_img[:, :, 1].astype(np.int16), l_img[:, :, 2].astype(np.int16)
        gb, gg, gr = g_img[:, :, 0].astype(np.int16), g_img[:, :, 1].astype(np.int16), g_img[:, :, 2].astype(np.int16)
        thresh, max_c, lum_shift = 64, 255, 0
    else:
        live_raw = np.frombuffer(live_buf, dtype=np.uint16).reshape((height, stride))
        ghost_raw = np.frombuffer(ghost_buf, dtype=np.uint16).reshape((height, stride))
        l16, g16 = live_raw[:, :width], ghost_raw[:, :width]
        s_r, s_g = (10, 5) if pixel_format == 0 else (11, 6)
        lr, lg, lb = ((l16 >> s_r) & 0x1F).astype(np.int16), ((l16 >> s_g) & 0x1F).astype(np.int16), (l16 & 0x1F).astype(np.int16)
        gr, gg, gb = ((g16 >> s_r) & 0x1F).astype(np.int16), ((g16 >> s_g) & 0x1F).astype(np.int16), (g16 & 0x1F).astype(np.int16)
        thresh, max_c, lum_shift = 9, 31, 0

    mask, f_dx, f_dy = _compute_parallax_diff_mask(lr, lg, lb, gr, gg, gb, hud_top=hud_top, ch_thresh=thresh)
    changed_ratio = float(np.count_nonzero(mask)) / float(width * height)
    if changed_ratio < 0.0002 or changed_ratio > 0.22:
        return live_buf

    ly0, ly1 = max(hud_top, hud_top + f_dy), min(height, height + f_dy)
    lx0, lx1 = max(0, f_dx), min(width, width + f_dx)
    gy0, gy1 = ly0 - f_dy, ly1 - f_dy
    gx0, gx1 = lx0 - f_dx, lx1 - f_dx
    sub_mask = mask[ly0:ly1, lx0:lx1]
    if not np.any(sub_mask):
        return live_buf

    g_luma = (gr[gy0:gy1, gx0:gx1] * 77 + gg[gy0:gy1, gx0:gx1] * 150 + gb[gy0:gy1, gx0:gx1] * 29) >> 8
    hr = np.minimum(max_c, (g_luma * 28) >> 6)
    hg = np.minimum(max_c, (g_luma * 105) >> 6)
    hb = np.minimum(max_c, (g_luma * 125) >> 6)
    inv = 1.0 - opacity

    if is_32:
        if _COMP_BUF is None or _COMP_BUF.shape != (height, pitch):
            _COMP_BUF = np.empty((height, pitch), dtype=np.uint8)
        _COMP_BUF[:] = live_raw
        out = _COMP_BUF[:, : width * 4].reshape((height, width, 4))[ly0:ly1, lx0:lx1]
        out[:, :, 0][sub_mask] = (lb[ly0:ly1, lx0:lx1][sub_mask] * inv + hb[sub_mask] * opacity).astype(np.uint8)
        out[:, :, 1][sub_mask] = (lg[ly0:ly1, lx0:lx1][sub_mask] * inv + hg[sub_mask] * opacity).astype(np.uint8)
        out[:, :, 2][sub_mask] = (lr[ly0:ly1, lx0:lx1][sub_mask] * inv + hr[sub_mask] * opacity).astype(np.uint8)
        return _COMP_BUF.tobytes()

    if _COMP_BUF is None or _COMP_BUF.shape != (height, stride):
        _COMP_BUF = np.empty((height, stride), dtype=np.uint16)
    _COMP_BUF[:] = live_raw
    out_v = _COMP_BUF[:, :width][ly0:ly1, lx0:lx1]
    nr = (lr[ly0:ly1, lx0:lx1][sub_mask] * inv + hr[sub_mask] * opacity).astype(np.uint16)
    ng = (lg[ly0:ly1, lx0:lx1][sub_mask] * inv + hg[sub_mask] * opacity).astype(np.uint16)
    nb = (lb[ly0:ly1, lx0:lx1][sub_mask] * inv + hb[sub_mask] * opacity).astype(np.uint16)
    out_v[sub_mask] = ((nr << 10) | (ng << 5) | nb) if pixel_format == 0 else ((nr << 11) | (ng << 6) | nb)
    return _COMP_BUF.tobytes()
