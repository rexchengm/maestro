from __future__ import annotations

from app.coordinates import ScreenCalibration


def retina_calibration() -> ScreenCalibration:
    return ScreenCalibration.from_sizes((3420, 2214), (1710, 1107))


def test_screenshot_points_convert_to_pointer_points() -> None:
    calibration = retina_calibration()

    assert calibration.screenshot_to_pointer(200, 100) == (100, 50)
    assert calibration.screenshot_to_pointer(3419, 2213) == (1709, 1106)


def test_pointer_points_convert_to_screenshot_points() -> None:
    calibration = retina_calibration()

    assert calibration.pointer_to_screenshot(100, 50) == (200, 100)
    assert calibration.pointer_to_screenshot(1709, 1106) == (3418, 2212)


def test_explicit_coordinate_spaces() -> None:
    calibration = retina_calibration()

    assert calibration.normalize_target_point(600, 400, "pointer") == (600, 400)
    assert calibration.normalize_target_point(600, 400, "screenshot") == (300, 200)


def test_auto_coordinate_space_preserves_existing_pointer_points() -> None:
    calibration = retina_calibration()

    assert calibration.normalize_target_point(600, 400, "auto") == (600, 400)


def test_auto_coordinate_space_converts_points_outside_pointer_bounds() -> None:
    calibration = retina_calibration()

    assert calibration.normalize_target_point(3000, 1800, "auto") == (1500, 900)
