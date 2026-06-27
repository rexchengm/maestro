# 图执行模型 — 前后端契约（选项 B：真节点图）

> 与现有**线性步骤**引擎**并存**：老 `profiles`（Profile/Step 列表）照旧走 `AutomationRunner._run_loops`，
> 一字不改、零缩减。新 `graphs` 走图遍历。两者复用同一套**动作执行**（`_execute_step`/`_execute_block`）。

## 数据模型

```jsonc
// data/graphs.json：{ "graphs": [Graph] }
Graph {
  id: str
  name: str
  notes: str
  settings: AutomationSettings     // 复用现有
  nodes: GraphNode[]
  edges: GraphEdge[]
  created_at, updated_at
}

GraphNode {
  id: str
  type: "start" | "action" | "block" | "if" | "end"
  position: { x: number, y: number }   // 画布坐标（前端存）
  label: str                            // 显示名
  // type=action：执行一个原子步骤（复用 Step 模型；其 action ∈ 现有31种，但不含控制流）
  step?: Step | null
  // type=block：调用一个封装块（复用 blocks）
  block_id?: str | null
  params?: { [k]: str }
  out?: str                             // 结果写入变量
  // type=if：条件分支
  cond_kind?: "text" | "not_text" | "web" | "var"   // 复用 if_start 语义
  cond?: str                            // 操作数
}

GraphEdge {
  id: str
  source: str        // 源 node id
  target: str        // 目标 node id
  branch?: "true" | "false" | null     // 仅当 source 是 if 节点：走哪个分支
  label?: str
}
```

## 执行（GraphRunner，建议作为 AutomationRunner 的新方法 `start_graph(graph)`，线程后台跑）

- 入口 = 唯一 `type=="start"` 节点；没有则取**无入边**的节点。
- 遍历：`cur = start`；循环（带最大步数安全阀，默认 2000）：
  - 执行 `cur`：
    - `action`  → `self._execute_step(profile_like, node.step)`（**复用现有动作执行**）
    - `block`   → 构造一个 `Step(action="block", value=block_id, params, out)` 交给 `_execute_step`（复用块分发）
    - `if`      → 用 `cond_kind`/`cond` 求值（复用 `_eval_*` 条件逻辑）→ 结果 true/false
    - `start`/`end` → 空操作
  - 选下一个节点：
    - `if` 节点：选 `branch` 等于求值结果的那条出边
    - 其它：取唯一出边；多条出边时**按顺序依次执行各分支后汇合**（v1 顺序，不真并行——屏幕独占）
    - 无出边 → 结束
  - 变量上下文 `self._vars` 复用；`out` 写入变量、后续节点 `{{out}}` 可用。
- 环（循环）：允许回边（target 指向已访问节点）；用 if 节点当 while 守卫；最大步数兜底防死循环。
- 状态：`status()` 增 `active_node_id`；日志复用 `_log`。

## REST（main.py，薄）
| 端点 | 作用 |
|---|---|
| `GET /api/graphs` | 列出所有图 |
| `POST /api/graphs` | 新建/更新（带 id 即更新）|
| `GET /api/graphs/{id}` | 取单个 |
| `DELETE /api/graphs/{id}` | 删 |
| `POST /api/graphs/{id}/run` | 起图执行（异步，复用 runner 线程模型）→ `{status:"started"}` |
| 运行态 | 复用 `GET /api/status`（含 active_node_id）+ `GET /api/logs` + `POST /api/stop` |

## 铁律
- **零缩减**：不动线性引擎与其 168 测试；图执行**复用** `_execute_step`/`_execute_block`。
- TDD：图遍历/分支/条件求值/持久化都要纯逻辑单测（不依赖真机），用桩替掉 `_execute_step`。
