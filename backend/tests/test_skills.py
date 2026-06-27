"""技能调度链路：流程参数提取 → AI 计划解析为可执行步骤。"""
from __future__ import annotations

from app.agent import AiAgent
from app.models import Profile, Step, Target


def _wechat_flow() -> Profile:
    return Profile(
        name="微信发消息",
        steps=[
            Step(name="切微信", action="app", value="微信"),
            Step(name="点联系人", action="click", target=Target(mode="text", text="{{联系人}}")),
            Step(name="输入", action="input", value="{{内容}}"),
            Step(name="发送", action="hotkey", value="enter"),
        ],
    )


def test_extract_variables_ignores_loop_builtins() -> None:
    from app.automation import extract_variables

    steps = _wechat_flow().steps + [Step(action="input", value="{{item}} 第 {{index}} 个")]
    assert extract_variables(steps) == ["联系人", "内容"]


def test_resolve_plan_flow_with_vars(monkeypatch) -> None:
    import app.storage as storage

    flow = _wechat_flow()
    monkeypatch.setattr(storage, "get_profile", lambda pid: flow if pid == flow.id else None)

    agent = AiAgent(runner=None)
    plan = [
        {"use": "flow", "flow_id": flow.id, "vars": {"联系人": "张三", "内容": "你好"}},
        {"use": "action", "action": "hotkey", "value": "enter"},
    ]
    steps, variables, summary = agent._resolve_plan(plan)

    assert len(steps) == 5
    assert variables == {"联系人": "张三", "内容": "你好"}
    # 步骤是深拷贝 + 新 id，不会污染原流程
    assert steps[0].id != flow.steps[0].id
    # {{占位符}} 保留原样，由引擎运行时替换
    assert steps[1].target.text == "{{联系人}}"
    assert len(summary) == 2


def test_resolve_plan_step_slice(monkeypatch) -> None:
    import app.storage as storage

    flow = _wechat_flow()
    monkeypatch.setattr(storage, "get_profile", lambda pid: flow if pid == flow.id else None)

    agent = AiAgent(runner=None)
    steps, _vars, _ = agent._resolve_plan(
        [{"use": "steps", "flow_id": flow.id, "from": 2, "to": 3, "vars": {}}]
    )

    assert [s.action for s in steps] == ["click", "input"]


def test_resolve_plan_skips_unknown_flow(monkeypatch) -> None:
    import app.storage as storage

    monkeypatch.setattr(storage, "get_profile", lambda pid: None)

    agent = AiAgent(runner=None)
    steps, _vars, _ = agent._resolve_plan([{"use": "flow", "flow_id": "nope", "vars": {}}])

    assert steps == []


def test_skill_brief_describes_steps() -> None:
    from app.ai import _step_brief

    flow = _wechat_flow()
    briefs = [_step_brief(i + 1, s) for i, s in enumerate(flow.steps)]
    assert briefs[0] == "1.切换应用「微信」"
    assert "{{联系人}}" in briefs[1]
    assert briefs[3] == "4.快捷键 enter"


def test_runner_applies_run_variables() -> None:
    """引擎运行时把 {{变量}} 替换进步骤（与循环 {{item}} 同一机制）。"""
    from app.automation import substitute_vars

    assert substitute_vars("给{{联系人}}发：{{内容}}", {"联系人": "张三", "内容": "你好"}) == "给张三发：你好"
