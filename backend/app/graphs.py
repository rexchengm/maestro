"""图注册表（data/graphs.json）。

图 = 真节点图（GraphNode/GraphEdge），与线性 Profile/Step 引擎**并存**，
执行时复用同一套动作执行（automation._execute_step）。见 docs/graph-model.md。

纯加法持久化，镜像 blocks.py 风格：load/get/upsert/delete，落 data/graphs.json
的 {"graphs": [Graph]}。
"""
from __future__ import annotations

import json
from datetime import datetime

from . import config
from .models import Graph, new_id

GRAPHS_FILE = config.DATA_DIR / "graphs.json"


def _read() -> list[Graph]:
    if not GRAPHS_FILE.exists():
        return []
    try:
        data = json.loads(GRAPHS_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    raw = data.get("graphs", []) if isinstance(data, dict) else data
    out: list[Graph] = []
    for item in raw if isinstance(raw, list) else []:
        try:
            out.append(Graph.model_validate(item))
        except Exception:  # noqa: BLE001  # 跳过坏数据，不让整库读不出来
            pass
    return out


def _write(graphs: list[Graph]) -> None:
    GRAPHS_FILE.parent.mkdir(parents=True, exist_ok=True)
    GRAPHS_FILE.write_text(
        json.dumps({"graphs": [g.model_dump() for g in graphs]}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_graphs() -> list[Graph]:
    return _read()


def get_graph(graph_id: str) -> Graph | None:
    return next((g for g in _read() if g.id == graph_id), None)


def upsert_graph(graph: Graph) -> Graph:
    """带 id 即更新（保留原 created_at），否则新建。"""
    if not graph.id:
        graph.id = new_id()
    graph.updated_at = datetime.now().isoformat(timespec="seconds")
    graphs = _read()
    for i, g in enumerate(graphs):
        if g.id == graph.id:
            graph.created_at = g.created_at or graph.created_at
            graphs[i] = graph
            _write(graphs)
            return graph
    graphs.append(graph)
    _write(graphs)
    return graph


def delete_graph(graph_id: str) -> bool:
    graphs = _read()
    remaining = [g for g in graphs if g.id != graph_id]
    if len(remaining) == len(graphs):
        return False
    _write(remaining)
    return True
