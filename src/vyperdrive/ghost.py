import json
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
class GhostTuneSettings:
    """Core-agnostic, persistent CV tuning parameters for Ghost Replay compositing."""

    CONFIG_PATH = Path.home() / ".config" / "vyperdrive" / "ghost.json"

    opacity: float = 0.65
    min_match_score: float = 0.66
    diff_thresh: int = 62
    hud_top_pct: float = 0.16
    max_sprite_area: int = 3600
    bubble_radius_px: int = 44
    median_denoise: bool = True

    def save(self) -> None:
        self.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "opacity": self.opacity,
            "min_match_score": self.min_match_score,
            "diff_thresh": self.diff_thresh,
            "hud_top_pct": self.hud_top_pct,
            "max_sprite_area": self.max_sprite_area,
            "bubble_radius_px": self.bubble_radius_px,
            "median_denoise": self.median_denoise,
        }
        self.CONFIG_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    @classmethod
    def load(cls) -> "GhostTuneSettings":
        cfg = cls()
        if not cfg.CONFIG_PATH.exists():
            return cfg
        try:
            data = json.loads(cfg.CONFIG_PATH.read_text(encoding="utf-8"))
            cfg.opacity = float(data.get("opacity", cfg.opacity))
            cfg.min_match_score = float(data.get("min_match_score", cfg.min_match_score))
            cfg.diff_thresh = int(data.get("diff_thresh", cfg.diff_thresh))
            cfg.hud_top_pct = float(data.get("hud_top_pct", cfg.hud_top_pct))
            cfg.max_sprite_area = int(data.get("max_sprite_area", cfg.max_sprite_area))
            cfg.bubble_radius_px = int(data.get("bubble_radius_px", cfg.bubble_radius_px))
            cfg.median_denoise = bool(data.get("median_denoise", cfg.median_denoise))
        except Exception:
            pass
        return cfg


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
    min_match_score: float = 0.66,
    max_sprite_area: int = 3600,
    bubble_radius_px: int = 44,
    median_denoise: bool = True,
) -> tuple[Optional[np.ndarray], int, int]:
    h, w, _ = live_bgr.shape
    play_h = h - hud_top
    if play_h < 48 or w < 64:
        return None, 0, 0

    l_sub_gray = cv2.cvtColor(live_bgr[hud_top:, :], cv2.COLOR_BGR2GRAY)
    g_sub_gray = cv2.cvtColor(ghost_bgr[hud_top:, :], cv2.COLOR_BGR2GRAY)
    if median_denoise:
        live_gray = cv2.medianBlur(l_sub_gray, 3)
        ghost_gray = cv2.medianBlur(g_sub_gray, 3)
    else:
        live_gray, ghost_gray = l_sub_gray, g_sub_gray

    tw = max(28, w // 4)
    th = max(22, play_h // 4)
    mid_y = max(6, (play_h - th) // 2)
    anchors = [
        (10, 6),
        (w - tw - 10, 6),
        (8, mid_y),
        (w - tw - 8, mid_y),
        (10, play_h - th - 6),
        (w - tw - 10, play_h - th - 6),
    ]

    votes: list[tuple[int, int, float]] = []
    for ax, ay in anchors:
        if ax < 0 or ay < 0 or ax + tw > w or ay + th > play_h:
            continue
        tpl = ghost_gray[ay : ay + th, ax : ax + tw]
        if float(tpl.std()) < 5.5:
            continue
        res = cv2.matchTemplate(live_gray, tpl, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if max_val >= min_match_score:
            votes.append((int(max_loc[0] - ax), int(max_loc[1] - ay), float(max_val)))

    if not votes:
        return None, 0, 0

    best_group: list[tuple[int, int, float]] = []
    for vx, vy, vs in votes:
        grp = [v for v in votes if abs(v[0] - vx) <= 3 and abs(v[1] - vy) <= 3]
        if (len(grp), sum(x[2] for x in grp)) > (len(best_group), sum(x[2] for x in best_group)):
            best_group = grp

    top_conf = max(v[2] for v in best_group)
    if len(best_group) < 2 and top_conf < min(0.96, min_match_score + 0.12):
        return None, 0, 0

    dx = int(round(sum(v[0] for v in best_group) / len(best_group)))
    dy = int(round(sum(v[1] for v in best_group) / len(best_group)))

    ly0 = max(hud_top, hud_top + dy)
    ly1 = min(h, h + dy)
    lx0 = max(0, dx)
    lx1 = min(w, w + dx)
    gy0, gy1 = ly0 - dy, ly1 - dy
    gx0, gx1 = lx0 - dx, lx1 - dx
    if ly1 - ly0 < 16 or lx1 - lx0 < 16:
        return None, dx, dy

    l_roi = cv2.medianBlur(live_bgr[ly0:ly1, lx0:lx1], 3) if median_denoise else live_bgr[ly0:ly1, lx0:lx1]
    g_roi = cv2.medianBlur(ghost_bgr[gy0:gy1, gx0:gx1], 3) if median_denoise else ghost_bgr[gy0:gy1, gx0:gx1]
    diff = cv2.absdiff(l_roi, g_roi)
    diff_sum = diff[:, :, 0].astype(np.uint16) + diff[:, :, 1].astype(np.uint16) + diff[:, :, 2].astype(np.uint16)
    raw_mask = (diff_sum > diff_thresh).astype(np.uint8) * 255

    # Stronger morphological opening strips thin parallax rock/wall outlines
    clean_sub = cv2.morphologyEx(raw_mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    clean_sub = cv2.dilate(clean_sub, np.ones((2, 2), np.uint8), iterations=1)

    num_labels, labels, stats, centroids = cv2.connectedComponentsWithStats(clean_sub, connectivity=8)
    sub_h, sub_w = clean_sub.shape
    max_dim = max(56, int(max_sprite_area ** 0.5 * 1.6))

    # Find primary ghost player sprite blob (largest valid sprite cluster near center)
    candidates: list[tuple[float, int, float, float]] = []
    for lbl in range(1, num_labels):
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
        bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        if 36 <= area <= max_sprite_area and bw <= max_dim and bh <= max_dim:
            cx, cy = float(centroids[lbl][0]), float(centroids[lbl][1])
            # Slight preference for blobs near screen center (where playable characters reside)
            dist_center = ((cx - sub_w * 0.5) ** 2 + (cy - sub_h * 0.5) ** 2) ** 0.5
            score = area - dist_center * 2.5
            candidates.append((score, lbl, cx, cy))

    if not candidates:
        return None, dx, dy

    candidates.sort(reverse=True)
    _, _, player_cx, player_cy = candidates[0]

    # Apply radial Visibility Bubble around the ghost player character
    yy, xx = np.ogrid[:sub_h, :sub_w]
    r2 = (xx - player_cx) ** 2 + (yy - player_cy) ** 2
    in_bubble = r2 <= (bubble_radius_px ** 2)

    sprite_sub = np.zeros_like(clean_sub, dtype=bool)
    for _, lbl, _, _ in candidates:
        sprite_sub |= (labels == lbl)
    sprite_sub &= in_bubble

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
    tune: Optional[GhostTuneSettings] = None,
) -> bytes:
    """Composites aligned ghost sprites onto live_buf using core-agnostic CV settings."""
    global _COMP_BUF
    if not live_buf or not ghost_buf or width <= 0 or height <= 0 or len(live_buf) != len(ghost_buf):
        return live_buf

    cfg = tune if tune is not None else GhostTuneSettings()
    eff_opacity = float(cfg.opacity) if tune is not None else float(opacity)
    hud_top = max(0, min(height // 2, int(round(height * cfg.hud_top_pct))))

    is_32 = pixel_format == 1
    stride = pitch // (4 if is_32 else 2)
    if stride < width or len(live_buf) < height * pitch:
        return live_buf

    if is_32:
        live_raw = np.frombuffer(live_buf, dtype=np.uint8).reshape((height, pitch))
        ghost_raw = np.frombuffer(ghost_buf, dtype=np.uint8).reshape((height, pitch))
        live_bgr = live_raw[:, : width * 4].reshape((height, width, 4))[:, :, :3]
        ghost_bgr = ghost_raw[:, : width * 4].reshape((height, width, 4))[:, :, :3]
    else:
        live_raw = np.frombuffer(live_buf, dtype=np.uint16).reshape((height, stride))
        ghost_raw = np.frombuffer(ghost_buf, dtype=np.uint16).reshape((height, stride))
        l16, g16 = live_raw[:, :width], ghost_raw[:, :width]
        live_bgr = np.empty((height, width, 3), dtype=np.uint8)
        ghost_bgr = np.empty((height, width, 3), dtype=np.uint8)
        if pixel_format == 0:
            live_bgr[:, :, 2] = ((l16 >> 10) & 0x1F) << 3
            live_bgr[:, :, 1] = ((l16 >> 5) & 0x1F) << 3
            live_bgr[:, :, 0] = (l16 & 0x1F) << 3
            ghost_bgr[:, :, 2] = ((g16 >> 10) & 0x1F) << 3
            ghost_bgr[:, :, 1] = ((g16 >> 5) & 0x1F) << 3
            ghost_bgr[:, :, 0] = (g16 & 0x1F) << 3
        else:
            live_bgr[:, :, 2] = ((l16 >> 11) & 0x1F) << 3
            live_bgr[:, :, 1] = ((l16 >> 5) & 0x3F) << 2
            live_bgr[:, :, 0] = (l16 & 0x1F) << 3
            ghost_bgr[:, :, 2] = ((g16 >> 11) & 0x1F) << 3
            ghost_bgr[:, :, 1] = ((g16 >> 5) & 0x3F) << 2
            ghost_bgr[:, :, 0] = (g16 & 0x1F) << 3

    mask, dx, dy = _cv2_align_and_mask(
        live_bgr,
        ghost_bgr,
        hud_top=hud_top,
        diff_thresh=int(cfg.diff_thresh),
        min_match_score=float(cfg.min_match_score),
        max_sprite_area=int(cfg.max_sprite_area),
        bubble_radius_px=int(cfg.bubble_radius_px),
        median_denoise=bool(cfg.median_denoise),
    )
    if mask is None:
        return live_buf

    changed_ratio = float(np.count_nonzero(mask)) / float(width * height)
    if changed_ratio < 0.0002 or changed_ratio > 0.25:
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

    hb = np.minimum(255.0, luma * 1.35 + 45.0)
    hg = np.minimum(255.0, luma * 1.15 + 30.0)
    hr = np.minimum(255.0, luma * 0.35)

    inv = 1.0 - eff_opacity
    out_bgr = l_sub.copy()
    out_bgr[:, :, 0][sub_mask] = l_sub[:, :, 0][sub_mask] * inv + hb[sub_mask] * eff_opacity
    out_bgr[:, :, 1][sub_mask] = l_sub[:, :, 1][sub_mask] * inv + hg[sub_mask] * eff_opacity
    out_bgr[:, :, 2][sub_mask] = l_sub[:, :, 2][sub_mask] * inv + hr[sub_mask] * eff_opacity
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
