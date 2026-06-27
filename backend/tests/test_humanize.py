"""Pure-math tests for the humanization layer (no macOS dependency)."""
from __future__ import annotations

import math
import random

from app.humanize import (
    bezier_path,
    click_point_in_box,
    move_duration,
    overshoot_point,
    rand_lognorm,
    think_pause,
)


def test_bezier_path_lands_exactly_on_target() -> None:
    rng = random.Random(7)
    for _ in range(300):
        start = (rng.uniform(0, 1700), rng.uniform(0, 1000))
        end = (rng.uniform(0, 1700), rng.uniform(0, 1000))
        path = bezier_path(start, end, rng=rng)
        assert path[-1] == end


def test_bezier_path_is_randomized_between_calls() -> None:
    a = bezier_path((0, 0), (900, 500))
    b = bezier_path((0, 0), (900, 500))
    mid_a = a[len(a) // 2]
    mid_b = b[len(b) // 2]
    assert math.hypot(mid_a[0] - mid_b[0], mid_a[1] - mid_b[1]) > 0.5


def test_bezier_path_short_moves_collapse_to_target() -> None:
    assert bezier_path((10.0, 10.0), (10.4, 10.2)) == [(10.4, 10.2)]


def test_move_duration_respects_fitts_law_and_clamps() -> None:
    short = [move_duration(60, 24) for _ in range(400)]
    long = [move_duration(1400, 24) for _ in range(400)]
    assert all(0.2 <= t <= 1.5 for t in short + long)
    assert sum(long) / len(long) > sum(short) / len(short)


def test_rand_lognorm_stays_in_bounds_and_varies() -> None:
    samples = [rand_lognorm(0.65, 0.45, 0.18, 2.6) for _ in range(3000)]
    assert min(samples) >= 0.18
    assert max(samples) <= 2.6
    assert len({round(s, 3) for s in samples}) > 100


def test_think_pause_in_bounds() -> None:
    assert all(0.18 <= think_pause() <= 2.6 for _ in range(500))


def test_click_point_always_inside_button() -> None:
    box = (100.0, 200.0, 80.0, 30.0)
    points = [click_point_in_box(box) for _ in range(2000)]
    assert all(100 <= x <= 180 and 200 <= y <= 230 for x, y in points)
    # Never always the same pixel.
    assert len({(round(x), round(y)) for x, y in points}) > 20


def test_overshoot_goes_past_target_along_travel_direction() -> None:
    start, end = (0.0, 0.0), (100.0, 0.0)
    for _ in range(100):
        ox, oy = overshoot_point(end, start)
        assert ox > 100.0
        assert abs(oy) < 20.0
