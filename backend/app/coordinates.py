from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Literal


CoordinateSpace = Literal["auto", "screenshot", "pointer"]


@dataclass(frozen=True)
class ScreenCalibration:
    """Maps between screenshot pixels and pointer (logical point) coords.

    On Retina screens the screenshot is typically 2x the pointer space.
    Values are read directly from CoreGraphics, never guessed.
    """

    screenshot_width: int
    screenshot_height: int
    pointer_width: int
    pointer_height: int

    @property
    def scale_x(self) -> float:
        return self.screenshot_width / max(self.pointer_width, 1)

    @property
    def scale_y(self) -> float:
        return self.screenshot_height / max(self.pointer_height, 1)

    @classmethod
    def from_sizes(
        cls,
        screenshot_size: tuple[int, int],
        pointer_size: tuple[int, int],
    ) -> "ScreenCalibration":
        return cls(
            screenshot_width=max(int(screenshot_size[0]), 1),
            screenshot_height=max(int(screenshot_size[1]), 1),
            pointer_width=max(int(pointer_size[0]), 1),
            pointer_height=max(int(pointer_size[1]), 1),
        )

    def screenshot_to_pointer(self, x: float, y: float) -> tuple[int, int]:
        return (
            self._clamp(round(x / self.scale_x), self.pointer_width),
            self._clamp(round(y / self.scale_y), self.pointer_height),
        )

    def pointer_to_screenshot(self, x: float, y: float) -> tuple[int, int]:
        return (
            self._clamp(round(x * self.scale_x), self.screenshot_width),
            self._clamp(round(y * self.scale_y), self.screenshot_height),
        )

    def normalize_target_point(
        self,
        x: float,
        y: float,
        coordinate_space: CoordinateSpace = "auto",
    ) -> tuple[int, int]:
        if coordinate_space == "screenshot":
            return self.screenshot_to_pointer(x, y)
        if coordinate_space == "pointer":
            return (
                self._clamp(round(x), self.pointer_width),
                self._clamp(round(y), self.pointer_height),
            )
        # auto: values beyond the pointer space must be screenshot pixels
        if x > self.pointer_width - 1 or y > self.pointer_height - 1:
            return self.screenshot_to_pointer(x, y)
        return (
            self._clamp(round(x), self.pointer_width),
            self._clamp(round(y), self.pointer_height),
        )

    @staticmethod
    def _clamp(value: int, size: int) -> int:
        return max(0, min(value, max(size - 1, 0)))


_CACHE_TTL_SECONDS = 5.0
_cached_calibration: tuple[float, ScreenCalibration] | None = None


def clear_calibration_cache() -> None:
    global _cached_calibration
    _cached_calibration = None


def get_screen_calibration() -> ScreenCalibration:
    """Read logical size + pixel size straight from CoreGraphics.

    Re-read every few seconds so display changes (external monitor plugged
    in, resolution switched) are picked up automatically mid-run.
    """
    global _cached_calibration
    now = time.time()
    if _cached_calibration and now - _cached_calibration[0] <= _CACHE_TTL_SECONDS:
        return _cached_calibration[1]

    import Quartz

    did = Quartz.CGMainDisplayID()
    bounds = Quartz.CGDisplayBounds(did)
    pointer_size = (int(bounds.size.width), int(bounds.size.height))

    # Pixel size from the active display mode (no screenshot needed).
    mode = Quartz.CGDisplayCopyDisplayMode(did)
    if mode is not None:
        px_size = (
            int(Quartz.CGDisplayModeGetPixelWidth(mode)),
            int(Quartz.CGDisplayModeGetPixelHeight(mode)),
        )
    else:  # extremely unlikely; assume 1x
        px_size = pointer_size

    calibration = ScreenCalibration.from_sizes(px_size, pointer_size)
    _cached_calibration = (now, calibration)
    return calibration
