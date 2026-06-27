"""ReAct 循环的原地踏步保护：同一动作反复无进展时必须自行停止。"""
from __future__ import annotations

import threading
import types

from app import agent as agent_mod
from app.models import AutomationSettings


class FakeRunner:
    def __init__(self):
        self.logs: list[tuple[str, str]] = []
        self._stop = threading.Event()
        self.executed = 0

    def _log(self, level: str, message: str) -> None:
        self.logs.append((level, message))

    def _execute_step_public(self, step, settings) -> str:
        self.executed += 1
        return "success"


def test_loop_aborts_on_repeated_futile_action(monkeypatch):
    """模型反复输出同一个 app 切换（画面没变）→ 5 次后停止，而不是烧满 25 步。"""
    dummy_ctx = types.SimpleNamespace(elements=[], front_app="Ghostty")
    monkeypatch.setattr(agent_mod.ai, "build_context", lambda: dummy_ctx)
    monkeypatch.setattr(
        agent_mod.ai, "decide_next",
        lambda goal, ctx, history, memo="": {"thought": "切到微信", "action": "app", "value": "微信"},
    )

    runner = FakeRunner()
    ai_agent = agent_mod.AiAgent(runner)
    ai_agent._loop("发消息", AutomationSettings(start_delay=0), max_steps=25)

    assert runner.executed == 5, f"应在第 5 次重复后停止，实际执行了 {runner.executed} 次"
    assert any("重复" in msg for level, msg in runner.logs if level == "error")


def test_loop_hint_injected_after_three_repeats(monkeypatch):
    """第 3 次重复时要往 history 里塞提醒，让模型有机会自己改道。"""
    dummy_ctx = types.SimpleNamespace(elements=[], front_app="Ghostty")
    seen_histories: list[list[str]] = []

    def fake_decide(goal, ctx, history, memo=""):
        seen_histories.append(list(history))
        return {"thought": "切到微信", "action": "app", "value": "微信"}

    monkeypatch.setattr(agent_mod.ai, "build_context", lambda: dummy_ctx)
    monkeypatch.setattr(agent_mod.ai, "decide_next", fake_decide)

    runner = FakeRunner()
    agent_mod.AiAgent(runner)._loop("发消息", AutomationSettings(start_delay=0), max_steps=25)

    assert any(any("换一种做法" in h for h in hist) for hist in seen_histories)


def test_loop_resets_counter_when_action_changes(monkeypatch):
    """动作有变化就不算原地踏步，应跑满 max_steps。"""
    dummy_ctx = types.SimpleNamespace(elements=[], front_app="微信")
    calls = {"n": 0}

    def fake_decide(goal, ctx, history, memo=""):
        calls["n"] += 1
        return {"thought": "滚动", "action": "scroll", "value": str(-calls["n"])}

    monkeypatch.setattr(agent_mod.ai, "build_context", lambda: dummy_ctx)
    monkeypatch.setattr(agent_mod.ai, "decide_next", fake_decide)

    runner = FakeRunner()
    agent_mod.AiAgent(runner)._loop("翻找", AutomationSettings(start_delay=0), max_steps=8)

    assert runner.executed == 8
    assert not any(level == "error" for level, _ in runner.logs)
