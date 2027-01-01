from vyperdrive.paths import config_dir as _vd_cfg_dir, data_dir as _vd_data_dir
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

from .core_loader import load_emulation_core
from .libretro_core import LibretroCore
from .vyper_native_core import VyperNativeCore



@dataclass
class GhostTuneSettings:
    """Core-agnostic, persistent CV tuning parameters for Ghost Replay compositing."""

    CONFIG_PATH = _vd_cfg_dir() / "ghost.json"

    opacity: float = 0.65
    min_match_score: float = 0.66
    diff_thresh: int = 62
    hud_top_pct: float = 0.16
    max_sprite_area: int = 3600
    bubble_radius_px: int = 44
    median_denoise: bool = True
    sprite_lock_mode: bool = False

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
            "sprite_lock_mode": self.sprite_lock_mode,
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
            cfg.sprite_lock_mode = bool(data.get("sprite_lock_mode", cfg.sprite_lock_mode))
        except Exception:
            pass
        return cfg


@dataclass
class GhostRecording:
    core_name: str
    rom_name: str
    initial_state: bytes
    frames: list[tuple[int, int]] = field(default_factory=list)
    sprite_lock: bool = False
    cam_offsets: list[tuple[int, int]] = field(default_factory=list)


def _buf_to_bgr(buf: bytes, width: int, height: int, pitch: int, pixel_format: int) -> Optional[np.ndarray]:
    if not buf or width <= 0 or height <= 0:
        return None
    is_32 = pixel_format == 1
    stride = pitch // (4 if is_32 else 2)
    if stride < width or len(buf) < height * pitch:
        return None
    if is_32:
        raw = np.frombuffer(buf, dtype=np.uint8).reshape((height, pitch))
        return raw[:, : width * 4].reshape((height, width, 4))[:, :, :3]
    raw = np.frombuffer(buf, dtype=np.uint16).reshape((height, stride))
    p16 = raw[:, :width]
    bgr = np.empty((height, width, 3), dtype=np.uint8)
    if pixel_format == 0:
        bgr[:, :, 2] = ((p16 >> 10) & 0x1F) << 3
        bgr[:, :, 1] = ((p16 >> 5) & 0x1F) << 3
        bgr[:, :, 0] = (p16 & 0x1F) << 3
    else:
        bgr[:, :, 2] = ((p16 >> 11) & 0x1F) << 3
        bgr[:, :, 1] = ((p16 >> 5) & 0x3F) << 2
        bgr[:, :, 0] = (p16 & 0x1F) << 3
    return bgr


class _CameraScrollTracker:
    """Tracks cumulative world-space camera scroll (dx, dy) via rigid background tile matching."""

    def __init__(self) -> None:
        self.prev_gray: Optional[np.ndarray] = None
        self.cam_x: int = 0
        self.cam_y: int = 0

    def reset(self) -> None:
        self.prev_gray = None
        self.cam_x = 0
        self.cam_y = 0

    def update(self, bgr: Optional[np.ndarray], hud_top_pct: float = 0.16) -> tuple[int, int]:
        if bgr is None:
            return self.cam_x, self.cam_y
        h, w, _ = bgr.shape
        hud_top = max(0, min(h // 2, int(round(h * hud_top_pct))))
        hud_bot = (h - 18) if w <= 180 else h
        sub = bgr[hud_top:hud_bot, :]
        sh, sw = sub.shape[:2]
        if sh < 48 or sw < 64:
            return self.cam_x, self.cam_y
        gray = cv2.cvtColor(sub, cv2.COLOR_BGR2GRAY)
        if self.prev_gray is not None and self.prev_gray.shape == gray.shape:
            margin = 10 if sw <= 180 else 16
            tw = max(24, sw // 4)
            th = max(20, sh // 4)
            # Sample top-left, top-right, bottom-left, bottom-right background blocks (avoiding center player sprite)
            boxes = [
                (margin, margin),
                (sw - tw - margin, margin),
                (margin, sh - th - margin),
                (sw - tw - margin, sh - th - margin),
            ]
            votes: list[tuple[int, int, float]] = []
            for bx, by in boxes:
                if bx < margin or by < margin or bx + tw > sw - margin or by + th > sh - margin:
                    continue
                tpl = gray[by : by + th, bx : bx + tw]
                if float(tpl.std()) < (2.5 if sw <= 180 else 6.0):
                    continue
                search = self.prev_gray[by - margin : by + th + margin, bx - margin : bx + tw + margin]
                res = cv2.matchTemplate(search, tpl, cv2.TM_CCOEFF_NORMED)
                _, max_val, _, max_loc = cv2.minMaxLoc(res)
                if max_val >= 0.72:
                    # Location in prev_gray where current block lived -> positive = camera moved right/down
                    dx = int(max_loc[0] - margin)
                    dy = int(max_loc[1] - margin)
                    votes.append((dx, dy, float(max_val)))
            if votes:
                best_grp: list[tuple[int, int, float]] = []
                for vx, vy, vs in votes:
                    grp = [v for v in votes if abs(v[0] - vx) <= 1 and abs(v[1] - vy) <= 1]
                    if (len(grp), sum(x[2] for x in grp)) > (len(best_grp), sum(x[2] for x in best_grp)):
                        best_grp = grp
                step_x = int(round(sum(v[0] for v in best_grp) / len(best_grp)))
                step_y = int(round(sum(v[1] for v in best_grp) / len(best_grp)))
                self.cam_x += step_x
                self.cam_y += step_y
        self.prev_gray = gray
        return self.cam_x, self.cam_y

class GhostRecorder:
    def __init__(self) -> None:
        self.recording: bool = False
        self.current: Optional[GhostRecording] = None
        self.last_completed: Optional[GhostRecording] = None
        self._cam_tracker = _CameraScrollTracker()

    def start(self, core_name: str, rom_name: str, state_bytes: bytes, sprite_lock: bool = False) -> None:
        self.current = GhostRecording(
            core_name=core_name,
            rom_name=rom_name,
            initial_state=state_bytes,
            frames=[],
            sprite_lock=sprite_lock,
            cam_offsets=[],
        )
        self._cam_tracker.reset()
        self.recording = True
        print(f"[GHOST] Recording started ({len(state_bytes)}B initial state)")

    def record_frame(
        self,
        p1_bits: int,
        p2_bits: int = 0,
        frame_buf: Optional[bytes] = None,
        width: int = 0,
        height: int = 0,
        pitch: int = 0,
        pixel_format: int = 1,
        hud_top_pct: float = 0.16,
    ) -> None:
        if self.recording and self.current is not None:
            self.current.frames.append((int(p1_bits) & 0xFFFF, int(p2_bits) & 0xFFFF))
            bgr = _buf_to_bgr(frame_buf, width, height, pitch, pixel_format) if frame_buf else None
            cx, cy = self._cam_tracker.update(bgr, hud_top_pct=hud_top_pct)
            self.current.cam_offsets.append((cx, cy))

    def stop(self) -> Optional[GhostRecording]:
        if not self.recording or self.current is None:
            return None
        self.recording = False
        if self.current.frames:
            self.last_completed = self.current
            end_cam = self.current.cam_offsets[-1] if self.current.cam_offsets else (0, 0)
            print(f"[GHOST] Recording stopped ({len(self.current.frames)} frames, end_cam={end_cam})")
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
    """Runs isolated shadow LibretroCore instances in lockstep with a GhostRecording."""

    def __init__(self) -> None:
        self.core: Optional[LibretroCore | VyperNativeCore] = None
        self.bg_core: Optional[LibretroCore | VyperNativeCore] = None
        self.temp_so: Optional[Path] = None
        self.bg_temp_so: Optional[Path] = None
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

        shadow = load_emulation_core(str(ghost_so), save_dir=ghost_saves)
        if core_options:
            for k, v in core_options.items():
                shadow.set_core_option(k, v)
        def _apply_sprite_lock_opts() -> int:
            if not recording.sprite_lock:
                return 0
            disabled_layers = 0
            for opt_k in list(shadow.core_options.keys()):
                lbl = str(getattr(shadow, "option_labels", {}).get(opt_k, opt_k)).lower()
                low = f"{opt_k.lower()} {lbl}"
                if any(kw in low for kw in ("layer", "background", "bg_", "bg1", "bg2", "bg3", "bg4", "bga", "bgb", "win")) and "sprite" not in low and "obj" not in low:
                    raw_choices = [str(c) for c in shadow.option_choices.get(opt_k, ["disabled", "enabled"])]
                    is_negative = any(neg in low for neg in ("hide", "disable", "skip", "off"))
                    targets = ("enabled", "true", "on", "yes") if is_negative else ("disabled", "false", "off", "no", "none")
                    target_val = next((c for c in raw_choices if c.lower() in targets), None)
                    if target_val is not None:
                        disabled_layers += 1
                        if shadow.core_options.get(opt_k) != target_val:
                            shadow.set_core_option(opt_k, target_val)
                            print(f"[GHOST SPRITE LOCK] Set shadow option {opt_k} ({lbl}) -> {target_val}")
            return disabled_layers

        _apply_sprite_lock_opts()
        shadow.load_rom(rom_path)
        if recording.sprite_lock and _apply_sprite_lock_opts() == 0:
            recording.sprite_lock = False
            print("[GHOST SPRITE LOCK] Core exposes no BG layer options; falling back to CV mode.")
        if not shadow.deserialize_state(recording.initial_state):
            shadow.close()
            self._cleanup_so()
            print("[GHOST] Failed to unserialize initial state in shadow core.")
            return False

        if recording.sprite_lock and "pyboy" not in recording.core_name.lower():
            bg_so = tmp_dir / f"ghost_bg_{os.getpid()}_{src_so.name}"
            shutil.copyfile(src_so, bg_so)
            self.bg_temp_so = bg_so
            bg_shadow = load_emulation_core(str(bg_so), save_dir=ghost_saves)
            if core_options:
                for k, v in core_options.items():
                    bg_shadow.set_core_option(k, v)

            def _apply_bg1_only_opts() -> None:
                for opt_k in list(bg_shadow.core_options.keys()):
                    lbl = str(getattr(bg_shadow, "option_labels", {}).get(opt_k, opt_k)).lower()
                    low = f"{opt_k.lower()} {lbl}"
                    raw_choices = [str(c) for c in bg_shadow.option_choices.get(opt_k, ["disabled", "enabled"])]
                    is_neg = any(neg in low for neg in ("hide", "disable", "skip", "off"))
                    if "sprite" in low or "obj" in low:
                        targs = ("enabled", "true", "on", "yes") if is_neg else ("disabled", "false", "off", "no", "none")
                        tv = next((c for c in raw_choices if c.lower() in targs), None)
                        if tv is not None:
                            bg_shadow.set_core_option(opt_k, tv)
                    elif any(kw in low for kw in ("layer", "background", "bg_", "bg1", "bg2", "bg3", "bg4", "bga", "bgb", "win")):
                        keep_bg1 = any(b1 in low for b1 in ("layer 1", "layer_1", "bg1", "bg_1", "bga", "background")) and not any(bx in low for bx in ("2", "3", "4", "bgb", "win"))
                        if keep_bg1:
                            targs = ("disabled", "false", "off", "no", "none") if is_neg else ("enabled", "true", "on", "yes")
                        else:
                            targs = ("enabled", "true", "on", "yes") if is_neg else ("disabled", "false", "off", "no", "none")
                        tv = next((c for c in raw_choices if c.lower() in targs), None)
                        if tv is not None:
                            bg_shadow.set_core_option(opt_k, tv)

            _apply_bg1_only_opts()
            bg_shadow.load_rom(rom_path)
            _apply_bg1_only_opts()
            if bg_shadow.deserialize_state(recording.initial_state):
                self.bg_core = bg_shadow
            else:
                bg_shadow.close()
                self._cleanup_so()

        for _sc in (shadow, self.bg_core):
            if _sc is not None and hasattr(_sc, "lib"):
                try:
                    import ctypes as _ct
                    if hasattr(_sc.lib, "retro_set_audio_sample"):
                        _sc.lib.retro_set_audio_sample(_ct.c_void_p(0))
                    if hasattr(_sc.lib, "retro_set_audio_sample_batch"):
                        _sc.lib.retro_set_audio_sample_batch(_ct.c_void_p(0))
                except Exception:
                    pass
        self.core = shadow
        self.recording = recording
        self.cursor = 0
        self.active = True
        if recording.frames:
            p1_0, p2_0 = recording.frames[0]
            for btn in range(16):
                self.core.set_button(0, btn, pressed=bool(p1_0 & (1 << btn)))
                self.core.set_button(1, btn, pressed=bool(p2_0 & (1 << btn)))
            self.core.step_frame()
            if self.bg_core is not None:
                for btn in range(16):
                    self.bg_core.set_button(0, btn, pressed=bool(p1_0 & (1 << btn)))
                    self.bg_core.set_button(1, btn, pressed=bool(p2_0 & (1 << btn)))
                self.bg_core.step_frame()
            self.cursor = 1
        reset_ghost_camera_tracking()
        print(f"[GHOST] Shadow playback started ({len(recording.frames)} frames @ {shadow.frame_width}x{shadow.frame_height}, dual_bg={self.bg_core is not None})")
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
        if hasattr(self.core, "audio_buffer"):
            self.core.audio_buffer.clear()
        if self.bg_core is not None:
            for btn in range(16):
                self.bg_core.set_button(0, btn, pressed=bool(p1_bits & (1 << btn)))
                self.bg_core.set_button(1, btn, pressed=bool(p2_bits & (1 << btn)))
            self.bg_core.step_frame()
            if hasattr(self.bg_core, "audio_buffer"):
                self.bg_core.audio_buffer.clear()
        self.cursor += 1
        return True

    def stop(self) -> None:
        self.active = False
        self.cursor = 0
        self.recording = None
        for c_attr in ("core", "bg_core"):
            c_obj = getattr(self, c_attr, None)
            if c_obj is not None:
                try:
                    c_obj.close()
                except Exception:
                    pass
                setattr(self, c_attr, None)
        self._cleanup_so()

    def _cleanup_so(self) -> None:
        for p_attr in ("temp_so", "bg_temp_so"):
            p_obj = getattr(self, p_attr, None)
            if p_obj is not None:
                try:
                    p_obj.unlink(missing_ok=True)
                except Exception:
                    pass
                setattr(self, p_attr, None)


_COMP_BUF: Optional[np.ndarray] = None

_LIVE_CAM_TRACKER = _CameraScrollTracker()

class _GBScrollTracker:
    """Unwraps Game Boy PPU SCX ($FF43) and SCY ($FF42) hardware scroll registers."""

    def __init__(self) -> None:
        self.prev_scx: Optional[int] = None
        self.prev_scy: Optional[int] = None
        self.cam_x: int = 0
        self.cam_y: int = 0
        self.mem_space: Optional[int] = None

    def reset(self) -> None:
        self.prev_scx = None
        self.prev_scy = None
        self.cam_x = 0
        self.cam_y = 0
        self.mem_space = None

    def update(self, core_obj) -> Optional[tuple[int, int]]:
        lib = getattr(core_obj, "lib", None)
        if lib is None or not hasattr(lib, "vyper_mem_read"):
            return None
        import ctypes as _ct
        v_scx = _ct.c_uint8(0)
        v_scy = _ct.c_uint8(0)
        spaces = (self.mem_space,) if self.mem_space is not None else (-2, -1, 0, 1)
        ok_sp = None
        for sp in spaces:
            if lib.vyper_mem_read(sp, 0xFF43, _ct.byref(v_scx)):
                ok_sp = sp
                break
        if ok_sp is None:
            return None
        if self.mem_space is None:
            self.mem_space = ok_sp
            print(f"[GHOST GB SCROLL] Locked SCX/SCY on mem_space={ok_sp} (SCX={v_scx.value})")
        lib.vyper_mem_read(ok_sp, 0xFF42, _ct.byref(v_scy))
        scx, scy = int(v_scx.value), int(v_scy.value)
        if self.prev_scx is not None and self.prev_scy is not None:
            dx = ((scx - self.prev_scx + 128) % 256) - 128
            dy = ((scy - self.prev_scy + 128) % 256) - 128
            self.cam_x += dx
            self.cam_y += dy
        self.prev_scx = scx
        self.prev_scy = scy
        return (self.cam_x, self.cam_y)

_LIVE_GB_SCROLL = _GBScrollTracker()
_GHOST_GB_SCROLL = _GBScrollTracker()
_LAST_BG_LOCK: Optional[tuple[int, int, int]] = None
_LAST_GHOST_POS: Optional[tuple[float, float]] = None

def reset_ghost_camera_tracking() -> None:
    global _LAST_BG_LOCK, _LAST_GHOST_POS
    _LIVE_CAM_TRACKER.reset()
    _LIVE_GB_SCROLL.reset()
    _GHOST_GB_SCROLL.reset()
    _LAST_BG_LOCK = None
    _LAST_GHOST_POS = None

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

    # Suppress pixels where live frame has strong sprite edges but ghost frame is flat background
    g_gray_roi = cv2.cvtColor(g_roi, cv2.COLOR_BGR2GRAY)
    l_gray_roi = cv2.cvtColor(l_roi, cv2.COLOR_BGR2GRAY)
    g_edge = cv2.Laplacian(g_gray_roi, cv2.CV_16S, ksize=3)
    l_edge = cv2.Laplacian(l_gray_roi, cv2.CV_16S, ksize=3)
    g_energy = cv2.GaussianBlur(np.abs(g_edge).astype(np.float32), (5, 5), 0)
    l_energy = cv2.GaussianBlur(np.abs(l_edge).astype(np.float32), (5, 5), 0)
    ghost_has_detail = g_energy >= (l_energy * 0.65)

    # Apply radial Visibility Bubble around the ghost player character
    yy, xx = np.ogrid[:sub_h, :sub_w]
    r2 = (xx - player_cx) ** 2 + (yy - player_cy) ** 2
    in_bubble = r2 <= (bubble_radius_px ** 2)

    sprite_sub = np.zeros_like(clean_sub, dtype=bool)
    for _, lbl, _, _ in candidates:
        sprite_sub |= (labels == lbl)
    sprite_sub &= in_bubble & ghost_has_detail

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
    sprite_lock: bool = False,
    ghost_cam_xy: Optional[tuple[int, int]] = None,
    ghost_bg_buf: Optional[bytes] = None,
    hw_cam_delta: Optional[tuple[int, int]] = None,
    tint_bgr: Optional[tuple[float, float, float]] = None,
) -> bytes:
    """Composites aligned ghost sprites onto live_buf using core-agnostic CV settings."""
    global _COMP_BUF
    if not live_buf or not ghost_buf or width <= 0 or height <= 0 or len(live_buf) != len(ghost_buf):
        return live_buf

    cfg = tune if tune is not None else GhostTuneSettings()
    eff_opacity = float(cfg.opacity) if tune is not None else float(opacity)
    hud_top = 0 if height <= 160 else max(0, min(height // 2, int(round(height * cfg.hud_top_pct))))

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

    global _LAST_BG_LOCK, _LAST_GHOST_POS
    if hw_cam_delta is not None:
        cam_dx, cam_dy = int(hw_cam_delta[0]), int(hw_cam_delta[1])
    elif ghost_bg_buf:
        cam_dx, cam_dy = 0, 0
    else:
        live_cx, live_cy = _LIVE_CAM_TRACKER.update(live_bgr, hud_top_pct=cfg.hud_top_pct)
        if ghost_cam_xy is not None:
            cam_dx = int(ghost_cam_xy[0] - live_cx)
            cam_dy = int(ghost_cam_xy[1] - live_cy)
        else:
            cam_dx, cam_dy = 0, 0
    bg_matched = False
    if sprite_lock and ghost_bg_buf:
        g_bg_bgr = _buf_to_bgr(ghost_bg_buf, width, height, pitch, pixel_format)
        if g_bg_bgr is not None:
            l_gray_full = cv2.cvtColor(live_bgr[hud_top:, :], cv2.COLOR_BGR2GRAY)
            g_gray_full = cv2.cvtColor(g_bg_bgr[hud_top:, :], cv2.COLOR_BGR2GRAY)
            l_gray = cv2.resize(l_gray_full, (0, 0), fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
            g_gray = cv2.resize(g_gray_full, (0, 0), fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
            sh, sw = g_gray.shape
            tw, th = max(14, sw // 4), max(12, sh // 4)
            mid_y = max(3, (sh - th) // 2)
            anchors = [
                (5, 3), (sw - tw - 5, 3),
                (5, mid_y), ((sw - tw) // 2, mid_y), (sw - tw - 5, mid_y),
                (5, max(3, sh - th - 3)), (sw - tw - 5, max(3, sh - th - 3)),
            ]
            hits: list[tuple[int, int, float]] = []
            for ax, ay in anchors:
                if ax < 0 or ay < 0 or ax + tw > sw or ay + th > sh:
                    continue
                tpl = g_gray[ay : ay + th, ax : ax + tw]
                if float(tpl.std()) < 5.0:
                    continue
                res = cv2.matchTemplate(l_gray, tpl, cv2.TM_CCOEFF_NORMED)
                _, mval, _, mloc = cv2.minMaxLoc(res)
                dx_i, dy_i = int((mloc[0] - ax) * 2), int((mloc[1] - ay) * 2)
                near_prev = (_LAST_BG_LOCK is not None and abs(dx_i - _LAST_BG_LOCK[0]) <= 14 and abs(dy_i - _LAST_BG_LOCK[1]) <= 14)
                if mval >= (0.56 if near_prev else 0.68):
                    hits.append((dx_i, dy_i, float(mval)))
            best_grp: list[tuple[int, int, float]] = []
            for hx, hy, hs in hits:
                grp = [h for h in hits if abs(h[0] - hx) <= 3 and abs(h[1] - hy) <= 3]
                if (len(grp), sum(x[2] for x in grp)) > (len(best_grp), sum(x[2] for x in best_grp)):
                    best_grp = grp
            need_hits = 3 if _LAST_BG_LOCK is None else 2
            if len(best_grp) >= need_hits or (len(best_grp) == 1 and best_grp[0][2] >= (0.82 if _LAST_BG_LOCK is None else 0.72)):
                cam_dx = int(round(sum(x[0] for x in best_grp) / len(best_grp)))
                cam_dy = int(round(sum(x[1] for x in best_grp) / len(best_grp)))
                bg_matched = True
                _LAST_BG_LOCK = (cam_dx, cam_dy, 18)
            elif _LAST_BG_LOCK is not None and _LAST_BG_LOCK[2] > 0:
                cam_dx, cam_dy = _LAST_BG_LOCK[0], _LAST_BG_LOCK[1]
                _LAST_BG_LOCK = (cam_dx, cam_dy, _LAST_BG_LOCK[2] - 1)
                bg_matched = True
            else:
                _LAST_BG_LOCK = None

    if sprite_lock:
        if ghost_bg_buf and not bg_matched:
            return live_buf
        # Pure sprite-layer extraction (no CV template matching); isolates main player sprite cluster
        sub_g = ghost_bgr[hud_top:, :].astype(np.int16)
        # Per-scanline median tracks SNES HDMA backdrop color gradients accurately on every row
        row_bg = np.median(sub_g, axis=1, keepdims=True).astype(np.int16)
        g_diff = np.max(np.abs(sub_g - row_bg), axis=2)
        raw_sub = (g_diff > 5).astype(np.uint8) * 255
        raw_sub[:, :8] = 0
        raw_sub[:, -8:] = 0
        merged_sub = cv2.dilate(raw_sub, np.ones((11, 11), np.uint8), iterations=1)
        num_l, labels, stats, centroids = cv2.connectedComponentsWithStats(merged_sub, connectivity=8)
        sub_h, sub_w = raw_sub.shape
        best_c = None
        for lbl in range(1, num_l):
            area = int(stats[lbl, cv2.CC_STAT_AREA])
            if 40 <= area <= int(cfg.max_sprite_area) * 4:
                cx, cy = float(centroids[lbl][0]), float(centroids[lbl][1])
                ref_x, ref_y = _LAST_GHOST_POS if _LAST_GHOST_POS is not None else (sub_w * 0.5, sub_h * 0.5)
                dist = ((cx - ref_x) ** 2 + (cy - ref_y) ** 2) ** 0.5
                sc = area - dist * 3.0
                if best_c is None or sc > best_c[0]:
                    best_c = (sc, cx, cy)
        mask = np.zeros((height, width), dtype=bool)
        if best_c is not None:
            _, pcx, pcy = best_c
            _LAST_GHOST_POS = (pcx, pcy)
            yy, xx = np.ogrid[:sub_h, :sub_w]
            rx = max(float(cfg.bubble_radius_px), 72.0)
            ry = max(float(cfg.bubble_radius_px) * 1.4, 96.0)
            in_bub = (((xx - pcx) / rx) ** 2 + ((yy - pcy) / ry) ** 2) <= 1.0
            filled_sub = cv2.morphologyEx(raw_sub, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
            mask[hud_top:, :] = (filled_sub > 0) & in_bub
        dx, dy = cam_dx, cam_dy
    else:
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

    if not sprite_lock:
        changed_ratio = float(np.count_nonzero(mask)) / float(width * height)
        if changed_ratio < 0.0002 or changed_ratio > 0.18:
            return live_buf

    ly0, ly1 = max(hud_top, hud_top + dy), min(height, height + dy)
    lx0, lx1 = max(0, dx), min(width, width + dx)
    gy0, gy1 = ly0 - dy, ly1 - dy
    gx0, gx1 = lx0 - dx, lx1 - dx
    if ly1 <= ly0 or lx1 <= lx0:
        return live_buf
    sub_mask = mask[gy0:gy1, gx0:gx1] if sprite_lock else mask[ly0:ly1, lx0:lx1]
    if not np.any(sub_mask):
        return live_buf

    g_sub = ghost_bgr[gy0:gy1, gx0:gx1].astype(np.float32)
    l_sub = live_bgr[ly0:ly1, lx0:lx1].astype(np.float32)
    luma = 0.114 * g_sub[:, :, 0] + 0.587 * g_sub[:, :, 1] + 0.299 * g_sub[:, :, 2]

    if tint_bgr is not None:
        tb, tg, tr = float(tint_bgr[0]), float(tint_bgr[1]), float(tint_bgr[2])
        hb = np.minimum(255.0, luma * tb + (45.0 if tb > 0.8 else 10.0))
        hg = np.minimum(255.0, luma * tg + (35.0 if tg > 0.8 else 10.0))
        hr = np.minimum(255.0, luma * tr + (45.0 if tr > 0.8 else 10.0))
    else:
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
