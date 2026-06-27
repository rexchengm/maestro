"""Finding a target on screen.

Strategy (in priority order):
1. TEXT  — OCR the screen, fuzzy-match the recorded text. Robust against
   resolution, scaling, theme and window position changes.
2. IMAGE — multi-scale template matching with the small crop saved at
   record time. Catches icon-only buttons and OCR misses. The recorded
   screen scale is stored, so we search the most likely scale ratio first.

When several texts match equally (e.g. two "确定" buttons), candidates are
ordered by distance to where the element was at record time (normalized
coordinates), and the step's `index` picks among them.
"""
from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Optional

import numpy as np

from . import config
from .capture import Screenshot
from .ocr import OcrLine, substring_box_px


# ---------------------------------------------------------------------
# text matching
# ---------------------------------------------------------------------

def normalize_text(s: str) -> str:
    """NFKC (full-width -> half-width), casefold, strip all whitespace."""
    s = unicodedata.normalize("NFKC", s)
    return "".join(s.split()).casefold()


def text_match_score(target: str, candidate: str) -> float:
    t, c = normalize_text(target), normalize_text(candidate)
    if not t or not c:
        return 0.0
    if t == c:
        return 1.0
    if t in c:
        # Substring hit; slight penalty the more surrounding noise there is.
        return 0.93 * (0.7 + 0.3 * len(t) / len(c))
    return SequenceMatcher(None, t, c).ratio() * 0.8


@dataclass
class TextHit:
    line: OcrLine
    score: float
    box_px: tuple[float, float, float, float]  # box of the *target* substring


def find_text(
    target: str,
    lines: list[OcrLine],
    shot: Screenshot,
    threshold: float = config.TEXT_MATCH_THRESHOLD,
    prefer_center_norm: Optional[tuple[float, float]] = None,
    region_norm: Optional[tuple[float, float, float, float]] = None,
    index: int = 0,
) -> Optional[TextHit]:
    hits: list[TextHit] = []
    t_norm = normalize_text(target)

    for line in lines:
        score = text_match_score(target, line.text)
        if score < threshold:
            continue
        box = line.box_px
        # If the target is a substring of a longer line, narrow the box to
        # just the matched words so the click lands on the right button.
        c_norm = normalize_text(line.text)
        if t_norm != c_norm and t_norm in c_norm:
            idx = _raw_index_of(line.text, target)
            if idx is not None:
                sub = substring_box_px(line, idx[0], idx[1], shot)
                if sub and sub[2] > 2 and sub[3] > 2:
                    box = sub
        hits.append(TextHit(line=line, score=score, box_px=box))

    if region_norm is not None:
        rx, ry, rw, rh = region_norm
        def inside(h: TextHit) -> bool:
            cx = (h.box_px[0] + h.box_px[2] / 2) / shot.width_px
            cy = (h.box_px[1] + h.box_px[3] / 2) / shot.height_px
            return rx <= cx <= rx + rw and ry <= cy <= ry + rh
        hits = [h for h in hits if inside(h)]

    if not hits:
        return None

    def sort_key(h: TextHit):
        d = 0.0
        if prefer_center_norm is not None:
            cx = (h.box_px[0] + h.box_px[2] / 2) / shot.width_px
            cy = (h.box_px[1] + h.box_px[3] / 2) / shot.height_px
            d = math.hypot(cx - prefer_center_norm[0], cy - prefer_center_norm[1])
        return (-round(h.score, 2), d)

    hits.sort(key=sort_key)
    return hits[min(index, len(hits) - 1)]


def _raw_index_of(haystack: str, needle: str) -> Optional[tuple[int, int]]:
    """Locate `needle` inside the RAW ocr string (Vision ranges refer to the
    raw string), tolerating case and surrounding spaces."""
    h = haystack.casefold()
    n = "".join(needle.split()).casefold()
    if not n:
        return None
    # direct hit first
    i = h.find(needle.casefold())
    if i >= 0:
        return (i, len(needle))
    # tolerate whitespace inside the haystack between needle chars
    pos = 0
    for start in range(len(h)):
        if h[start] != n[0]:
            continue
        pos, j = start, 0
        while pos < len(h) and j < len(n):
            if h[pos] == n[j]:
                j += 1
                pos += 1
            elif h[pos].isspace():
                pos += 1
            else:
                break
        if j == len(n):
            return (start, pos - start)
    return None


# ---------------------------------------------------------------------
# template (image) matching
# ---------------------------------------------------------------------

@dataclass
class TemplateHit:
    box_px: tuple[float, float, float, float]
    score: float
    scale_used: float
    channel: str = "gray"   # "gray" or "grad"(梯度通道，抗选中态/明暗反转)


def _grad_mag(img: np.ndarray) -> np.ndarray:
    """Gradient magnitude image: keeps edges, drops absolute colors.

    UI elements often flip contrast between states (white-on-green when a
    chat row is selected vs black-on-white when it isn't). Plain
    correlation goes NEGATIVE on inverted contrast; gradient magnitude is
    unsigned, so the same shapes still match."""
    import cv2

    gx = cv2.Sobel(img, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(img, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    out = cv2.normalize(mag, None, 0, 255, cv2.NORM_MINMAX)
    return out.astype(np.uint8)


def _match_channel(
    screen: np.ndarray,
    template: np.ndarray,
    expected_ratio: float,
    good_enough: float,
) -> Optional[TemplateHit]:
    """Multi-scale normalized correlation on one channel; returns the best
    candidate regardless of threshold (caller decides)."""
    import cv2

    best: Optional[TemplateHit] = None
    th, tw = template.shape[:2]
    sh, sw = screen.shape[:2]

    for mult in (1.0, 0.95, 1.05, 0.90, 1.10, 0.85, 1.15, 0.80, 1.25):
        ratio = expected_ratio * mult
        nw, nh = int(tw * ratio), int(th * ratio)
        if nw < 8 or nh < 8 or nw >= sw or nh >= sh:
            continue
        tpl = cv2.resize(template, (nw, nh), interpolation=cv2.INTER_AREA)
        res = cv2.matchTemplate(screen, tpl, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if best is None or max_val > best.score:
            best = TemplateHit(
                box_px=(float(max_loc[0]), float(max_loc[1]), float(nw), float(nh)),
                score=float(max_val),
                scale_used=ratio,
            )
        if max_val >= good_enough:
            break  # good enough, stop early
    return best


def match_template(
    screen_gray: np.ndarray,
    template_gray: np.ndarray,
    expected_ratio: float = 1.0,
    threshold: float = config.TEMPLATE_MATCH_THRESHOLD,
) -> Optional[TemplateHit]:
    """Multi-scale template matching, two channels:

    1. grayscale correlation (precise when the element looks the same);
    2. gradient-magnitude correlation — robust to selection highlights,
       theme/background color changes and contrast inversion.

    `expected_ratio` = current_screen_scale / recorded_screen_scale, so a
    template recorded on a 2x Retina screen still matches on a 1x screen.
    """
    best = _match_channel(screen_gray, template_gray, expected_ratio, threshold + 0.05)
    if best is not None and best.score >= threshold:
        return best

    g_thr = config.GRAD_TEMPLATE_MATCH_THRESHOLD
    g_best = _match_channel(
        _grad_mag(screen_gray), _grad_mag(template_gray), expected_ratio, g_thr + 0.1
    )
    if g_best is not None and g_best.score >= g_thr:
        g_best.channel = "grad"
        return g_best
    return None


def match_template_near(
    screen_gray: np.ndarray,
    template_gray: np.ndarray,
    center_norm: tuple[float, float],
    expected_ratio: float = 1.0,
    threshold: float = config.TEMPLATE_MATCH_THRESHOLD,
    region_frac: float = 0.28,
) -> Optional[TemplateHit]:
    """Template matching constrained to a window around the recorded
    position — faster and much less likely to hit a lookalike elsewhere.
    Falls back to full-screen matching when the local search misses."""
    sh, sw = screen_gray.shape[:2]
    cx, cy = center_norm[0] * sw, center_norm[1] * sh
    rw, rh = sw * region_frac, sh * region_frac
    x0 = max(0, int(cx - rw))
    y0 = max(0, int(cy - rh))
    x1 = min(sw, int(cx + rw))
    y1 = min(sh, int(cy + rh))

    if x1 - x0 > 20 and y1 - y0 > 20:
        local = match_template(
            screen_gray[y0:y1, x0:x1], template_gray, expected_ratio, threshold
        )
        if local is not None:
            return TemplateHit(
                box_px=(local.box_px[0] + x0, local.box_px[1] + y0,
                        local.box_px[2], local.box_px[3]),
                score=local.score,
                scale_used=local.scale_used,
                channel=local.channel,
            )
    return match_template(screen_gray, template_gray, expected_ratio, threshold)


# ---------------------------------------------------------------------
# screen text collection — turns a region of screen into an array
# ---------------------------------------------------------------------

def collect_text_items(
    lines: list[OcrLine],
    img_w: int,
    img_h: int,
    region_norm: Optional[tuple[float, float, float, float]] = None,
    exclude: str = "",
) -> list[tuple[str, tuple[float, float, float, float]]]:
    """把屏幕（某区域内）OCR 出的文字整理成有序数组。

    - 按从上到下、从左到右排序（即列表的自然顺序）；
    - `exclude`：逗号分隔的关键词，命中即剔除（用来过滤时间戳、消息预览等）；
    - 同名条目去重（保留第一个）。
    返回 [(text, box_px), ...]。
    """
    ex = [e.strip() for e in (exclude or "").replace("，", ",").split(",") if e.strip()]
    out: list[tuple[str, tuple[float, float, float, float]]] = []
    seen: set[str] = set()
    for line in sorted(lines, key=lambda l: (l.box_px[1], l.box_px[0])):
        text = line.text.strip()
        if not text:
            continue
        cx = line.box_px[0] + line.box_px[2] / 2
        cy = line.box_px[1] + line.box_px[3] / 2
        if region_norm is not None:
            rx, ry, rw, rh = region_norm
            if not (rx <= cx / img_w <= rx + rw and ry <= cy / img_h <= ry + rh):
                continue
        if any(e in text for e in ex):
            continue
        key = normalize_text(text)
        if key in seen:
            continue
        seen.add(key)
        out.append((text, line.box_px))
    return out


# ---------------------------------------------------------------------
# unread badge (red dot) detection — closes the "new message" loop
# ---------------------------------------------------------------------

def find_unread_badges(
    image_rgb: np.ndarray,
    scale: float = 2.0,
    region_norm: Optional[tuple[float, float, float, float]] = None,
) -> list[tuple[float, float, float, float]]:
    """Detect red notification badges (WeChat / Dock style).

    Looks for small, saturated red blobs that are roughly circular or
    pill-shaped ("99+"). Returns pixel boxes sorted top-to-bottom, so
    match_index=0 is the topmost unread conversation.

    Robustness:
    - macOS window "traffic light" close buttons are also small red dots —
      excluded by spotting the yellow button sitting right next to them;
    - `region_norm` ([x,y,w,h], 0..1) restricts the search, e.g. to the
      WeChat conversation list, so red favicons in a bookmark bar or red
      dots elsewhere can't interfere.
    """
    import cv2

    hsv = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2HSV)
    # Saturated red lives at both ends of the hue circle (放宽到偏暗/偏淡的红).
    m1 = cv2.inRange(hsv, (0, 90, 110), (10, 255, 255))
    m2 = cv2.inRange(hsv, (168, 90, 110), (180, 255, 255))
    red = cv2.morphologyEx(m1 | m2, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    # 黄色：用来识别窗口左上角的"红绿灯"按钮组（红点右边紧挨着黄点）
    yellow = cv2.inRange(hsv, (12, 90, 140), (40, 255, 255))

    img_h, img_w = red.shape[:2]
    min_h = 4.5 * scale     # badges are ~6–24 pt tall
    max_h = 26.0 * scale

    def blobs(mask: np.ndarray) -> list[tuple[float, float, float, float, float]]:
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        found = []
        for c in contours:
            x, y, w, h = cv2.boundingRect(c)
            if min_h <= h <= max_h and 0.6 <= w / max(h, 1) <= 3.2:
                found.append((float(x), float(y), float(w), float(h), float(cv2.contourArea(c))))
        return found

    def contours_of(mask: np.ndarray):
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        return contours

    yellows = blobs(yellow)
    out: list[tuple[float, float, float, float]] = []
    for c in contours_of(red):
        bx, by, bw, bh = cv2.boundingRect(c)
        x, y, w, h = float(bx), float(by), float(bw), float(bh)
        if not (min_h <= h <= max_h and 0.6 <= w / max(h, 1) <= 3.2):
            continue
        area = float(cv2.contourArea(c))
        if area < 0.45 * w * h:           # must be a filled blob, not an outline
            continue
        cx, cy = x + w / 2, y + h / 2

        # —— 形状规整度：徽章是规则的圆 / 胶囊，照片色块边缘不规则 ——
        hull = cv2.convexHull(c)
        hull_area = float(cv2.contourArea(hull))
        if hull_area <= 0 or area / hull_area < 0.85:   # 凸度
            continue
        if w / h < 1.4:  # 圆形徽章要求圆度（胶囊形跳过）
            peri = float(cv2.arcLength(c, True))
            circularity = 4.0 * math.pi * area / (peri * peri) if peri > 0 else 0.0
            if circularity < 0.55:
                continue
            # 圆的外接矩形填充率 ≈ π/4≈0.785；实心方块/圆角方图标 ≈ 0.9+
            # —— 这一条把书签栏的方形红色 favicon、纯红方头像挡在外面
            if area / (w * h) > 0.88:
                continue

        # —— 颜色均匀性：徽章是单一实心红；头像照片里的红是渐变的 ——
        sub_mask = red[by : by + bh, bx : bx + bw] > 0
        sub_hsv = hsv[by : by + bh, bx : bx + bw]
        s_vals = sub_hsv[..., 1][sub_mask].astype(np.float32)
        v_vals = sub_hsv[..., 2][sub_mask].astype(np.float32)
        if v_vals.size == 0:
            continue
        if float(np.std(v_vals)) > 30.0 or float(np.std(s_vals)) > 45.0:
            continue

        # 红绿灯排除：同排右侧 0.8h~3h 处有大小相近的黄点 → 是窗口按钮
        is_traffic_light = any(
            abs((yy + yh / 2) - cy) < h * 0.6
            and 0.8 * h < (yx + yw / 2) - cx < 3.0 * h
            and 0.5 < yh / h < 2.0
            for (yx, yy, yw, yh, _ya) in yellows
        )
        if is_traffic_light:
            continue

        if region_norm is not None:
            rx, ry, rw, rh = region_norm
            if not (rx <= cx / img_w <= rx + rw and ry <= cy / img_h <= ry + rh):
                continue

        out.append((x, y, w, h))
    out.sort(key=lambda b: (b[1], b[0]))
    return out
