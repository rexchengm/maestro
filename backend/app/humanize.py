"""Human-like mouse & keyboard input via Quartz CGEvent.

Design goals (in order): reliability > smoothness > speed.

What makes motion smooth and natural (reliability, not mimicry):
- mouse travels along a randomized cubic Bezier curve, never a straight line;
- travel time follows Fitts's law (longer distance / smaller target = slower),
  multiplied by per-move random noise;
- velocity has ease-in/ease-out (slow start, fast middle, careful landing);
- long moves sometimes slightly overshoot and settle back;
- the click lands at a random spot inside the central area of the target,
  never at the exact center every time;
- every pause (thinking, dwell between press/release, inter-key delay)
  is sampled from a log-normal distribution — for natural, non-jerky timing.

Safety:
- yank the cursor into the TOP-RIGHT corner at any moment => the run aborts
  (AbortRequested), no matter what the engine was doing;
- a `should_stop` callback is checked inside every loop so the Stop button
  reacts within milliseconds.

The pure-math helpers (bezier_path, move_duration, rand_lognorm, ...) have
no macOS dependency and are unit-tested separately.
"""
from __future__ import annotations

import math
import random
import time
from typing import Callable, Optional, Sequence

from . import config


class AbortRequested(Exception):
    """Cursor moved into the failsafe corner, or Stop was pressed."""


# ======================================================================
# Pure math (no macOS dependency — unit-testable anywhere)
# ======================================================================

def rand_lognorm(median: float, spread: float, lo: float, hi: float) -> float:
    """Log-normal sample around `median`, clamped to [lo, hi]."""
    mu = math.log(max(median, 1e-6))
    v = random.lognormvariate(mu, spread)
    return max(lo, min(hi, v))


def think_pause() -> float:
    """How long a human 'reads the screen' before acting."""
    return rand_lognorm(config.THINK_PAUSE_MEDIAN, config.THINK_PAUSE_SPREAD, 0.18, 2.6)


def move_duration(distance: float, target_w: float) -> float:
    """Fitts's law: T = a + b * log2(D/W + 1), with random noise."""
    w = max(target_w, 8.0)
    t = 0.16 + 0.135 * math.log2(distance / w + 1.0)
    t *= random.uniform(0.85, 1.30)
    return max(config.MOVE_SPEED_MIN_S, min(config.MOVE_SPEED_MAX_S, t))


def _smoothstep(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def bezier_path(
    start: tuple[float, float],
    end: tuple[float, float],
    n: Optional[int] = None,
    rng: Optional[random.Random] = None,
) -> list[tuple[float, float]]:
    """Randomized cubic Bezier from start to end with ease-in/out sampling
    and a touch of perpendicular jitter. Last point is exactly `end`."""
    r = rng or random
    x0, y0 = start
    x1, y1 = end
    dx, dy = x1 - x0, y1 - y0
    dist = math.hypot(dx, dy)
    if dist < 1.0:
        return [end]

    if n is None:
        n = max(12, min(90, int(dist / 8)))

    # Perpendicular unit vector; bow the curve to one random side.
    px, py = (-dy / dist, dx / dist)
    bow = dist * r.uniform(0.06, 0.22) * r.choice((-1.0, 1.0))
    c1 = (x0 + dx * r.uniform(0.20, 0.40) + px * bow,
          y0 + dy * r.uniform(0.20, 0.40) + py * bow)
    c2 = (x0 + dx * r.uniform(0.60, 0.85) + px * bow * r.uniform(0.2, 0.7),
          y0 + dy * r.uniform(0.60, 0.85) + py * bow * r.uniform(0.2, 0.7))

    pts: list[tuple[float, float]] = []
    for i in range(1, n + 1):
        t = _smoothstep(i / n)
        mt = 1.0 - t
        x = (mt ** 3) * x0 + 3 * (mt ** 2) * t * c1[0] + 3 * mt * (t ** 2) * c2[0] + (t ** 3) * x1
        y = (mt ** 3) * y0 + 3 * (mt ** 2) * t * c1[1] + 3 * mt * (t ** 2) * c2[1] + (t ** 3) * y1
        # Hand tremor, fading out near the target so the landing is precise.
        fade = (1.0 - i / n)
        x += r.gauss(0, 0.9) * fade
        y += r.gauss(0, 0.9) * fade
        pts.append((x, y))
    pts[-1] = (x1, y1)
    return pts


def click_point_in_box(
    box_pts: tuple[float, float, float, float], rng: Optional[random.Random] = None
) -> tuple[float, float]:
    """Random landing point inside the central ~55% of a box (clipped
    Gaussian), so repeated runs never click the same pixel."""
    r = rng or random
    x, y, w, h = box_pts
    cx, cy = x + w / 2, y + h / 2
    sx = max(w * 0.14, 1.0)
    sy = max(h * 0.14, 1.0)
    px = min(max(r.gauss(cx, sx), x + w * 0.22), x + w * 0.78)
    py = min(max(r.gauss(cy, sy), y + h * 0.22), y + h * 0.78)
    return (px, py)


def overshoot_point(
    end: tuple[float, float], start: tuple[float, float], rng: Optional[random.Random] = None
) -> tuple[float, float]:
    """A point a few px past the target along the travel direction."""
    r = rng or random
    dx, dy = end[0] - start[0], end[1] - start[1]
    d = math.hypot(dx, dy) or 1.0
    k = r.uniform(5.0, 16.0) / d
    return (end[0] + dx * k, end[1] + dy * k)


# ======================================================================
# Quartz event layer (macOS only)
# ======================================================================

# US-ANSI virtual keycodes for hotkeys (typing uses unicode events instead).
KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8,
    "v": 9, "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25,
    "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33,
    "i": 34, "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42,
    ",": 43, "/": 44, "n": 45, "m": 46, ".": 47, "`": 50,
    "enter": 36, "return": 36, "tab": 48, "space": 49, "delete": 51,
    "backspace": 51, "esc": 53, "escape": 53, "f1": 122, "f2": 120,
    "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
}

MODIFIER_KEYCODES = {"cmd": 55, "command": 55, "shift": 56, "alt": 58,
                     "option": 58, "ctrl": 59, "control": 59}


def _modifier_flag(name: str):
    import Quartz
    return {
        "cmd": Quartz.kCGEventFlagMaskCommand, "command": Quartz.kCGEventFlagMaskCommand,
        "shift": Quartz.kCGEventFlagMaskShift,
        "alt": Quartz.kCGEventFlagMaskAlternate, "option": Quartz.kCGEventFlagMaskAlternate,
        "ctrl": Quartz.kCGEventFlagMaskControl, "control": Quartz.kCGEventFlagMaskControl,
    }[name]


class HumanInput:
    """Posts humanized mouse/keyboard events. All coordinates in POINTS."""

    def __init__(self, should_stop: Optional[Callable[[], bool]] = None,
                 corner_failsafe: bool = True):
        self.should_stop = should_stop or (lambda: False)
        self.corner_failsafe = corner_failsafe
        self._screen_w: Optional[float] = None

    # ---- plumbing ------------------------------------------------------
    def cursor_pos(self) -> tuple[float, float]:
        import Quartz
        ev = Quartz.CGEventCreate(None)
        p = Quartz.CGEventGetLocation(ev)
        return (p.x, p.y)

    def _screen_width(self) -> float:
        if self._screen_w is None:
            from .capture import screen_size_pts
            self._screen_w = screen_size_pts()[0]
        return self._screen_w

    def _check_abort(self):
        if self.should_stop():
            raise AbortRequested("收到停止指令")
        if not self.corner_failsafe:
            return
        x, y = self.cursor_pos()
        c = config.FAILSAFE_CORNER_PX
        if x >= self._screen_width() - c and y <= c:
            raise AbortRequested("鼠标移到了屏幕右上角，紧急停止")

    def _post_mouse(self, etype, x: float, y: float, button=None, click_state: int = 0):
        import Quartz
        btn = button if button is not None else Quartz.kCGMouseButtonLeft
        ev = Quartz.CGEventCreateMouseEvent(None, etype, (x, y), btn)
        if click_state:
            Quartz.CGEventSetIntegerValueField(
                ev, Quartz.kCGMouseEventClickState, click_state
            )
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)

    def _sleep(self, seconds: float):
        """Sleep in small slices so stop/failsafe stay responsive."""
        end = time.monotonic() + seconds
        while True:
            self._check_abort()
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, 0.04))

    # ---- mouse ---------------------------------------------------------
    def _glide(self, dest: tuple[float, float], target_w: float, dragging: bool = False):
        import Quartz
        start = self.cursor_pos()
        path = bezier_path(start, dest)
        dist = math.hypot(dest[0] - start[0], dest[1] - start[1])
        duration = move_duration(dist, target_w)
        if len(path) <= 1:
            etype = Quartz.kCGEventLeftMouseDragged if dragging else Quartz.kCGEventMouseMoved
            self._post_mouse(etype, dest[0], dest[1])
            return
        dt = duration / len(path)
        etype = Quartz.kCGEventLeftMouseDragged if dragging else Quartz.kCGEventMouseMoved
        corner_x = self._screen_width() - config.FAILSAFE_CORNER_PX - 2.0
        for (x, y) in path:
            self._check_abort()
            # Keep the path itself out of the failsafe corner (top-right).
            fx = min(x, corner_x) if y <= config.FAILSAFE_CORNER_PX + 2 else x
            self._post_mouse(etype, fx, y)
            time.sleep(max(dt * random.uniform(0.7, 1.3), 0.002))

    def move_to(self, dest: tuple[float, float], target_w: float = 24.0):
        start = self.cursor_pos()
        dist = math.hypot(dest[0] - start[0], dest[1] - start[1])
        # Long moves occasionally overshoot a little and settle back.
        if dist > 420 and random.random() < 0.35:
            self._glide(overshoot_point(dest, start), target_w)
            self._sleep(random.uniform(0.05, 0.12))
            self._glide(dest, target_w)
        else:
            self._glide(dest, target_w)
        # Tiny settle pause: human hands don't click in the same millisecond.
        self._sleep(random.uniform(0.04, 0.14))

    def click(
        self,
        point: tuple[float, float],
        button: str = "left",
        count: int = 1,
        target_w: float = 24.0,
    ):
        import Quartz
        self.move_to(point, target_w)
        x, y = point
        if button == "right":
            down, up, btn = (Quartz.kCGEventRightMouseDown,
                             Quartz.kCGEventRightMouseUp,
                             Quartz.kCGMouseButtonRight)
        else:
            down, up, btn = (Quartz.kCGEventLeftMouseDown,
                             Quartz.kCGEventLeftMouseUp,
                             Quartz.kCGMouseButtonLeft)
        for i in range(1, count + 1):
            self._check_abort()
            self._post_mouse(down, x, y, btn, click_state=i)
            self._sleep(random.uniform(*config.CLICK_DWELL))
            self._post_mouse(up, x, y, btn, click_state=i)
            if i < count:
                self._sleep(random.uniform(0.06, 0.11))

    def drag(self, src: tuple[float, float], dst: tuple[float, float]):
        import Quartz
        self.move_to(src)
        self._post_mouse(Quartz.kCGEventLeftMouseDown, src[0], src[1], click_state=1)
        self._sleep(random.uniform(0.12, 0.25))
        self._glide(dst, 24.0, dragging=True)
        self._sleep(random.uniform(0.08, 0.18))
        self._post_mouse(Quartz.kCGEventLeftMouseUp, dst[0], dst[1], click_state=1)

    def scroll(self, lines: int):
        """Scroll in human-ish bursts. Positive = up, negative = down."""
        import Quartz
        remaining = abs(lines)
        sign = 1 if lines > 0 else -1
        while remaining > 0:
            self._check_abort()
            burst = min(remaining, random.randint(2, 5))
            ev = Quartz.CGEventCreateScrollWheelEvent(
                None, Quartz.kCGScrollEventUnitLine, 1, sign * burst
            )
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            remaining -= burst
            self._sleep(rand_lognorm(0.09, 0.4, 0.03, 0.4))

    # ---- keyboard ------------------------------------------------------
    def type_text(self, text: str):
        """Type unicode text (Chinese included) with human key rhythm.
        Uses CGEventKeyboardSetUnicodeString, which bypasses the input
        method — what you send is exactly what appears."""
        import Quartz
        for ch in text:
            self._check_abort()
            for key_down in (True, False):
                ev = Quartz.CGEventCreateKeyboardEvent(None, 0, key_down)
                Quartz.CGEventKeyboardSetUnicodeString(ev, len(ch), ch)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
                if key_down:
                    time.sleep(random.uniform(0.012, 0.045))
            delay = rand_lognorm(config.KEY_DELAY_MEDIAN, config.KEY_DELAY_SPREAD, 0.035, 0.5)
            if ch in "，。,. ;；\n":  # micro-pause at punctuation, like a person
                delay *= random.uniform(1.3, 2.2)
            self._sleep(delay)

    def press_key(self, key: str):
        self.hotkey([key])

    def hotkey(self, keys: Sequence[str]):
        """e.g. ["cmd","c"] or ["enter"]. Modifiers held while the main
        key is tapped, then released in reverse order."""
        import Quartz
        keys = [k.lower() for k in keys]
        mods = [k for k in keys if k in MODIFIER_KEYCODES]
        normals = [k for k in keys if k not in MODIFIER_KEYCODES]

        flags = 0
        for m in mods:
            flags |= _modifier_flag(m)

        self._check_abort()
        for m in mods:
            ev = Quartz.CGEventCreateKeyboardEvent(None, MODIFIER_KEYCODES[m], True)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            self._sleep(random.uniform(0.03, 0.09))

        for k in normals:
            code = KEYCODES.get(k)
            if code is None:
                raise ValueError(f"未知按键: {k}")
            for key_down in (True, False):
                ev = Quartz.CGEventCreateKeyboardEvent(None, code, key_down)
                if flags:
                    Quartz.CGEventSetFlags(ev, flags)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
                self._sleep(random.uniform(0.03, 0.08))

        for m in reversed(mods):
            ev = Quartz.CGEventCreateKeyboardEvent(None, MODIFIER_KEYCODES[m], False)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            self._sleep(random.uniform(0.02, 0.06))
