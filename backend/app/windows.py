"""前台窗口边界 —— 让 AI 只看"当前这个 app 的窗口"，而不是整屏。

整屏截图又大又慢，还混着别的应用。用 CGWindowList 拿到前台应用的主窗口
矩形，只截/只打标这一块，图更小、更聚焦、模型更快更准。

返回的 bounds 是"点"坐标（逻辑坐标，原点左上，全局），和点击坐标系一致。
"""
from __future__ import annotations

from typing import Optional


def frontmost_window_bounds(app_name: Optional[str] = None) -> Optional[tuple[float, float, float, float]]:
    """返回前台应用主窗口的 (x, y, w, h)，单位为点。拿不到返回 None。

    选取规则：屏上、普通层级(layer 0)、属于前台应用、面积最大的窗口。
    """
    import Quartz

    from .apps import _matches, frontmost_app_name

    want = (app_name or frontmost_app_name() or "").strip().casefold()
    if not want:
        return None

    opts = (Quartz.kCGWindowListOptionOnScreenOnly
            | Quartz.kCGWindowListExcludeDesktopElements)
    wins = Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID)
    if not wins:
        return None

    best = None
    best_area = 0.0
    for w in wins:
        try:
            if int(w.get("kCGWindowLayer", 1)) != 0:   # 只要普通窗口
                continue
            owner = str(w.get("kCGWindowOwnerName", "")).casefold()
            if not owner:
                continue
            # 用别名匹配：owner 可能是 "WeChat"，want 可能是 "微信"
            if not (_name_hit(owner, want)):
                continue
            b = w.get("kCGWindowBounds")
            if not b:
                continue
            x, y = float(b["X"]), float(b["Y"])
            ww, hh = float(b["Width"]), float(b["Height"])
            area = ww * hh
            # 忽略过小窗口（工具条、提示气泡）
            if ww < 120 or hh < 120:
                continue
            if area > best_area:
                best_area = area
                best = (x, y, ww, hh)
        except Exception:  # noqa: BLE001
            continue
    return best


def _name_hit(owner: str, want: str) -> bool:
    from .apps import ALIASES

    if owner == want:
        return True
    cands = {want, *ALIASES.get(want, [])}
    for c in cands:
        if len(c) >= 3 and (c in owner or owner in c):
            return True
    return False


# ---------------------------------------------------------------------
# 示教录制的窗口归属判断
#
# 进程名是**本地化**的：中文系统里 Dock 叫「程序坞」、Control Center 叫
# 「控制中心」——所以系统进程优先用 bundle id 的 PID 识别，名字只是兜底。
# ---------------------------------------------------------------------
_DOCK_NAMES = {"dock", "程序坞"}
_SYSTEM_OWNER_NAMES = {
    "window server", "windowserver", "systemuiserver",
    "control center", "controlcenter", "控制中心",
    "notification center", "notificationcenter", "通知中心",
    "spotlight", "聚焦",
}
_SYSTEM_BUNDLES = {
    "com.apple.dock": "dock",
    "com.apple.controlcenter": "system",
    "com.apple.systemuiserver": "system",
    "com.apple.notificationcenterui": "system",
    "com.apple.spotlight": "system",
}

_sys_pids_cache: tuple[float, dict[int, str]] = (0.0, {})


def _system_pids() -> dict[int, str]:
    """系统进程 pid → 类型（"dock"/"system"），带 30s 缓存。非 mac 返回空。"""
    global _sys_pids_cache
    import time

    ts, cached = _sys_pids_cache
    if time.time() - ts < 30.0:
        return cached
    pids: dict[int, str] = {}
    try:
        from AppKit import NSWorkspace

        for app in NSWorkspace.sharedWorkspace().runningApplications():
            try:
                bid = str(app.bundleIdentifier() or "").lower()
                kind = _SYSTEM_BUNDLES.get(bid)
                if kind:
                    pids[int(app.processIdentifier())] = kind
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass
    _sys_pids_cache = (time.time(), pids)
    return pids


def list_windows() -> list[tuple[str, int, int, float, float, float, float]]:
    """屏上所有窗口 (owner, layer, pid, x, y, w, h)，按 Z 序前→后，点坐标。

    示教录制用。每次现查（几毫秒）拿窗口服务器的实时快照，所以：
    - 点击微信窗口把它带到前台的瞬间，该点最前的窗口已经/仍然是微信；
    - 触控板手势切 Space 之后立刻点击，也拿得到新 Space 的窗口。
    """
    import Quartz

    opts = (Quartz.kCGWindowListOptionOnScreenOnly
            | Quartz.kCGWindowListExcludeDesktopElements)
    wins = Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []
    out: list[tuple[str, int, int, float, float, float, float]] = []
    for w in wins:
        try:
            owner = str(w.get("kCGWindowOwnerName", "")).strip()
            b = w.get("kCGWindowBounds")
            if not owner or not b:
                continue
            layer = int(w.get("kCGWindowLayer", 0))
            pid = int(w.get("kCGWindowOwnerPID", 0))
            out.append((owner, layer, pid, float(b["X"]), float(b["Y"]),
                        float(b["Width"]), float(b["Height"])))
        except Exception:  # noqa: BLE001
            continue
    return out


def _owner_kind(owner: str, pid: int, sys_pids: dict[int, str]) -> Optional[str]:
    """窗口属于：None=普通应用，"dock"，"system"。pid 优先，本地化名兜底。"""
    kind = sys_pids.get(pid)
    if kind:
        return kind
    o = owner.strip().casefold()
    if o in _DOCK_NAMES:
        return "dock"
    if o in _SYSTEM_OWNER_NAMES:
        return "system"
    return None


def app_at_point(
    x: float,
    y: float,
    wins: list[tuple[str, int, int, float, float, float, float]],
    drop_pids: frozenset[int] | set[int] = frozenset(),
) -> Optional[str]:
    """点 (x, y) 命中的窗口属于哪个应用（wins 来自 list_windows，前→后）。

    特殊处理（都真实踩过坑）：
    - drop_pids（自己的悬浮小条等）→ 返回 "Floatbar"，调用方丢弃该事件；
    - Dock 进程（中文名「程序坞」！）有两类窗口：真正的程序坞条（窄条）→
      返回 "Dock"；**桌面壁纸 / Space 切换动画（全屏大窗）→ 穿透**，
      否则手势切屏后那一下点击会被误判成程序坞；
    - 控制中心/通知中心等系统覆盖层 → 穿透到下面真正的应用窗口。
    """
    sys_pids = _system_pids()
    for owner, _layer, pid, wx, wy, ww, wh in wins:
        if not (wx <= x <= wx + ww and wy <= y <= wy + wh):
            continue
        if pid and pid in drop_pids:
            return "Floatbar"
        kind = _owner_kind(owner, pid, sys_pids)
        if kind == "dock":
            if min(ww, wh) <= 200.0:   # 窄条 = 程序坞本体
                return "Dock"
            continue                   # 全屏大窗 = 壁纸/切屏动画，穿透
        if kind == "system":
            continue
        return owner
    return None


def frontmost_app_from_windows(
    wins: Optional[list[tuple[str, int, int, float, float, float, float]]] = None,
) -> Optional[str]:
    """最前面的普通应用窗口的 owner ≈ 前台应用。

    为什么不用 NSWorkspace.frontmostApplication：它靠主线程事件循环刷新缓存，
    在 uvicorn 这种没有 NSRunLoop 的后台进程里会返回**陈旧值**（切到微信了
    还报 Google Chrome）。窗口列表每次都是窗口服务器的实时快照，没这个问题。
    """
    if wins is None:
        try:
            wins = list_windows()
        except Exception:  # noqa: BLE001
            return None
    sys_pids = _system_pids()
    for owner, layer, pid, _x, _y, ww, wh in wins:
        if layer != 0:
            continue
        if _owner_kind(owner, pid, sys_pids):
            continue
        if ww < 80 or wh < 60:   # 跳过悬浮小条之类的小面板
            continue
        return owner
    return None
