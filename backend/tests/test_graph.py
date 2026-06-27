"""图执行引擎：遍历/分支/条件求值/持久化（纯逻辑，不依赖真机）。

桩替 _execute_step 记录调用，断言遍历顺序；if 条件复用线性引擎的 _eval_condition。
"""
from __future__ import annotations

import pytest

from app import graphs as graphs_mod
from app.automation import AutomationRunner
from app.models import (
    AutomationSettings,
    Graph,
    GraphEdge,
    GraphNode,
    StatusResponse,
    Step,
)


def _settings() -> AutomationSettings:
    return AutomationSettings(humanize=False, start_delay=0, esc_failsafe=False,
                              default_timeout=0.2, detect_interval=0.01)


def _node(nid: str, ntype: str = "action", **kw) -> GraphNode:
    return GraphNode(id=nid, type=ntype, label=kw.pop("label", nid), **kw)


def _edge(src: str, tgt: str, branch: str | None = None) -> GraphEdge:
    return GraphEdge(id=f"{src}->{tgt}:{branch}", source=src, target=tgt, branch=branch)


def _recording_runner(monkeypatch):
    """AutomationRunner with _execute_step stubbed to record steps & return success."""
    calls: list[Step] = []

    def fake_exec(self, _profile, step):
        calls.append(step)
        return "success"

    monkeypatch.setattr(AutomationRunner, "_execute_step", fake_exec)
    runner = AutomationRunner()
    runner._vars = {}
    return runner, calls


# ---------------------------------------------------------------------
# 遍历顺序
# ---------------------------------------------------------------------
def test_linear_chain_order(monkeypatch):
    r, calls = _recording_runner(monkeypatch)
    graph = Graph(
        settings=_settings(),
        nodes=[
            _node("s", "start"),
            _node("a", "action", step=Step(name="A", action="click")),
            _node("b", "action", step=Step(name="B", action="input")),
            _node("e", "end"),
        ],
        edges=[_edge("s", "a"), _edge("a", "b"), _edge("b", "e")],
    )
    r._traverse_graph(graph)
    assert [s.name for s in calls] == ["A", "B"]   # start/end 是空操作


def test_entry_is_node_without_incoming_when_no_start(monkeypatch):
    r, calls = _recording_runner(monkeypatch)
    graph = Graph(
        settings=_settings(),
        nodes=[
            _node("a", "action", step=Step(name="A", action="click")),
            _node("b", "action", step=Step(name="B", action="input")),
        ],
        edges=[_edge("a", "b")],   # a 无入边 → 入口
    )
    r._traverse_graph(graph)
    assert [s.name for s in calls] == ["A", "B"]


def test_fanout_runs_each_branch_in_declared_order(monkeypatch):
    r, calls = _recording_runner(monkeypatch)
    graph = Graph(
        settings=_settings(),
        nodes=[
            _node("s", "start"),
            _node("a", "action", step=Step(name="A", action="click")),
            _node("b", "action", step=Step(name="B", action="click")),
        ],
        edges=[_edge("s", "a"), _edge("s", "b")],   # 多条无 branch 出边 → 顺序执行
    )
    r._traverse_graph(graph)
    assert [s.name for s in calls] == ["A", "B"]


# ---------------------------------------------------------------------
# if 分支
# ---------------------------------------------------------------------
def _if_graph() -> Graph:
    return Graph(
        settings=_settings(),
        nodes=[
            _node("s", "start"),
            _node("q", "if", cond_kind="var", cond="1==1"),
            _node("t", "action", step=Step(name="T", action="click")),
            _node("f", "action", step=Step(name="F", action="click")),
        ],
        edges=[
            _edge("s", "q"),
            _edge("q", "t", branch="true"),
            _edge("q", "f", branch="false"),
        ],
    )


def test_if_true_branch_via_real_var_condition(monkeypatch):
    r, calls = _recording_runner(monkeypatch)
    graph = _if_graph()   # cond 1==1 → True，走 true 边到 T
    r._traverse_graph(graph)
    assert [s.name for s in calls] == ["T"]


def test_if_false_branch_via_real_var_condition(monkeypatch):
    r, calls = _recording_runner(monkeypatch)
    graph = _if_graph()
    graph.nodes[1].cond = "1==2"   # → False，走 false 边到 F
    r._traverse_graph(graph)
    assert [s.name for s in calls] == ["F"]


def test_if_condition_reuses_eval_condition(monkeypatch):
    """图 if 必须复用线性引擎的 _eval_condition（同一套逻辑），并把
    cond_kind→extra、cond→value 传进去——而不是另写一套判断。"""
    r, calls = _recording_runner(monkeypatch)
    seen: dict[str, str] = {}

    def fake_eval(self, step, settings):
        seen["extra"] = step.extra
        seen["value"] = step.value
        return False

    monkeypatch.setattr(AutomationRunner, "_eval_condition", fake_eval)
    graph = Graph(
        settings=_settings(),
        nodes=[
            _node("q", "if", cond_kind="text", cond="已登录"),
            _node("t", "action", step=Step(name="T", action="click")),
            _node("f", "action", step=Step(name="F", action="click")),
        ],
        edges=[_edge("q", "t", branch="true"), _edge("q", "f", branch="false")],
    )
    r._traverse_graph(graph)
    assert seen == {"extra": "text", "value": "已登录"}
    assert [s.name for s in calls] == ["F"]   # fake_eval 返回 False


# ---------------------------------------------------------------------
# block 节点
# ---------------------------------------------------------------------
def test_block_node_builds_block_step(monkeypatch):
    r, calls = _recording_runner(monkeypatch)
    graph = Graph(
        settings=_settings(),
        nodes=[
            _node("s", "start"),
            _node("b", "block", block_id="blk1", params={"q": "AI"}, out="rows"),
            _node("e", "end"),
        ],
        edges=[_edge("s", "b"), _edge("b", "e")],
    )
    r._traverse_graph(graph)
    assert len(calls) == 1
    step = calls[0]
    assert step.action == "block"
    assert step.value == "blk1"
    assert step.params == {"q": "AI"}
    assert step.out == "rows"


# ---------------------------------------------------------------------
# 环 + 安全阀
# ---------------------------------------------------------------------
def test_cycle_stops_at_safety_cap(monkeypatch):
    r, calls = _recording_runner(monkeypatch)
    graph = Graph(
        settings=_settings(),
        nodes=[
            _node("s", "start"),
            _node("a", "action", step=Step(name="A", action="click")),
        ],
        edges=[_edge("s", "a"), _edge("a", "a")],   # a 自环 → 死循环
    )
    r._traverse_graph(graph)
    assert r._stop.is_set()                          # 触发了安全阀停止
    assert 0 < len(calls) <= AutomationRunner.GRAPH_MAX_STEPS
    assert len(calls) >= AutomationRunner.GRAPH_MAX_STEPS - 5   # 确实跑到接近上限


# ---------------------------------------------------------------------
# 后台执行（worker 路径，不开线程，直接调 _run_graph）
# ---------------------------------------------------------------------
def test_run_graph_completes_and_clears_active_node(monkeypatch):
    calls: list[Step] = []
    monkeypatch.setattr(AutomationRunner, "_execute_step",
                        lambda self, p, s: (calls.append(s), "success")[1])
    r = AutomationRunner()
    r._base_vars = {}
    graph = Graph(
        settings=_settings(),
        nodes=[
            _node("s", "start"),
            _node("a", "action", step=Step(name="A", action="click")),
        ],
        edges=[_edge("s", "a")],
    )
    r._run_graph(graph)
    assert [s.name for s in calls] == ["A"]
    st = r.status()
    assert st.running is False
    assert "completed" in st.message.lower()
    assert st.active_node_id is None


def test_start_graph_refuses_when_running():
    r = AutomationRunner()
    r._status = StatusResponse(running=True)
    with pytest.raises(RuntimeError):
        r.start_graph(Graph(nodes=[_node("s", "start")]))


def test_status_has_active_node_field_default_none():
    assert AutomationRunner().status().active_node_id is None


# ---------------------------------------------------------------------
# 图存储 CRUD（临时文件）
# ---------------------------------------------------------------------
def test_graph_storage_crud(tmp_path, monkeypatch):
    monkeypatch.setattr(graphs_mod, "GRAPHS_FILE", tmp_path / "graphs.json")
    assert graphs_mod.load_graphs() == []

    g = Graph(name="图一", nodes=[_node("s", "start")], edges=[])
    saved = graphs_mod.upsert_graph(g)
    assert saved.id and saved.created_at and saved.updated_at
    created = saved.created_at
    assert graphs_mod.get_graph(saved.id).name == "图一"

    saved.name = "改名了"
    graphs_mod.upsert_graph(saved)
    again = graphs_mod.get_graph(saved.id)
    assert again.name == "改名了"
    assert again.created_at == created          # 更新保留 created_at
    assert len(graphs_mod.load_graphs()) == 1   # 更新不新增

    assert graphs_mod.delete_graph(saved.id) is True
    assert graphs_mod.get_graph(saved.id) is None
    assert graphs_mod.delete_graph("nope") is False
