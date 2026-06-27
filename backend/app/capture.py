"""Full-screen capture of the main display, Retina/HiDPI aware.

The screenshot is taken in *pixels*; the screen itself is addressed in
*points* (logical coordinates). `Screenshot.scale` converts between them:
pixels = points * scale. All CGEvent input must use points.
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import numpy as np

from . import config


@dataclass
class Screenshot:
    image: np.ndarray            # RGB uint8, shape (h_px, w_px, 3)
    width_px: int
    height_px: int
    width_pts: float             # logical screen size (points)
    height_pts: float
    scale: float                 # pixels per point (2.0 on Retina)
    cg_image: Any = None         # kept so Vision can OCR without re-encoding
    shot_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    taken_at: float = field(default_factory=time.time)

    # ---- coordinate helpers -------------------------------------------
    def px_box_to_pts(self, box: tuple[float, float, float, float]):
        s = self.scale
        return (box[0] / s, box[1] / s, box[2] / s, box[3] / s)

    def pts_box_to_px(self, box: tuple[float, float, float, float]):
        s = self.scale
        return (box[0] * s, box[1] * s, box[2] * s, box[3] * s)

    def save_png(self, path: Path) -> Path:
        from PIL import Image
        Image.fromarray(self.image).save(path)
        return path

    def gray(self) -> np.ndarray:
        import cv2
        return cv2.cvtColor(self.image, cv2.COLOR_RGB2GRAY)


# CGDisplayCreateImage is not re-entrant friendly; serialize captures.
_capture_lock = threading.Lock()


def screen_size_pts() -> tuple[float, float]:
    import Quartz
    b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    return (b.size.width, b.size.height)


def capture_screen() -> Screenshot:
    """Capture the main display. Raises PermissionError if screen recording
    permission has not been granted to the host process (Terminal/IDE)."""
    import Quartz

    with _capture_lock:
        did = Quartz.CGMainDisplayID()
        bounds = Quartz.CGDisplayBounds(did)
        cg_img = Quartz.CGDisplayCreateImage(did)
        if cg_img is None:
            raise PermissionError(
                "无法截屏：请在 系统设置 → 隐私与安全性 → 屏幕录制 中勾选运行后端的终端程序，然后重启后端。"
            )

        w_px = Quartz.CGImageGetWidth(cg_img)
        h_px = Quartz.CGImageGetHeight(cg_img)
        bpr = Quartz.CGImageGetBytesPerRow(cg_img)
        data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(cg_img))
        buf = np.frombuffer(data, dtype=np.uint8)

        rows = buf[: h_px * bpr].reshape(h_px, bpr)
        bgra = rows[:, : w_px * 4].reshape(h_px, w_px, 4)

        # Figure out channel order. CGDisplayCreateImage on modern macOS
        # produces 32-bit little-endian "alpha first", i.e. BGRA in memory.
        info = Quartz.CGImageGetBitmapInfo(cg_img)
        alpha = Quartz.CGImageGetAlphaInfo(cg_img)
        little = (info & Quartz.kCGBitmapByteOrderMask) == Quartz.kCGBitmapByteOrder32Little
        alpha_first = alpha in (
            Quartz.kCGImageAlphaPremultipliedFirst,
            Quartz.kCGImageAlphaFirst,
            Quartz.kCGImageAlphaNoneSkipFirst,
        )
        if little and alpha_first:        # BGRA  (the normal case)
            rgb = bgra[:, :, [2, 1, 0]]
        elif not little and alpha_first:  # ARGB
            rgb = bgra[:, :, [1, 2, 3]]
        else:                             # RGBA
            rgb = bgra[:, :, [0, 1, 2]]

        rgb = np.ascontiguousarray(rgb)

        w_pts, h_pts = bounds.size.width, bounds.size.height
        scale = w_px / w_pts if w_pts else 1.0

        return Screenshot(
            image=rgb,
            width_px=w_px,
            height_px=h_px,
            width_pts=w_pts,
            height_pts=h_pts,
            scale=scale,
            cg_image=cg_img,
        )


def save_shot(shot: Screenshot) -> Path:
    path = config.SHOTS_DIR / f"{shot.shot_id}.png"
    shot.save_png(path)
    return path


def load_shot_image(shot_id: str) -> Optional[np.ndarray]:
    path = config.SHOTS_DIR / f"{shot_id}.png"
    if not path.exists():
        return None
    from PIL import Image
    return np.asarray(Image.open(path).convert("RGB"))


# ---- permission probes -------------------------------------------------

def has_screen_permission() -> bool:
    try:
        import Quartz
        return bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:
        return False


def has_accessibility_permission() -> bool:
    try:
        from ApplicationServices import AXIsProcessTrusted
        return bool(AXIsProcessTrusted())
    except Exception:
        return False
