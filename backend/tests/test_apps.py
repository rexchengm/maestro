"""应用名匹配 + 切换降级逻辑测试（不依赖真实 AppKit）。"""
from __future__ import annotations

import sys
import types

# 桩掉 AppKit，让 apps 可在 Linux 导入
sys.modules.setdefault("AppKit", types.ModuleType("AppKit"))
sys.modules["AppKit"].NSApplicationActivateIgnoringOtherApps = 1

from app import apps  # noqa: E402


class FakeApp:
    def __init__(self, lname, bid, pid=100, active=False):
        self._l, self._b, self._pid, self._active = lname, bid, pid, active

    def localizedName(self):
        return self._l

    def bundleIdentifier(self):
        return self._b

    def processIdentifier(self):
        return self._pid

    def isActive(self):
        return self._active

    def activationPolicy(self):
        return 0

    def activateWithOptions_(self, _opts):
        self._active = True


def test_alias_matching_handles_wechat_english_name():
    wechat = FakeApp("WeChat", "com.tencent.xinWeChat")
    assert apps._matches(wechat, "微信")        # 中文俗称 → 英文 app
    assert apps._matches(wechat, "wechat")
    codex = FakeApp("Codex", "com.example.codex")
    assert not apps._matches(codex, "微信")     # 不误伤


def test_frontmost_prefers_fresh_window_server_value(monkeypatch):
    """NSWorkspace 缓存陈旧时，必须以窗口服务器实时快照为准（ReAct 死循环根因）。"""
    monkeypatch.setattr(apps, "_fresh_front_name", lambda: "WeChat")

    class WS:
        def frontmostApplication(self):
            return FakeApp("Ghostty", "com.mitchellh.ghostty")  # 陈旧缓存值

    monkeypatch.setattr(apps, "_workspace", lambda: WS())
    assert apps.frontmost_app_name() == "WeChat"


def test_frontmost_falls_back_to_nsworkspace(monkeypatch):
    monkeypatch.setattr(apps, "_fresh_front_name", lambda: None)

    class WS:
        def frontmostApplication(self):
            return FakeApp("Finder", "com.apple.finder")

    monkeypatch.setattr(apps, "_workspace", lambda: WS())
    assert apps.frontmost_app_name() == "Finder"


def test_activate_confirms_via_fresh_front(monkeypatch):
    """isActive / NSWorkspace 都没反应时，窗口服务器看到目标在前台即确认成功。"""
    wechat = FakeApp("WeChat", "com.tencent.xinWeChat", pid=200)
    wechat.activateWithOptions_ = lambda _o: None  # activate 不改 active
    other = FakeApp("Codex", "com.example.codex", pid=100, active=True)

    class WS:
        def runningApplications(self):
            return [other, wechat]

        def frontmostApplication(self):
            return other

    monkeypatch.setattr(apps, "_workspace", lambda: WS())
    monkeypatch.setattr(apps, "_fresh_front_name", lambda: "WeChat")
    assert apps.activate_app("微信", timeout=1, sleep=lambda s: None) is True


def test_activate_uses_ax_fallback_when_gentle_fails(monkeypatch):
    """温柔 activate 没把窗口切到当前 Space（跨桌面）时，必须用 AX 强抬；
    抬到后窗口服务器看到目标在前台才算成功。"""
    wechat = FakeApp("WeChat", "com.tencent.xinWeChat", pid=200)
    wechat.activateWithOptions_ = lambda _o: None  # 温柔招不切 Space
    other = FakeApp("Codex", "com.example.codex", pid=100, active=True)

    class WS:
        def runningApplications(self):
            return [other, wechat]

        def frontmostApplication(self):
            return other

    state = {"ax_called": False}

    def fake_ax(target):
        state["ax_called"] = True
        return True

    # AX 强抬之后，窗口服务器才报目标在前台
    monkeypatch.setattr(apps, "_workspace", lambda: WS())
    monkeypatch.setattr(apps, "_ax_force_front", fake_ax)
    monkeypatch.setattr(
        apps, "_fresh_front_name", lambda: "WeChat" if state["ax_called"] else None
    )
    assert apps.activate_app("微信", timeout=2, sleep=lambda s: None) is True
    assert state["ax_called"] is True


def test_activate_returns_false_when_never_confirmed_front(monkeypatch):
    """目标在运行、已 activate、AX 也抬了，但窗口服务器始终没看到它在前台
    → 如实返回 False（不再"假装成功"，否则后续输入会打进错误窗口）。"""
    wechat = FakeApp("WeChat", "com.tencent.xinWeChat", pid=200)
    wechat.activateWithOptions_ = lambda _o: None  # activate 不改 active
    other = FakeApp("Codex", "com.example.codex", pid=100, active=True)

    class WS:
        def runningApplications(self):
            return [other, wechat]

        def frontmostApplication(self):
            return other  # 永远返回旧前台（模拟验证不可靠）

    monkeypatch.setattr(apps, "_workspace", lambda: WS())
    monkeypatch.setattr(apps, "_ax_force_front", lambda target: False)
    monkeypatch.setattr(apps, "_fresh_front_name", lambda: None)
    assert apps.activate_app("微信", timeout=1, sleep=lambda s: None) is False


def test_activate_false_when_app_missing(monkeypatch):
    class WS:
        def runningApplications(self):
            return []

        def frontmostApplication(self):
            return None

    monkeypatch.setattr(apps, "_workspace", lambda: WS())
    monkeypatch.setattr(apps, "_fresh_front_name", lambda: None)
    monkeypatch.setattr(apps, "_open", lambda name, by_bundle: False)  # 打不开
    assert apps.activate_app("不存在的应用", timeout=1, sleep=lambda s: None) is False
