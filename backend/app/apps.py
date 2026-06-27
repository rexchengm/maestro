"""Application (window) awareness: list running apps, bring one to front.

Why this instead of simulating Cmd+Tab:
- NSWorkspace activation is deterministic — it brings the right app forward
  no matter what order the app switcher happens to be in;
- macOS automatically switches Spaces / full-screen windows to follow it;
- it works even when the app is not running yet (falls back to `open -a`).

名字匹配的坑：很多 app 的 localizedName 跟用户口语不一致（微信 vs WeChat，
QQ 音乐 vs QQMusic）。所以匹配时同时看 localizedName / bundleId，并带一张
常见中英文别名表；验证是否切到前台用 NSRunningApplication.isActive()
（直接问那个应用对象，比 frontmostApplication() 可靠），并在"已激活但没能
严格确认"时降级为成功，避免明明切过去了却报超时。
"""
from __future__ import annotations

import subprocess
import time
from typing import Callable, Optional

# 常见应用中英文/俗称别名 → 该应用可能出现的名字或 bundle id 片段（全小写）
ALIASES: dict[str, list[str]] = {
    "微信": ["wechat", "com.tencent.xinwechat", "weixin"],
    "wechat": ["微信", "com.tencent.xinwechat", "weixin"],
    "qq": ["com.tencent.qq", "腾讯qq"],
    "微信读书": ["weread", "com.tencent.weread"],
    "钉钉": ["dingtalk", "com.alibaba.dingtalk"],
    "飞书": ["lark", "feishu", "com.bytedance.lark", "com.electron.lark"],
    "企业微信": ["wecom", "wework", "com.tencent.wework"],
    "网易云音乐": ["neteasemusic", "com.netease.163music"],
    "qq音乐": ["qqmusic", "com.tencent.qqmusicmac"],
    "腾讯会议": ["wemeet", "tencentmeeting", "com.tencent.meeting"],
    "钉钉会议": ["dingtalk"],
    "safari": ["com.apple.safari"],
    "chrome": ["google chrome", "com.google.chrome"],
    "谷歌浏览器": ["google chrome", "com.google.chrome"],
    "edge": ["microsoft edge", "com.microsoft.edgemac"],
    "访达": ["finder", "com.apple.finder"],
    "备忘录": ["notes", "com.apple.notes"],
    "邮件": ["mail", "com.apple.mail"],
    "日历": ["calendar", "com.apple.icalendar", "com.apple.ical"],
    "系统设置": ["system settings", "system preferences", "com.apple.systempreferences"],
    "终端": ["terminal", "com.apple.terminal"],
}


def _workspace():
    from AppKit import NSWorkspace

    return NSWorkspace.sharedWorkspace()


def _names_of(app) -> tuple[str, str]:
    return (str(app.localizedName() or "").casefold(),
            str(app.bundleIdentifier() or "").casefold())


def _matches(app, want: str) -> bool:
    """app 是否就是用户想要的 `want`（已 casefold）。"""
    lname, bid = _names_of(app)
    if not lname and not bid:
        return False
    candidates = {want}
    candidates.update(ALIASES.get(want, []))
    # 直接等于
    for c in candidates:
        if c and (c == lname or c == bid):
            return True
    # 互相包含（"chrome" ↔ "google chrome"），但避免太短误伤
    for c in candidates:
        if len(c) >= 3 and (c in lname or (lname and lname in c) or c in bid):
            return True
    return False


def list_running_apps() -> list[dict]:
    """Regular (Dock-visible) running applications."""
    apps = []
    for a in _workspace().runningApplications():
        try:
            if a.activationPolicy() != 0:  # NSApplicationActivationPolicyRegular
                continue
            apps.append(
                {
                    "name": str(a.localizedName() or ""),
                    "bundle_id": str(a.bundleIdentifier() or ""),
                    "active": bool(a.isActive()),
                    "pid": int(a.processIdentifier()),
                }
            )
        except Exception:  # noqa: BLE001
            continue
    apps.sort(key=lambda x: (not x["active"], x["name"].casefold()))
    return apps


def _fresh_front_name() -> Optional[str]:
    """窗口服务器实时前台应用名（CGWindowList 快照）；拿不到返回 None。

    NSWorkspace.frontmostApplication() 靠主线程 NSRunLoop 刷新缓存，在
    uvicorn 这种没有事件循环的后台进程里会**永远返回启动时的旧值**（实测
    切到微信了还报终端），而窗口服务器每次都是实时快照，没这个问题。
    """
    try:
        from .windows import frontmost_app_from_windows

        return frontmost_app_from_windows()
    except Exception:  # noqa: BLE001
        return None


def frontmost_app_name() -> Optional[str]:
    fresh = _fresh_front_name()
    if fresh:
        return fresh
    try:
        front = _workspace().frontmostApplication()
        if front is None:
            return None
        return str(front.localizedName() or "") or None
    except Exception:  # noqa: BLE001
        return None


def _find_running(name: str):
    """Match by localized name / bundle id / aliases, case-insensitive."""
    want = name.strip().casefold()
    for a in _workspace().runningApplications():
        try:
            if a.activationPolicy() != 0:
                continue
            if _matches(a, want):
                return a
        except Exception:  # noqa: BLE001
            continue
    return None


def _ax_force_front(target) -> bool:
    """用 Accessibility API 强行把 target 拽到前台并抬起它的窗口。

    NSWorkspace 的 activateWithOptions_ 在目标窗口位于**另一个桌面/Space**
    时只把进程设成活动、既不切 Space 也不抬窗口（"温柔激活"）——于是用户
    看到屏幕没动、键盘焦点还在原应用，自动化的后续输入就打进了错误窗口。
    AX 这条直接对进程设 AXFrontmost、对其主窗口 AXRaise，能把窗口实拽到
    当前可见 Space。需要辅助功能权限（后端启动终端已授予）。尽力而为，
    任何异常都吞掉返回 False。
    """
    try:
        pid = int(target.processIdentifier())
    except Exception:  # noqa: BLE001
        return False
    try:
        from ApplicationServices import (
            AXUIElementCreateApplication,
            AXUIElementCopyAttributeValue,
            AXUIElementSetAttributeValue,
            AXUIElementPerformAction,
            kAXFrontmostAttribute,
            kAXMainWindowAttribute,
            kAXWindowsAttribute,
            kAXRaiseAction,
        )
    except Exception:  # noqa: BLE001
        return False
    try:
        app_el = AXUIElementCreateApplication(pid)
        if app_el is None:
            return False
        AXUIElementSetAttributeValue(app_el, kAXFrontmostAttribute, True)
        # 抬主窗口；拿不到主窗口就抬第一个普通窗口
        err, win = AXUIElementCopyAttributeValue(app_el, kAXMainWindowAttribute, None)
        if err != 0 or win is None:
            err, wins = AXUIElementCopyAttributeValue(app_el, kAXWindowsAttribute, None)
            win = wins[0] if (err == 0 and wins) else None
        if win is not None:
            AXUIElementPerformAction(win, kAXRaiseAction)
        return True
    except Exception:  # noqa: BLE001
        return False


def activate_app(
    name: str,
    timeout: float = 10.0,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """把 `name` 切到前台；没运行就启动。

    返回 True = 已切到前台（或已尽力激活，大概率成功）；
    返回 False = 应用既找不到、也打不开。
    `name` 可以是显示名（"微信"/"WeChat"）或 bundle id。
    """
    from AppKit import NSApplicationActivateIgnoringOtherApps
    from .windows import _name_hit

    deadline = time.time() + max(timeout, 1.0)
    want = name.strip().casefold()

    target = _find_running(name)
    launched_ok = True
    if target is not None:
        try:
            target.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        except Exception:  # noqa: BLE001
            pass
    else:
        # 没在运行：用 LaunchServices 打开。先按名字(-a)，失败再按 bundle id(-b)。
        launched_ok = _open(name, by_bundle=False)
        if not launched_ok and "." in name and " " not in name:
            launched_ok = _open(name, by_bundle=True)
        if not launched_ok:
            return False

    # 权威判据 = 窗口服务器实时前台（_fresh_front_name），它反映"屏幕上真正
    # 最前的窗口"。NSWorkspace 的温柔 activate 在目标窗口位于另一个桌面/Space
    # 时只激活进程、不切 Space，于是这里会发现前台仍不是目标 → 用 AX 强抬
    # （set AXFrontmost + AXRaise）把窗口实拽到当前可见 Space。
    # 不再用 isActive() 当成功信号：跨 Space 时它返回 True 却没真正显示，正是
    # "输入打进错误窗口"的根源。
    def _is_front() -> bool:
        fresh = _fresh_front_name()
        return bool(fresh and _name_hit(fresh.strip().casefold(), want))

    gentle_tries = 1 if target is not None else 0  # 上面已温柔激活一次
    while time.time() < deadline:
        if _is_front():
            return True
        if target is None:
            target = _find_running(name)
        if target is not None:
            if gentle_tries == 0:
                try:
                    target.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
                except Exception:  # noqa: BLE001
                    pass
                gentle_tries = 1
            else:
                # 温柔招没把它切到当前 Space → AX 强抬窗口
                _ax_force_front(target)
        sleep(0.2)

    # 超时前最后实测一次；不再"假装成功"——切不到位就如实返回 False，
    # 让上层别再往错误窗口里打字。
    return _is_front()


def _open(name: str, by_bundle: bool) -> bool:
    flag = "-b" if by_bundle else "-a"
    try:
        proc = subprocess.run(
            ["open", flag, name], capture_output=True, text=True, check=False
        )
        return proc.returncode == 0
    except Exception:  # noqa: BLE001
        return False
