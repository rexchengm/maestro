"""界面元素切分 + 编号（Set-of-Mark）。

OCR 只能找到"有文字"的东西，空输入框、纯图标按钮没有文字，AI 就看不到、
点不到。这里用计算机视觉把整屏切成一个个可交互元素，逐个编号，叠加成一张
"带标号的截图"——AI 只要回答"点几号"，我们再把编号映射回屏幕坐标点击。

元素来源（合并去重）：
1. OCR 文字框（带文字标签，最可靠）；
2. 矩形控件：边缘 → 轮廓 → 近似矩形，识别输入框 / 按钮 / 卡片；
3. 图标：小尺寸、内部纹理简单的色块。

所有 box 用屏幕"像素"坐标；center_pts 是点击用的"逻辑点"坐标。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np


@dataclass
class Element:
    mark: int
    kind: str                                  # text / field / button / icon
    text: str
    box_px: tuple[float, float, float, float]  # x, y, w, h，相对所在图（可能是裁剪图）
    scale: float = 2.0
    origin_px: tuple[float, float] = (0.0, 0.0)  # 裁剪图在整屏中的像素原点

    @property
    def center_pts(self) -> tuple[float, float]:
        """点击用的全屏逻辑坐标 = (裁剪原点 + 框中心) ÷ scale。"""
        x, y, w, h = self.box_px
        ox, oy = self.origin_px
        return ((ox + x + w / 2) / self.scale, (oy + y + h / 2) / self.scale)

    def brief(self) -> str:
        cx, cy = self.center_pts
        label = self.text.strip()
        if label:
            return f'{self.mark}: [{self.kind}] "{label}" @({cx:.0f},{cy:.0f})'
        return f"{self.mark}: [{self.kind}] 无文字（可能是输入框/图标）@({cx:.0f},{cy:.0f})"


def _iou(a, b) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    iw, ih = max(0, x2 - x1), max(0, y2 - y1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    return inter / (aw * ah + bw * bh - inter)


def _contains(outer, inner, pad: float = 2.0) -> bool:
    ox, oy, ow, oh = outer
    ix, iy, iw, ih = inner
    return (ix >= ox - pad and iy >= oy - pad
            and ix + iw <= ox + ow + pad and iy + ih <= oy + oh + pad)


def detect_rect_controls(
    image_rgb: np.ndarray, scale: float
) -> list[tuple[str, tuple[float, float, float, float]]]:
    """检测矩形控件（输入框/按钮/卡片）。返回 [(kind, box_px), ...]。"""
    import cv2

    gray = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2GRAY)
    h_img, w_img = gray.shape[:2]

    # 边缘 → 闭运算把边框连起来 → 找外轮廓
    edges = cv2.Canny(gray, 40, 120)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (int(5 * scale), int(2 * scale)))
    closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(closed, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)

    min_w = 16 * scale
    min_h = 12 * scale
    max_w = 0.92 * w_img
    max_h = 0.45 * h_img
    out: list[tuple[str, tuple[float, float, float, float]]] = []
    for c in contours:
        peri = cv2.arcLength(c, True)
        approx = cv2.approxPolyDP(c, 0.04 * peri, True)
        x, y, w, h = cv2.boundingRect(approx)
        if not (min_w <= w <= max_w and min_h <= h <= max_h):
            continue
        rect_area = w * h
        if rect_area <= 0:
            continue
        # 矩形度：轮廓面积接近外接矩形
        extent = cv2.contourArea(c) / rect_area
        if extent < 0.55:
            continue
        aspect = w / h
        if aspect < 0.25 or aspect > 22:
            continue
        # 内部纹理：输入框内部干净（边缘少），按钮/卡片略多
        inner = edges[int(y + 0.2 * h):int(y + 0.8 * h), int(x + 0.05 * w):int(x + 0.95 * w)]
        density = float(inner.mean()) / 255.0 if inner.size else 1.0
        if aspect >= 2.4 and density < 0.06:
            kind = "field"          # 宽、内部干净 → 输入框/搜索框
        elif aspect <= 6 and h <= 60 * scale:
            kind = "button"
        else:
            kind = "field" if density < 0.08 else "button"
        out.append((kind, (float(x), float(y), float(w), float(h))))
    return out


def detect_icons(
    image_rgb: np.ndarray, scale: float
) -> list[tuple[str, tuple[float, float, float, float]]]:
    """检测彩色小图标（饱和色块、近似方形）。"""
    import cv2

    hsv = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2HSV)
    sat = cv2.inRange(hsv, (0, 80, 60), (180, 255, 255))
    sat = cv2.morphologyEx(sat, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(sat, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    lo = 14 * scale
    hi = 64 * scale
    out = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if lo <= w <= hi and lo <= h <= hi and 0.6 <= w / h <= 1.7:
            if cv2.contourArea(c) > 0.4 * w * h:
                out.append(("icon", (float(x), float(y), float(w), float(h))))
    return out


def build_elements(
    image_rgb: np.ndarray,
    scale: float,
    ocr_lines: list,
    region_norm: Optional[tuple[float, float, float, float]] = None,
    max_elements: int = 60,
) -> list[Element]:
    """合并 OCR + 矩形 + 图标，去重，按阅读顺序编号。

    `ocr_lines`：app.ocr.OcrLine 列表（有 .text 和 .box_px）。
    """
    h_img, w_img = image_rgb.shape[:2]
    raw: list[tuple[str, str, tuple[float, float, float, float]]] = []

    for line in ocr_lines:
        if line.text.strip():
            raw.append(("text", line.text.strip(), tuple(line.box_px)))

    for kind, box in detect_rect_controls(image_rgb, scale):
        raw.append((kind, "", box))
    for kind, box in detect_icons(image_rgb, scale):
        raw.append((kind, "", box))

    # 区域过滤
    if region_norm is not None:
        rx, ry, rw, rh = region_norm
        def in_region(b) -> bool:
            cx = (b[0] + b[2] / 2) / w_img
            cy = (b[1] + b[3] / 2) / h_img
            return rx <= cx <= rx + rw and ry <= cy <= ry + rh
        raw = [(k, t, b) for (k, t, b) in raw if in_region(b)]

    # 给无字矩形/图标贴上"包含的 OCR 文字"作为标签（如按钮上的字）
    text_items = [(t, b) for (k, t, b) in raw if k == "text"]
    enriched: list[tuple[str, str, tuple[float, float, float, float]]] = []
    for kind, text, box in raw:
        if kind == "text":
            enriched.append((kind, text, box))
            continue
        labels = [t for (t, b2) in text_items if _contains(box, b2)]
        enriched.append((kind, " ".join(labels[:3]), box))

    # 去重：高度重叠或一个完全包住另一个的，保留信息更多/更小的
    kept: list[tuple[str, str, tuple[float, float, float, float]]] = []
    # 优先级：text > field > button > icon
    prio = {"text": 0, "field": 1, "button": 2, "icon": 3}
    enriched.sort(key=lambda e: (prio.get(e[0], 9), e[2][2] * e[2][3]))
    for kind, text, box in enriched:
        dup = False
        for kk, kt, kb in kept:
            if _iou(box, kb) > 0.6:
                dup = True
                break
            # 一个无字大框完全包住一个有字小框：丢弃大框（留信息多的）
            if kind != "text" and not text and _contains(box, kb) and (box[2] * box[3]) > 1.4 * (kb[2] * kb[3]):
                dup = True
                break
        if not dup:
            kept.append((kind, text, box))

    # 阅读顺序：按行分带（y），同带按 x
    band = 22 * scale
    kept.sort(key=lambda e: (round((e[2][1]) / band), e[2][0]))
    kept = kept[:max_elements]

    return [
        Element(mark=i + 1, kind=k, text=t, box_px=b, scale=scale)
        for i, (k, t, b) in enumerate(kept)
    ]


# ---------------------------------------------------------------------
# Set-of-Mark 叠加图
# ---------------------------------------------------------------------
_PALETTE = [
    (255, 76, 76), (52, 211, 153), (96, 165, 250), (251, 191, 36),
    (167, 139, 250), (244, 114, 182), (45, 212, 191), (251, 146, 60),
]


def render_marked(image_rgb: np.ndarray, elements: list[Element]) -> "object":
    """在截图上画出每个元素的编号框，返回 PIL.Image。"""
    from PIL import Image, ImageDraw

    img = Image.fromarray(image_rgb).convert("RGB")
    draw = ImageDraw.Draw(img, "RGBA")
    for el in elements:
        x, y, w, h = el.box_px
        color = _PALETTE[el.mark % len(_PALETTE)]
        draw.rectangle([x, y, x + w, y + h], outline=color, width=2)
        tag = str(el.mark)
        tw = 9 * len(tag) + 8
        th = 18
        ty = max(0, y - th)
        draw.rectangle([x, ty, x + tw, ty + th], fill=(*color, 235))
        draw.text((x + 4, ty + 3), tag, fill=(0, 0, 0))
    return img
