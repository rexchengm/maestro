from __future__ import annotations

import numpy as np

from app import automation
from app.automation import AutomationRunner
from app.capture import Screenshot
from app.coordinates import ScreenCalibration
from app.models import AutomationSettings, Profile, Step, Target


def retina_calibration() -> ScreenCalibration:
    return ScreenCalibration.from_sizes((3420, 2214), (1710, 1107))


def fake_shot(scale: float = 2.0) -> Screenshot:
    return Screenshot(
        image=np.zeros((20, 20, 3), dtype=np.uint8),
        width_px=3420,
        height_px=2214,
        width_pts=3420 / scale,
        height_pts=2214 / scale,
        scale=scale,
    )


def profile() -> Profile:
    return Profile(
        settings=AutomationSettings(default_timeout=0.1, detect_interval=0.01, humanize=False)
    )


def test_coordinate_target_can_use_screenshot_pixel_space(monkeypatch) -> None:
    runner = AutomationRunner()
    step = Step(
        action="click",
        target=Target(mode="coordinate", x=200, y=100, offset_x=20, offset_y=10, coordinate_space="screenshot"),
    )
    monkeypatch.setattr(automation, "get_screen_calibration", retina_calibration)

    point, box = runner._resolve_target(profile(), step)
    assert point == (110.0, 55.0)
    assert box is None


def test_coordinate_target_auto_preserves_pointer_space(monkeypatch) -> None:
    runner = AutomationRunner()
    step = Step(action="click", target=Target(mode="coordinate", x=200, y=100, coordinate_space="auto"))
    monkeypatch.setattr(automation, "get_screen_calibration", retina_calibration)

    point, box = runner._resolve_target(profile(), step)
    assert point == (200.0, 100.0)
    assert box is None


def test_text_target_converts_pixel_box_to_points_with_offsets(monkeypatch) -> None:
    """A text hit found at pixel box (200,100,40,20) on a 2x screen must
    become a point-space box (100,50,20,10) plus offsets."""
    runner = AutomationRunner()
    step = Step(
        action="click",
        target=Target(mode="text", text="确定", offset_x=10, offset_y=4),
    )

    monkeypatch.setattr(automation, "capture_screen", lambda: fake_shot(scale=2.0))
    monkeypatch.setattr(AutomationRunner, "_load_template_gray", lambda self, target: None)
    monkeypatch.setattr(
        AutomationRunner,
        "_match_once",
        lambda self, target, shot, template_gray: ((200.0, 100.0, 40.0, 20.0), "文字 OCR"),
    )

    point, box = runner._resolve_target(profile(), step)
    assert box == (110.0, 54.0, 20.0, 10.0)
    assert point == (120.0, 59.0)
