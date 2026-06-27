from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageChops

from app import vision
from app.capture import Screenshot
from app.models import Region, VisionOptions


def patterned_image(width: int, height: int) -> Image.Image:
    image = Image.new("RGB", (width, height))
    for y in range(height):
        for x in range(width):
            image.putpixel((x, y), ((x * 31 + y * 7) % 256, (x * 11 + y * 23) % 256, (x * 5 + y * 41) % 256))
    return image


def as_shot(image: Image.Image, scale: float = 1.0) -> Screenshot:
    arr = np.asarray(image.convert("RGB"))
    return Screenshot(
        image=arr,
        width_px=image.width,
        height_px=image.height,
        width_pts=image.width / scale,
        height_pts=image.height / scale,
        scale=scale,
    )


def assert_same_image(left: Image.Image, right: Image.Image) -> None:
    diff = ImageChops.difference(left.convert("RGB"), right.convert("RGB"))
    assert diff.getbbox() is None


def test_capture_screen_region_uses_screenshot_pixel_coordinates(monkeypatch) -> None:
    full = patterned_image(320, 200)
    region = Region(x=40, y=30, width=80, height=50)

    monkeypatch.setattr(vision, "capture_screen_native", lambda: as_shot(full))

    captured = vision.capture_screen(region)

    assert captured.size == (80, 50)
    assert_same_image(captured, full.crop((40, 30, 120, 80)))


def test_crop_region_uses_screenshot_pixel_coordinates() -> None:
    full = patterned_image(320, 200)
    region = Region(x=12, y=14, width=22, height=18)

    cropped = vision.crop_region(full, region)

    assert cropped.size == (22, 18)
    assert_same_image(cropped, full.crop((12, 14, 34, 32)))


def test_find_template_reports_full_screenshot_pixel_center_with_region(monkeypatch, tmp_path: Path) -> None:
    full = Image.new("RGB", (220, 160), "white")
    template = patterned_image(13, 9)
    full.paste(template, (70, 55))
    template_path = tmp_path / "template.png"
    template.save(template_path)

    monkeypatch.setattr(vision, "capture_screen_native", lambda: as_shot(full))

    result = vision.find_template(
        template_path,
        VisionOptions(confidence=0.99, grayscale=False, region=Region(x=60, y=45, width=80, height=50)),
    )

    assert result.found
    assert result.x == 76
    assert result.y == 59
    assert result.scale == 1.0
