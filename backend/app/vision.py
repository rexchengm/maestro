from __future__ import annotations

import base64
import io
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from .capture import capture_screen as capture_screen_native
from .models import Region, TestMatchResponse, VisionOptions
from .storage import SCREENSHOT_DIR, ensure_dirs


def _region_box(region: Region, image: Image.Image) -> tuple[int, int, int, int]:
    left = max(0, min(int(region.x), image.width))
    top = max(0, min(int(region.y), image.height))
    right = max(left, min(int(region.x + region.width), image.width))
    bottom = max(top, min(int(region.y + region.height), image.height))
    if right <= left or bottom <= top:
        raise ValueError("region is outside the screenshot bounds")
    return left, top, right, bottom


def capture_screen(region: Region | None = None) -> Image.Image:
    """Full-screen (or region) capture as a PIL image, in PIXELS.

    Uses the native Quartz capture (Retina aware) instead of pyautogui.
    """
    shot = capture_screen_native()
    image = Image.fromarray(shot.image)
    if region is None:
        return image
    return image.crop(_region_box(region, image))


def save_screenshot(region: Region | None = None) -> tuple[Path, Image.Image]:
    ensure_dirs()
    image = capture_screen(region)
    path = SCREENSHOT_DIR / f"screen_{time.strftime('%Y%m%d_%H%M%S')}.png"
    image.save(path)
    return path, image


def image_to_data_url(image: Image.Image) -> str:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def crop_region(image: Image.Image, region: Region) -> Image.Image:
    return image.crop(_region_box(region, image))


def _as_cv_image(image: Image.Image, grayscale: bool) -> np.ndarray:
    if grayscale:
        return cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2GRAY)
    return cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2BGR)


def _scale_values(options: VisionOptions) -> list[float]:
    start = min(options.scale_min, options.scale_max)
    stop = max(options.scale_min, options.scale_max)
    step = max(options.scale_step, 0.01)
    values: list[float] = []
    current = start
    while current <= stop + 1e-9:
        values.append(round(current, 4))
        current += step
    if 1.0 not in values and start <= 1.0 <= stop:
        values.append(1.0)
    return sorted(set(values), key=lambda item: abs(item - 1.0))


def find_template(template_path: Path, options: VisionOptions) -> TestMatchResponse:
    if not template_path.exists():
        return TestMatchResponse(found=False, message="template file does not exist")

    screenshot = capture_screen(options.region)
    screen = _as_cv_image(screenshot, options.grayscale)
    template_image = Image.open(template_path)
    template = _as_cv_image(template_image, options.grayscale)
    offset_x = options.region.x if options.region else 0
    offset_y = options.region.y if options.region else 0

    best_score = -1.0
    best_point: tuple[int, int] | None = None
    best_scale = 1.0

    for scale in _scale_values(options):
        if abs(scale - 1.0) < 0.001:
            scaled = template
        else:
            width = max(1, int(template.shape[1] * scale))
            height = max(1, int(template.shape[0] * scale))
            scaled = cv2.resize(template, (width, height), interpolation=cv2.INTER_AREA)

        if scaled.shape[0] > screen.shape[0] or scaled.shape[1] > screen.shape[1]:
            continue

        result = cv2.matchTemplate(screen, scaled, cv2.TM_CCOEFF_NORMED)
        _, max_value, _, max_location = cv2.minMaxLoc(result)
        if max_value > best_score:
            best_score = float(max_value)
            center_x = max_location[0] + scaled.shape[1] // 2 + offset_x
            center_y = max_location[1] + scaled.shape[0] // 2 + offset_y
            best_point = (int(center_x), int(center_y))
            best_scale = scale

    if best_point and best_score >= options.confidence:
        return TestMatchResponse(
            found=True,
            x=best_point[0],
            y=best_point[1],
            score=round(best_score, 4),
            scale=best_scale,
            message="matched",
        )

    return TestMatchResponse(
        found=False,
        score=round(best_score, 4) if best_score >= 0 else None,
        scale=best_scale if best_score >= 0 else None,
        message="not found",
    )
