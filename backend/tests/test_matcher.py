"""Tests for text fuzzy matching and multi-scale template matching."""
from __future__ import annotations

import numpy as np

from app.capture import Screenshot
from app.matcher import (
    find_text,
    match_template,
    normalize_text,
    text_match_score,
)
from app.ocr import OcrLine


def shot(width_px: int = 1000, height_px: int = 600, scale: float = 2.0) -> Screenshot:
    return Screenshot(
        image=np.zeros((height_px, width_px, 3), dtype=np.uint8),
        width_px=width_px,
        height_px=height_px,
        width_pts=width_px / scale,
        height_pts=height_px / scale,
        scale=scale,
    )


def line(text: str, box: tuple[float, float, float, float], conf: float = 0.95) -> OcrLine:
    return OcrLine(text=text, confidence=conf, box_px=box)


# ---------------------------------------------------------------------
# text normalization & scoring
# ---------------------------------------------------------------------

def test_normalize_strips_spaces_case_and_fullwidth() -> None:
    assert normalize_text("Ａ Ｂ　ｃ") == "abc"
    assert normalize_text(" 确 定 ") == "确定"


def test_exact_match_scores_highest() -> None:
    assert text_match_score("确定", "确定") == 1.0
    assert text_match_score("OK", "ok") == 1.0
    assert text_match_score("确定", "确 定") == 1.0  # OCR 空格容忍


def test_substring_match_beats_fuzzy() -> None:
    sub = text_match_score("确定", "取消 确定")
    fuzzy = text_match_score("登录", "登陆")
    assert sub > 0.7
    assert sub > fuzzy


# ---------------------------------------------------------------------
# find_text: choosing among candidates
# ---------------------------------------------------------------------

def test_find_text_picks_exact_over_fuzzy() -> None:
    s = shot()
    lines = [line("确定取消", (10, 10, 120, 20)), line("确定", (10, 300, 60, 20))]
    hit = find_text("确定", lines, s)
    assert hit is not None
    assert hit.line.text == "确定"


def test_find_text_prefers_recorded_position_on_ties() -> None:
    s = shot(1000, 600)
    top = line("确定", (100, 50, 60, 20))
    bottom = line("确定", (100, 500, 60, 20))
    # recorded near the bottom one -> bottom wins
    hit = find_text("确定", [top, bottom], s, prefer_center_norm=(0.13, 0.85))
    assert hit is not None
    assert hit.box_px == bottom.box_px


def test_find_text_index_selects_second_candidate() -> None:
    s = shot(1000, 600)
    top = line("确定", (100, 50, 60, 20))
    bottom = line("确定", (100, 500, 60, 20))
    first = find_text("确定", [top, bottom], s, prefer_center_norm=(0.13, 0.85), index=0)
    second = find_text("确定", [top, bottom], s, prefer_center_norm=(0.13, 0.85), index=1)
    assert first is not None and second is not None
    assert first.box_px != second.box_px


def test_find_text_returns_none_below_threshold() -> None:
    s = shot()
    assert find_text("导出报表", [line("完全无关", (0, 0, 50, 20))], s) is None


# ---------------------------------------------------------------------
# template matching
# ---------------------------------------------------------------------

def _patterned(h: int, w: int) -> np.ndarray:
    # 非周期纹理：纯线性渐变（不取模，避免自相似导致多处等高相关）
    ys, xs = np.mgrid[0:h, 0:w]
    base = (xs.astype(np.float32) / max(w - 1, 1) * 120 + ys.astype(np.float32) / max(h - 1, 1) * 120)
    return np.clip(base, 0, 255).astype(np.uint8)


def _with_marker(h: int, w: int, mx: int, my: int) -> np.ndarray:
    """渐变底 + 在 (mx,my) 放一个独特的小标记块，使匹配位置唯一。"""
    import cv2

    img = _patterned(h, w)
    cv2.rectangle(img, (mx + 6, my + 4), (mx + 24, my + 18), 255, -1)
    cv2.rectangle(img, (mx + 30, my + 20), (mx + 50, my + 34), 0, -1)
    cv2.circle(img, (mx + 45, my + 8), 5, 200, -1)
    return img


def test_template_match_finds_patch_at_same_scale() -> None:
    screen = _with_marker(300, 400, 200, 100)
    tpl = screen[100:140, 200:260].copy()
    hit = match_template(screen, tpl, expected_ratio=1.0)
    assert hit is not None
    assert abs(hit.box_px[0] - 200) <= 1
    assert abs(hit.box_px[1] - 100) <= 1
    assert hit.score > 0.95


def test_template_match_compensates_recorded_scale() -> None:
    """Template recorded at 2x but screen is 1x: expected_ratio=0.5 must
    still find it."""
    import cv2

    screen = _with_marker(300, 400, 200, 100)
    patch = screen[100:140, 200:260].copy()
    tpl_2x = cv2.resize(patch, (120, 80), interpolation=cv2.INTER_NEAREST)
    hit = match_template(screen, tpl_2x, expected_ratio=0.5, threshold=0.7)
    assert hit is not None
    assert abs(hit.box_px[0] - 200) <= 3
    assert abs(hit.box_px[1] - 100) <= 3


def test_template_match_rejects_garbage() -> None:
    screen = _patterned(300, 400)
    noise = np.random.default_rng(1).integers(0, 255, size=(40, 60)).astype(np.uint8)
    assert match_template(screen, noise) is None


def test_template_matches_despite_contrast_inversion() -> None:
    """微信会话行场景：模板带绿色选中态（深底浅字），运行时未选中
    （浅底深字）——灰度相关是负的，梯度通道必须能接住。"""
    # 屏幕：浅底深色内容
    screen = np.full((300, 400), 230, dtype=np.uint8)
    screen[120:126, 210:250] = 30   # "名字"一行
    screen[132:138, 210:262] = 30   # "消息预览"一行
    screen[112:144, 204:208] = 30   # 头像边缘竖条

    # 模板：同样的形状，但明暗反转（= 选中态裁下来的样子）
    # 对应屏幕区域 (200, 108) 大小 70x44
    tpl = np.full((44, 70), 60, dtype=np.uint8)
    tpl[12:18, 10:50] = 220
    tpl[24:30, 10:62] = 220
    tpl[4:36, 4:8] = 220

    hit = match_template(screen, tpl)
    assert hit is not None
    assert hit.channel == "grad"
    assert abs(hit.box_px[0] - 200) <= 3
    assert abs(hit.box_px[1] - 108) <= 3


def test_tiny_template_returns_none_instead_of_garbage() -> None:
    """1x1 等退化模板（早期框选 bug 产物）必须直接返回未命中。"""
    screen = _patterned(300, 400)
    tiny = np.full((1, 1), 128, dtype=np.uint8)
    assert match_template(screen, tiny) is None
