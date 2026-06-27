"""界面元素切分（Set-of-Mark）测试。"""
from __future__ import annotations

import numpy as np

from app.elements import Element, build_elements, detect_rect_controls, render_marked


class FakeLine:
    def __init__(self, text: str, box):
        self.text = text
        self.box_px = box


def canvas(w=800, h=600) -> np.ndarray:
    return np.full((h, w, 3), 245, dtype=np.uint8)


def test_element_center_in_points():
    el = Element(mark=1, kind="field", text="", box_px=(200.0, 100.0, 80.0, 40.0), scale=2.0)
    # 中心像素 (240,120) ÷ scale 2 = (120,60)
    assert el.center_pts == (120.0, 60.0)


def test_detect_empty_input_box():
    """没有文字的输入框（空心矩形）也要被检测到。"""
    import cv2

    img = canvas()
    # 画一个宽矩形边框，内部留空 —— 典型输入框
    cv2.rectangle(img, (120, 480), (520, 524), (120, 120, 120), 2)
    controls = detect_rect_controls(img, scale=2.0)
    # 至少有一个 box 大致覆盖这个输入框区域
    hit = [b for (_k, b) in controls if abs(b[0] - 120) < 30 and abs(b[1] - 480) < 30 and b[2] > 200]
    assert hit, f"没检测到输入框, got {controls}"


def test_build_assigns_marks_in_reading_order():
    img = canvas()
    lines = [
        FakeLine("张三", (40, 100, 60, 20)),
        FakeLine("李四", (40, 200, 60, 20)),
        FakeLine("搜索", (40, 40, 50, 20)),
    ]
    els = build_elements(img, 2.0, lines)
    texts = [e.text for e in els if e.kind == "text"]
    # 阅读顺序：搜索(40) → 张三(100) → 李四(200)
    assert texts[:3] == ["搜索", "张三", "李四"]
    # mark 连续从 1 开始
    assert [e.mark for e in els] == list(range(1, len(els) + 1))


def test_build_includes_input_box_as_element():
    import cv2

    img = canvas()
    cv2.rectangle(img, (120, 480), (520, 524), (110, 110, 110), 2)  # 输入框
    lines = [FakeLine("发送", (560, 490, 50, 24))]
    els = build_elements(img, 2.0, lines)
    kinds = {e.kind for e in els}
    assert "field" in kinds or any(e.kind == "button" for e in els)
    # 存在一个无文字、位置在底部的元素（即输入框）
    bottoms = [e for e in els if not e.text and e.box_px[1] > 400]
    assert bottoms, f"输入框没进元素表: {[(e.kind, e.text, e.box_px) for e in els]}"


def test_element_by_mark_resolution():
    els = [
        Element(mark=1, kind="text", text="张三", box_px=(0, 0, 10, 10), scale=2.0),
        Element(mark=2, kind="field", text="", box_px=(100, 200, 80, 40), scale=2.0),
    ]
    # 模拟 ctx.element_by_mark
    found = next((e for e in els if e.mark == 2), None)
    assert found is not None
    cx, cy = found.center_pts
    assert (cx, cy) == (70.0, 110.0)


def test_render_marked_returns_image():
    img = canvas(400, 300)
    els = [Element(mark=1, kind="field", text="", box_px=(50, 50, 100, 30), scale=2.0)]
    out = render_marked(img, els)
    assert out.size == (400, 300)
