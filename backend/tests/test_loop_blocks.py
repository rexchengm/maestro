"""循环块（loop_start / loop_end）与屏幕数组采集的测试。"""
from __future__ import annotations

from app.automation import AutomationRunner, substitute_vars
from app.matcher import collect_text_items
from app.models import AutomationSettings, Profile, Step
from app.ocr import OcrLine


def line(text: str, x: float, y: float, w: float = 80, h: float = 20) -> OcrLine:
    return OcrLine(text=text, confidence=0.95, box_px=(x, y, w, h))


# ---------------------------------------------------------------------
# collect_text_items：屏幕区域 → 数组
# ---------------------------------------------------------------------

def test_collect_sorts_top_to_bottom_and_dedupes() -> None:
    lines = [line("李四", 10, 200), line("张三", 10, 100), line("张 三", 10, 300), line("王五", 10, 400)]
    items = collect_text_items(lines, 1000, 600)
    assert [t for t, _ in items] == ["张三", "李四", "王五"]  # 排序 + 空格视为同名去重


def test_collect_region_and_exclude() -> None:
    lines = [
        line("书签栏文字", 500, 10),       # 区域外
        line("张三", 10, 100),
        line("12:30", 10, 130),            # 被排除词过滤
        line("[动画表情]", 10, 160),       # 被排除词过滤
        line("李四", 10, 200),
    ]
    region = (0.0, 0.1, 0.4, 0.8)          # 左侧中部
    items = collect_text_items(lines, 1000, 600, region_norm=region, exclude=":, [动画表情]")
    assert [t for t, _ in items] == ["张三", "李四"]


# ---------------------------------------------------------------------
# 引擎：循环块执行
# ---------------------------------------------------------------------

def make_profile(steps: list[Step]) -> Profile:
    return Profile(
        settings=AutomationSettings(humanize=False, start_delay=0, default_timeout=0.2, detect_interval=0.01),
        steps=steps,
    )


def run_and_record(monkeypatch, profile: Profile) -> list[tuple[str, str]]:
    """跑 _run_loops，记录每次执行的 (步骤名, 替换后的 value)。"""
    executed: list[tuple[str, str]] = []

    def fake_exec(self: AutomationRunner, _profile: Profile, step: Step) -> str:
        executed.append((step.name, substitute_vars(step.value, self._vars) or ""))
        return "success"

    monkeypatch.setattr(AutomationRunner, "_execute_step", fake_exec)
    runner = AutomationRunner()
    runner._run_loops(profile)
    return executed


def test_list_loop_iterates_items(monkeypatch) -> None:
    steps = [
        Step(name="L", action="loop_start", loop_kind="list", value="甲\n乙"),
        Step(name="body", action="input", value="发给{{item}}（第{{index}}个）"),
        Step(name="E", action="loop_end", value="0"),
        Step(name="after", action="input", value="done"),
    ]
    executed = run_and_record(monkeypatch, make_profile(steps))
    assert executed == [
        ("body", "发给甲（第1个）"),
        ("body", "发给乙（第2个）"),
        ("after", "done"),
    ]


def test_count_loop(monkeypatch) -> None:
    steps = [
        Step(name="L", action="loop_start", loop_kind="count", value="3"),
        Step(name="body", action="input", value="第{{index}}次"),
        Step(name="E", action="loop_end", value="0"),
    ]
    executed = run_and_record(monkeypatch, make_profile(steps))
    assert [v for _, v in executed] == ["第1次", "第2次", "第3次"]


def test_while_loop(monkeypatch) -> None:
    holds = iter([True, True, False])
    monkeypatch.setattr(AutomationRunner, "_while_holds", lambda self, cond: next(holds))
    steps = [
        Step(name="L", action="loop_start", loop_kind="while", value="加载中"),
        Step(name="body", action="input", value="等第{{index}}轮"),
        Step(name="E", action="loop_end", value="0"),
    ]
    executed = run_and_record(monkeypatch, make_profile(steps))
    assert [v for _, v in executed] == ["等第1轮", "等第2轮"]


def test_screen_loop_with_pagination(monkeypatch) -> None:
    """屏幕采集：第一页 [a,b] → 翻页 [b,c]（b 去重）→ 翻页 [c]（无新条目）→ 结束。"""
    pages = iter([["a", "b"], ["b", "c"], ["c"]])
    scrolls: list[int] = []
    monkeypatch.setattr(AutomationRunner, "_collect_items", lambda self, step: next(pages))
    monkeypatch.setattr(
        AutomationRunner, "_page_scroll",
        lambda self, step, lines, settings: scrolls.append(lines),
    )
    steps = [
        Step(name="L", action="loop_start", loop_kind="screen"),
        Step(name="body", action="click", value="{{item}}"),
        Step(name="E", action="loop_end", value="-5"),
    ]
    executed = run_and_record(monkeypatch, make_profile(steps))
    assert [v for _, v in executed] == ["a", "b", "c"]
    assert scrolls == [-5, -5]


def test_empty_loop_skips_body(monkeypatch) -> None:
    steps = [
        Step(name="L", action="loop_start", loop_kind="list", value="   "),
        Step(name="body", action="input", value="不该执行"),
        Step(name="E", action="loop_end", value="0"),
        Step(name="after", action="input", value="done"),
    ]
    executed = run_and_record(monkeypatch, make_profile(steps))
    assert executed == [("after", "done")]


def test_find_loop_end_handles_nesting() -> None:
    runner = AutomationRunner()
    steps = [
        Step(action="loop_start"),
        Step(action="loop_start"),
        Step(action="loop_end"),
        Step(action="click"),
        Step(action="loop_end"),
        Step(action="click"),
    ]
    assert runner._find_loop_end(steps, 0) == 4
    assert runner._find_loop_end(steps, 1) == 2
