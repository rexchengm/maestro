"""Tests for list loops, variable substitution and unread-badge detection."""
from __future__ import annotations

import numpy as np

from app.automation import parse_loop_list, substitute_vars
from app.matcher import find_unread_badges


# ---------------------------------------------------------------------
# variables & loop list
# ---------------------------------------------------------------------

def test_substitute_vars_replaces_all_placeholders() -> None:
    variables = {"item": "张三", "index": "2"}
    assert substitute_vars("给{{item}}发第{{index}}条", variables) == "给张三发第2条"
    assert substitute_vars("{{item}}{{item}}", variables) == "张三张三"


def test_substitute_vars_keeps_text_without_placeholders() -> None:
    assert substitute_vars("确定", {"item": "x"}) == "确定"
    assert substitute_vars(None, {"item": "x"}) is None
    assert substitute_vars("", {"item": "x"}) == ""


def test_parse_loop_list_strips_blanks() -> None:
    raw = "  张三  \n\n李四\n   \n王五\n"
    assert parse_loop_list(raw) == ["张三", "李四", "王五"]
    assert parse_loop_list("") == []
    assert parse_loop_list(None or "") == []


# ---------------------------------------------------------------------
# unread badge detection
# ---------------------------------------------------------------------

def _canvas(w: int = 600, h: int = 800) -> np.ndarray:
    """Light sidebar-like background."""
    img = np.full((h, w, 3), 245, dtype=np.uint8)
    return img


def _draw_badge(img: np.ndarray, cx: int, cy: int, r: int) -> None:
    """Filled WeChat-red circle."""
    import cv2

    cv2.circle(img, (cx, cy), r, (250, 60, 50), -1)  # RGB red


def test_finds_badges_sorted_top_to_bottom() -> None:
    img = _canvas()
    _draw_badge(img, 500, 400, 16)   # second conversation
    _draw_badge(img, 500, 120, 16)   # first conversation
    badges = find_unread_badges(img, scale=2.0)
    assert len(badges) == 2
    # sorted by y: the badge at y~120 comes first
    assert badges[0][1] < badges[1][1]
    x, y, w, h = badges[0]
    assert abs((x + w / 2) - 500) <= 3
    assert abs((y + h / 2) - 120) <= 3


def test_ignores_big_red_areas_and_dark_red_text() -> None:
    import cv2

    img = _canvas()
    # A huge red banner — not a badge.
    cv2.rectangle(img, (0, 0), (599, 90), (250, 60, 50), -1)
    # A thin red underline — wrong aspect.
    cv2.rectangle(img, (100, 700), (400, 706), (250, 60, 50), -1)
    badges = find_unread_badges(img, scale=2.0)
    assert badges == []


def test_detects_pill_shaped_99_plus_badge() -> None:
    import cv2

    img = _canvas()
    # Pill: rectangle + rounded ends, 56x30 px (aspect ~1.9)
    cv2.rectangle(img, (487, 305), (529, 335), (250, 60, 50), -1)
    cv2.circle(img, (487, 320), 15, (250, 60, 50), -1)
    cv2.circle(img, (529, 320), 15, (250, 60, 50), -1)
    badges = find_unread_badges(img, scale=2.0)
    assert len(badges) == 1


def test_excludes_window_traffic_lights() -> None:
    """窗口左上角的红绿灯按钮（红点右边紧挨黄点）不能当成未读红点。"""
    import cv2

    img = _canvas()
    # 红绿灯组：红(30,30) 黄(70,30) 绿(110,30)，半径 12
    cv2.circle(img, (30, 30), 12, (255, 95, 87), -1)    # macOS close red
    cv2.circle(img, (70, 30), 12, (254, 188, 46), -1)   # yellow
    cv2.circle(img, (110, 30), 12, (40, 200, 64), -1)   # green
    # 真正的未读红点在下方，旁边没有黄点
    _draw_badge(img, 500, 400, 16)

    badges = find_unread_badges(img, scale=2.0)
    assert len(badges) == 1
    x, y, w, h = badges[0]
    assert abs((y + h / 2) - 400) <= 3   # 只剩真红点


def test_rejects_photo_gradient_red_blob() -> None:
    """用户头像照片里的红橙色晚霞（渐变）不能当成红点。"""
    import cv2

    img = _canvas()
    # 渐变红色圆：亮度从 120 渐变到 255（照片质感）
    for r in range(16, 0, -1):
        v = min(255, 120 + int((16 - r) * 9))
        cv2.circle(img, (100, 100), r, (v, 40, 35), -1)
    # 旁边一个真徽章
    _draw_badge(img, 500, 300, 16)

    badges = find_unread_badges(img, scale=2.0)
    assert len(badges) == 1
    x, y, w, h = badges[0]
    assert abs((y + h / 2) - 300) <= 3


def test_rejects_solid_red_square_icon() -> None:
    """书签栏的方形红色 favicon / 纯红方形头像不能当成红点。"""
    import cv2

    img = _canvas()
    cv2.rectangle(img, (84, 84), (116, 116), (250, 60, 50), -1)  # 32x32 实心方块
    _draw_badge(img, 500, 300, 16)

    badges = find_unread_badges(img, scale=2.0)
    assert len(badges) == 1
    x, y, w, h = badges[0]
    assert abs((y + h / 2) - 300) <= 3


def test_region_norm_filters_outside_badges() -> None:
    """限定搜索区域后，区域外的红点（如书签栏图标）被忽略。"""
    img = _canvas(600, 800)
    _draw_badge(img, 300, 50, 14)    # 顶部（模拟书签栏图标）
    _draw_badge(img, 100, 400, 14)   # 左侧会话列表里

    # 只搜左半边中部
    region = (0.0, 0.25, 0.5, 0.6)
    badges = find_unread_badges(img, scale=2.0, region_norm=region)
    assert len(badges) == 1
    x, y, w, h = badges[0]
    assert abs((y + h / 2) - 400) <= 3
