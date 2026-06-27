"""逻辑节点：if / else / endif 条件分支、break 跳出循环、条件求值、块匹配。"""
from __future__ import annotations

from app.automation import (
    AutomationRunner,
    eval_var_condition,
    find_block_end,
    match_if,
    substitute_vars,
)
from app.models import AutomationSettings, Profile, Step


def make_profile(steps: list[Step]) -> Profile:
    return Profile(
        settings=AutomationSettings(humanize=False, start_delay=0,
                                    default_timeout=0.2, detect_interval=0.01),
        steps=steps,
    )


def run_and_record(monkeypatch, profile: Profile, cond_results=None) -> list[str]:
    """跑 _run_loops，记录执行到的步骤名；可注入条件求值结果序列。"""
    executed: list[str] = []

    def fake_exec(self, _p, step):
        executed.append(step.name)
        return "success"

    monkeypatch.setattr(AutomationRunner, "_execute_step", fake_exec)
    if cond_results is not None:
        it = iter(cond_results)
        monkeypatch.setattr(AutomationRunner, "_eval_condition", lambda self, s, st: next(it))
    runner = AutomationRunner()
    runner._run_loops(profile)
    return executed


# ---------------------------------------------------------------------
# 块匹配（纯函数）
# ---------------------------------------------------------------------
def test_match_if_with_else():
    actions = ["if_start", "click", "if_else", "input", "if_end", "wait"]
    else_i, end_i = match_if(actions, 0)
    assert else_i == 2 and end_i == 4


def test_match_if_without_else():
    actions = ["if_start", "click", "if_end"]
    else_i, end_i = match_if(actions, 0)
    assert else_i is None and end_i == 2


def test_match_if_nested_picks_own_else_and_end():
    # 外层 if 的 else/end 不能被内层 if 的抢走
    actions = ["if_start", "if_start", "click", "if_else", "x", "if_end",
               "if_else", "y", "if_end"]
    else_i, end_i = match_if(actions, 0)
    assert else_i == 6 and end_i == 8


def test_find_block_end_respects_nesting():
    actions = ["loop_start", "loop_start", "loop_end", "loop_end"]
    assert find_block_end(actions, 0, "loop_start", "loop_end") == 3


# ---------------------------------------------------------------------
# 变量条件（纯函数）
# ---------------------------------------------------------------------
def test_eval_var_condition_equality():
    assert eval_var_condition("abc == abc")
    assert not eval_var_condition("abc==xyz")
    assert eval_var_condition("a != b")
    assert not eval_var_condition("a != a")


def test_eval_var_condition_numeric():
    assert eval_var_condition("5 > 3")
    assert eval_var_condition("2 <= 2")
    assert not eval_var_condition("1 >= 9")
    assert not eval_var_condition("abc > 3")      # 非数字比较 → False


def test_eval_var_condition_bare_nonempty():
    assert eval_var_condition("有值")
    assert not eval_var_condition("   ")


# ---------------------------------------------------------------------
# 引擎：if/else 分支执行
# ---------------------------------------------------------------------
def test_if_true_runs_then_skips_else(monkeypatch):
    steps = [
        Step(name="IF", action="if_start", extra="text", value="已登录"),
        Step(name="then1", action="click"),
        Step(name="ELSE", action="if_else"),
        Step(name="else1", action="click"),
        Step(name="ENDIF", action="if_end"),
        Step(name="after", action="input"),
    ]
    executed = run_and_record(monkeypatch, make_profile(steps), cond_results=[True])
    assert executed == ["then1", "after"]


def test_if_false_runs_else(monkeypatch):
    steps = [
        Step(name="IF", action="if_start", extra="text", value="已登录"),
        Step(name="then1", action="click"),
        Step(name="ELSE", action="if_else"),
        Step(name="else1", action="click"),
        Step(name="ENDIF", action="if_end"),
        Step(name="after", action="input"),
    ]
    executed = run_and_record(monkeypatch, make_profile(steps), cond_results=[False])
    assert executed == ["else1", "after"]


def test_if_false_no_else_skips_block(monkeypatch):
    steps = [
        Step(name="IF", action="if_start", extra="text", value="弹窗"),
        Step(name="then1", action="click"),
        Step(name="ENDIF", action="if_end"),
        Step(name="after", action="input"),
    ]
    executed = run_and_record(monkeypatch, make_profile(steps), cond_results=[False])
    assert executed == ["after"]


def test_nested_if_inside_loop(monkeypatch):
    steps = [
        Step(name="L", action="loop_start", loop_kind="count", value="3"),
        Step(name="IF", action="if_start", extra="var", value="{{index}}==2"),
        Step(name="hit", action="click"),
        Step(name="ENDIF", action="if_end"),
        Step(name="E", action="loop_end", value="0"),
    ]
    # 用真实 _eval_condition（var 分支不碰屏幕）
    executed = run_and_record(monkeypatch, make_profile(steps))
    assert executed == ["hit"]      # 只有 index==2 那轮命中


# ---------------------------------------------------------------------
# 引擎：break 跳出循环
# ---------------------------------------------------------------------
def test_break_exits_loop_early(monkeypatch):
    steps = [
        Step(name="L", action="loop_start", loop_kind="count", value="5"),
        Step(name="body", action="click"),
        Step(name="IF", action="if_start", extra="var", value="{{index}}==2"),
        Step(name="BRK", action="loop_break"),
        Step(name="ENDIF", action="if_end"),
        Step(name="E", action="loop_end", value="0"),
        Step(name="after", action="input"),
    ]
    executed = run_and_record(monkeypatch, make_profile(steps))
    # 第1轮 body，第2轮 body 后命中 break → 跳出
    assert executed == ["body", "body", "after"]
