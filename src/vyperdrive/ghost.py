import cv2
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
        reset_ghost_camera_tracking()
        reset_ghost_camera_tracking()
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

def reset_ghost_camera_tracking() -> None:
    pass

def _cv2_align_and_mask(
    live_bgr: np.ndarray,
    ghost_bgr: np.ndarray,
    hud_top: int,
    diff_thresh: int,
    min_match_score: float = 0.78,
) -> tuple[Optional[np.ndarray], int, int]:
    """
    Stage 1: 4-corner background landmark consensus checks if ghost camera overlaps live view.
    Stage 2: Connected-component blob filtering extracts ONLY compact character sprites.
    """
    h, w, _ = live_bgr.shape
    play_h = h - hud_top
    if play_h < 64 or w < 80:
        return None, 0, 0

    live_gray = cv2.cvtColor(live_bgr[hud_top:, :], cv2.COLOR_BGR2GRAY)
    ghost_gray = cv2.cvtColor(ghost_bgr[hud_top:, :], cv2.COLOR_BGR2GRAY)

    # Stage 1: Sample 4 background anchor patches (avoiding center sprite zone)
    tw = max(32, w // 5)
    th = max(28, play_h // 5)
    anchors = [
        (12, 8),
        (w - tw - 12, 8),
        (12, play_h - th - 8),
        (w - tw - 12, play_h - th - 8),
    ]

    votes: list[tuple[int, int, float]] = []
    for ax, ay in anchors:
        if ax < 0 or ay < 0 or ax + tw > w or ay + th > play_h:
            continue
        tpl = ghost_gray[ay : ay + th, ax : ax + tw]
        # Skip flat/solid black patches (zero texture)
        if float(tpl.std()) < 8.0:
            continue
        res = cv2.matchTemplate(live_gray, tpl, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if max_val >= min_match_score:
            votes.append((int(max_loc[0] - ax), int(max_loc[1] - ay), float(max_val)))

    # If fewer than 2 background landmarks are visible in live view, ghost is off-screen
    if len(votes) < 2:
        return None, 0, 0

    # Find consensus (dx, dy) where at least 2 landmarks agree within ±2px
    best_group: list[tuple[int, int, float]] = []
    for vx, vy, vs in votes:
        grp = [v for v in votes if abs(v[0] - vx) <= 2 and abs(v[1] - vy) <= 2]
        if len(grp) > len(best_group):
            best_group = grp

    if len(best_group) < 2:
        return None, 0, 0

    dx = int(round(sum(v[0] for v in best_group) / len(best_group)))
    dy = int(round(sum(v[1] for v in best_group) / len(best_group)))

    # Overlapping playfield region
    ly0 = max(hud_top, hud_top + dy)
    ly1 = min(h, h + dy)
    lx0 = max(0, dx)
    lx1 = min(w, w + dx)
    gy0, gy1 = ly0 - dy, ly1 - dy
    gx0, gx1 = lx0 - dx, lx1 - dx
    if ly1 - ly0 < 20 or lx1 - lx0 < 20:
        return None, dx, dy

    # Stage 2: Difference key + connected-component sprite blob filtering
    diff = cv2.absdiff(live_bgr[ly0:ly1, lx0:lx1], ghost_bgr[gy0:gy1, gx0:gx1])
    diff_sum = diff[:, :, 0].astype(np.uint16) + diff[:, :, 1].astype(np.uint16) + diff[:, :, 2].astype(np.uint16)
    raw_mask = (diff_sum > diff_thresh).astype(np.uint8) * 255

    clean_sub = cv2.morphologyEx(raw_mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    clean_sub = cv2.dilate(clean_sub, np.ones((2, 2), np.uint8), iterations=1)

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(clean_sub, connectivity=8)
    sprite_sub = np.zeros_like(clean_sub, dtype=bool)
    for lbl in range(1, num_labels):
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
        bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        # Keep only character/projectile-sized blobs; reject 1px noise and wide background strips
        if 24 <= area <= 3200 and bw <= 96 and bh <= 96:
            sprite_sub |= (labels == lbl)

    if not np.any(sprite_sub):
        return None, dx, dy

    full_mask = np.zeros((h, w), dtype=bool)
    full_mask[ly0:ly1, lx0:lx1] = sprite_sub
    return full_mask, dx, dy


def composite_ghost_frame(
    live_buf: bytes,
    ghost_buf: bytes,
    width: int,
    height: int,
    pitch: int,
    pixel_format: int,
    opacity: float = 0.65,
) -> bytes:
    """Composites aligned ghost sprites onto live_buf as a translucent cyan hologram."""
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
        live_bgr = live_raw[:, : width * 4].reshape((height, width, 4))[:, :, :3]
        ghost_bgr = ghost_raw[:, : width * 4].reshape((height, width, 4))[:, :, :3]
        diff_thresh = 72
    else:
        live_raw = np.frombuffer(live_buf, dtype=np.uint16).reshape((height, stride))
        ghost_raw = np.frombuffer(ghost_buf, dtype=np.uint16).reshape((height, stride))
        l16, g16 = live_raw[:, :width], ghost_raw[:, :width]
        live_bgr = np.empty((height, width, 3), dtype=np.uint8)
        ghost_bgr = np.empty((height, width, 3), dtype=np.uint8)
        if pixel_format == 0:  # 0RGB1555
            live_bgr[:, :, 2] = ((l16 >> 10) & 0x1F) << 3
            live_bgr[:, :, 1] = ((l16 >> 5) & 0x1F) << 3
            live_bgr[:, :, 0] = (l16 & 0x1F) << 3
            ghost_bgr[:, :, 2] = ((g16 >> 10) & 0x1F) << 3
            ghost_bgr[:, :, 1] = ((g16 >> 5) & 0x1F) << 3
            ghost_bgr[:, :, 0] = (g16 & 0x1F) << 3
        else:  # RGB565
            live_bgr[:, :, 2] = ((l16 >> 11) & 0x1F) << 3
            live_bgr[:, :, 1] = ((l16 >> 5) & 0x3F) << 2
            live_bgr[:, :, 0] = (l16 & 0x1F) << 3
            ghost_bgr[:, :, 2] = ((g16 >> 11) & 0x1F) << 3
            ghost_bgr[:, :, 1] = ((g16 >> 5) & 0x3F) << 2
            ghost_bgr[:, :, 0] = (g16 & 0x1F) << 3
        diff_thresh = 84

    mask, dx, dy = _cv2_align_and_mask(live_bgr, ghost_bgr, hud_top=hud_top, diff_thresh=diff_thresh)
    if mask is None:
        return live_buf

    changed_ratio = float(np.count_nonzero(mask)) / float(width * height)
    if changed_ratio < 0.0003 or changed_ratio > 0.22:
        return live_buf

    ly0, ly1 = max(hud_top, hud_top + dy), min(height, height + dy)
    lx0, lx1 = max(0, dx), min(width, width + dx)
    gy0, gy1 = ly0 - dy, ly1 - dy
    gx0, gx1 = lx0 - dx, lx1 - dx
    sub_mask = mask[ly0:ly1, lx0:lx1]
    if not np.any(sub_mask):
        return live_buf

    g_sub = ghost_bgr[gy0:gy1, gx0:gx1].astype(np.float32)
    l_sub = live_bgr[ly0:ly1, lx0:lx1].astype(np.float32)
    luma = 0.114 * g_sub[:, :, 0] + 0.587 * g_sub[:, :, 1] + 0.299 * g_sub[:, :, 2]

    # Bright cyan-white hologram tint
    hb = np.minimum(255.0, luma * 1.35 + 45.0)
    hg = np.minimum(255.0, luma * 1.15 + 30.0)
    hr = np.minimum(255.0, luma * 0.35)

    inv = 1.0 - opacity
    out_bgr = l_sub.copy()
    out_bgr[:, :, 0][sub_mask] = l_sub[:, :, 0][sub_mask] * inv + hb[sub_mask] * opacity
    out_bgr[:, :, 1][sub_mask] = l_sub[:, :, 1][sub_mask] * inv + hg[sub_mask] * opacity
    out_bgr[:, :, 2][sub_mask] = l_sub[:, :, 2][sub_mask] * inv + hr[sub_mask] * opacity
    out_u8 = np.clip(out_bgr, 0, 255).astype(np.uint8)

    if is_32:
        if _COMP_BUF is None or _COMP_BUF.shape != (height, pitch):
            _COMP_BUF = np.empty((height, pitch), dtype=np.uint8)
        _COMP_BUF[:] = live_raw
        _COMP_BUF[ly0:ly1, lx0 * 4 : lx1 * 4].reshape((ly1 - ly0, lx1 - lx0, 4))[:, :, :3] = out_u8
        return _COMP_BUF.tobytes()

    if _COMP_BUF is None or _COMP_BUF.shape != (height, stride):
        _COMP_BUF = np.empty((height, stride), dtype=np.uint16)
    _COMP_BUF[:] = live_raw
    r_c = out_u8[:, :, 2].astype(np.uint16)
    g_c = out_u8[:, :, 1].astype(np.uint16)
    b_c = out_u8[:, :, 0].astype(np.uint16)
    if pixel_format == 0:
        _COMP_BUF[ly0:ly1, lx0:lx1] = ((r_c >> 3) << 10) | ((g_c >> 3) << 5) | (b_c >> 3)
    else:
        _COMP_BUF[ly0:ly1, lx0:lx1] = ((r_c >> 3) << 11) | ((g_c >> 2) << 5) | (b_c >> 3)
    return _COMP_BUF.tobytes()
