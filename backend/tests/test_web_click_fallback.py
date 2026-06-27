"""web_click 回放兜底：CDP 选择器走不通时，回退到录制时存的视觉锚点。"""
from __future__ import annotations

from app.automation import AutomationRunner
from app.models import AutomationSettings, Profile, Step, Target


def _runner_profile():
    return AutomationRunner(), Profile(
        settings=AutomationSettings(default_timeout=0.05, detect_interval=0.01, humanize=False))


def test_has_vision_target_detects_each_mode():
    r = AutomationRunner()
    assert r._has_vision_target(Step(action="web_click", name="x",
                                     target=Target(mode="text", text="关注")))
    assert r._has_vision_target(Step(action="web_click", name="x",
                                     target=Target(mode="image", template_id="t1")))
    assert r._has_vision_target(Step(action="web_click", name="x",
                                     target=Target(mode="coordinate", x=10, y=20)))
    assert not r._has_vision_target(Step(action="web_click", name="x",
                                         target=Target(mode="none")))


def test_web_click_falls_back_to_vision_when_cdp_down(monkeypatch):
    """CDP 连不上 → web_click 用视觉锚点点击并返回 success。"""
    from app import automation, webdriver

    r, prof = _runner_profile()

    # ChromeCDP 一造出来 wait 就抛 CDPError（模拟没开调试端口）
    class DeadCDP:
        def __init__(self, *a, **k): ...
        def wait(self, *a, **k): raise webdriver.CDPError("9222 连不上")
    monkeypatch.setattr(automation, "ChromeCDP", DeadCDP, raising=False)
    monkeypatch.setattr("app.webdriver.ChromeCDP", DeadCDP)

    called = {}
    monkeypatch.setattr(r, "_resolve_target", lambda p, s: ((123.0, 456.0), (100.0, 200.0, 40.0, 20.0)))

    class FakeHuman:
        def click(self, pt, **k): called["pt"] = pt
    monkeypatch.setattr(r, "_human", lambda settings: FakeHuman())
    monkeypatch.setattr(r, "_verify", lambda step, settings: "success")

    step = Step(action="web_click", name="网页点击关注", value="button.follow",
                target=Target(mode="text", text="关注"))
    status = r._execute_web(prof, step, prof.settings)
    assert called.get("pt") == (123.0, 456.0)
    assert status == "success"


def test_web_click_no_target_returns_not_found(monkeypatch):
    """选择器失败且没有视觉兜底 → not_found（不会假装成功）。"""
    from app import automation, webdriver

    r, prof = _runner_profile()

    class DeadCDP:
        def __init__(self, *a, **k): ...
        def wait(self, *a, **k): return False
    monkeypatch.setattr("app.webdriver.ChromeCDP", DeadCDP)

    step = Step(action="web_click", name="网页点击", value="button.x",
                target=Target(mode="none"))
    assert r._execute_web(prof, step, prof.settings) == "not_found"
