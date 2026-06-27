"""提取规则执行器：OCR 文字 + 规则 → 结构化行。纯函数，可单测（不依赖屏幕）。

phase 1 支持 type=regex / type=column。

regex 规则::

    {"type": "regex",
     "pattern": "阅读\\s*(?P<read>[\\d.]+).*?赞\\s*(?P<like>\\d+)",
     "region_norm": [x, y, w, h],   # 可选，限定在归一化区域(0..1，逻辑点)内的文字
     "fields": ["read", "like"]}    # 无命名组时按顺序给组命名

column 规则（按列分栏，每个视觉行一条）::

    {"type": "column",
     "columns": [{"name":"title","x_lo":0,"x_hi":900},
                 {"name":"salary","x_lo":900,"x_hi":1400}],
     "y_tol": 18}                   # x 为屏幕**像素**带

返回 [ {字段: 值}, ... ]。
"""
from __future__ import annotations

import re
from typing import Optional


def _in_region(box: list[float], scale: float, region_norm: list[float],
               screen_wh: Optional[tuple[float, float]]) -> bool:
    if not region_norm or not screen_wh:
        return True
    sw, sh = screen_wh
    if sw <= 0 or sh <= 0:
        return True
    x = (box[0] / scale) / sw
    y = (box[1] / scale) / sh
    rx, ry, rw, rh = region_norm
    return rx <= x <= rx + rw and ry <= y <= ry + rh


def _visual_rows(texts: list[dict], y_tol: float) -> list[list[dict]]:
    rows: list[list[dict]] = []
    for t in sorted(texts, key=lambda t: t["box"][1]):
        y = t["box"][1]
        if rows and abs(y - rows[-1][0]["box"][1]) < y_tol:
            rows[-1].append(t)
        else:
            rows.append([t])
    for r in rows:
        r.sort(key=lambda t: t["box"][0])
    return rows


def apply_rule(texts: list[dict], scale: float, rule: dict,
               screen_wh: Optional[tuple[float, float]] = None) -> list[dict]:
    rtype = rule.get("type", "regex")

    if rtype == "regex":
        pat = re.compile(rule["pattern"])
        fields = rule.get("fields")
        region = rule.get("region_norm")
        rows: list[dict] = []
        for t in texts:
            if region and not _in_region(t["box"], scale, region, screen_wh):
                continue
            m = pat.search(t.get("text", ""))
            if not m:
                continue
            if m.groupdict():
                rows.append(dict(m.groupdict()))
            elif fields:
                rows.append({f: g for f, g in zip(fields, m.groups())})
            else:
                rows.append({"match": m.group(0)})
        return rows

    if rtype == "column":
        cols = rule.get("columns", [])
        y_tol = rule.get("y_tol", 18)
        region = rule.get("region_norm")
        kept = [t for t in texts
                if not region or _in_region(t["box"], scale, region, screen_wh)]
        out: list[dict] = []
        for vrow in _visual_rows(kept, y_tol):
            row: dict = {}
            for c in cols:
                parts = [t["text"].strip() for t in vrow
                         if c["x_lo"] <= t["box"][0] < c["x_hi"] and t["text"].strip()]
                row[c["name"]] = " ".join(parts)
            if any(v for v in row.values()):
                out.append(row)
        return out

    return []
