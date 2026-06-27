"""Text detection via the native macOS Vision framework.

Why Vision instead of Tesseract/PaddleOCR:
- ships with macOS, zero model download, hardware accelerated;
- excellent simplified/traditional Chinese + English recognition;
- returns precise bounding boxes, including per-substring boxes, which we
  need when one OCR line contains several buttons ("取消  确定").

All boxes returned by this module are in screenshot *pixels* with origin
at the top-left (Vision's normalized bottom-left boxes are converted).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from . import config
from .capture import Screenshot


@dataclass
class OcrLine:
    text: str
    confidence: float
    box_px: tuple[float, float, float, float]   # x, y, w, h (top-left origin)
    _candidate: Any = None                       # VNRecognizedText, for substring boxes

    def center_px(self) -> tuple[float, float]:
        x, y, w, h = self.box_px
        return (x + w / 2, y + h / 2)


def _vn_box_to_px(bb, w_px: int, h_px: int) -> tuple[float, float, float, float]:
    """Vision boxes are normalized with origin at BOTTOM-left."""
    x = bb.origin.x * w_px
    y = (1.0 - bb.origin.y - bb.size.height) * h_px
    return (x, y, bb.size.width * w_px, bb.size.height * h_px)


def recognize(shot: Screenshot, fast: bool = False) -> list[OcrLine]:
    """Run OCR on a screenshot. Returns one OcrLine per recognized line."""
    import Vision

    if shot.cg_image is not None:
        handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(
            shot.cg_image, {}
        )
    else:
        # Screenshot loaded from disk: go through PNG bytes.
        import io
        from PIL import Image
        from Foundation import NSData

        buf = io.BytesIO()
        Image.fromarray(shot.image).save(buf, format="PNG")
        data = NSData.dataWithBytes_length_(buf.getvalue(), len(buf.getvalue()))
        handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, {})

    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(
        Vision.VNRequestTextRecognitionLevelFast
        if fast
        else Vision.VNRequestTextRecognitionLevelAccurate
    )
    request.setUsesLanguageCorrection_(True)
    request.setRecognitionLanguages_(config.OCR_LANGUAGES)

    ok, err = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError(f"Vision OCR 执行失败: {err}")

    lines: list[OcrLine] = []
    for obs in request.results() or []:
        cands = obs.topCandidates_(1)
        if not cands or not len(cands):
            continue
        cand = cands[0]
        text = str(cand.string()).strip()
        if not text:
            continue
        lines.append(
            OcrLine(
                text=text,
                confidence=float(cand.confidence()),
                box_px=_vn_box_to_px(obs.boundingBox(), shot.width_px, shot.height_px),
                _candidate=cand,
            )
        )
    return lines


def substring_box_px(
    line: OcrLine, start: int, length: int, shot: Screenshot
) -> Optional[tuple[float, float, float, float]]:
    """Box of a substring inside an OCR line (e.g. just "确定" out of
    "取消 确定"). Returns None if Vision cannot resolve it."""
    if line._candidate is None or length <= 0:
        return None
    try:
        from Foundation import NSMakeRange

        rng = NSMakeRange(start, length)
        rect_obs, err = line._candidate.boundingBoxForRange_error_(rng, None)
        if rect_obs is None:
            return None
        return _vn_box_to_px(rect_obs.boundingBox(), shot.width_px, shot.height_px)
    except Exception:
        return None
