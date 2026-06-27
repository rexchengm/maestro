"""Maestro RPA 的 MCP 服务器（stdio）。

把本机的屏幕自动化能力暴露成标准 MCP 工具，任何支持 MCP 的平台
（Claude Desktop / Claude Code / Cursor / Cherry Studio / 自研 Agent…）
都能直接调用：

- 已录流程 = 技能：list_skills 看有什么，run_skill 带变量执行
- 临时操作：execute_steps 直接下发步骤（点文字/输入/快捷键/切应用…）
- 看屏幕：screen_text 整屏 OCR（带坐标）
- 示教录制：start_recording / stop_recording 远程录制并存为新流程
- ai_run：把任务交给内置 AI（技能优先，ReAct 兜底）

架构：薄客户端。自动化引擎跑在 FastAPI 后端（./start.sh，默认
http://127.0.0.1:8000），屏幕录制/辅助功能权限都授予启动后端的终端；
本进程只是把 HTTP API 翻译成 MCP 工具，不直接碰系统 API——
所以无论哪个平台接入，权限模型和急停（ESC/甩鼠标到右上角）都不变。

启动（平台的 MCP 配置里）：
    command: <项目>/backend/.venv/bin/python
    args:    ["<项目>/backend/mcp_server.py"]
    env:     SCREENFLOW_API=http://127.0.0.1:8000   # 可省略

依赖：pip install "mcp[cli]" httpx
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Optional

import httpx
from mcp.server.fastmcp import FastMCP

BASE = os.environ.get("SCREENFLOW_API", "http://127.0.0.1:8000").rstrip("/")

mcp = FastMCP(
    "maestro",
    instructions=(
        "Mac 纯视觉屏幕自动化（OCR 文字定位 + 拟人化键鼠）。三层能力：\n"
        "① 已录流程（技能）：list_skills + run_skill 跑用户示教录制的线性流程（快且稳）。\n"
        "② 封装块：list_blocks 看可复用块（站点流程/提取规则/子流程），create_block 造新块、test_block 自检。\n"
        "③ 节点图：list_graphs/get_graph 看，create_graph 用方块节点(start/action/block/if/end)+连线搭，"
        "run_graph 按边执行、可分支，delete_graph 删。自动回复就是 分诊未读→读会话→AI回复→点输入框→发送 这几个 action 节点连成图。\n"
        "技能可增删改：create_skill/update_skill/delete_skill（存录制用 stop_recording(save_as=...)）。\n"
        "站点流程包 flows/（站点专属）：list_flows + run_flow（子进程，屏幕独占）。\n"
        "其它：autoreply_*（自动回复，白名单默认空是红线）、browser_*/web_tabs（CDP调试浏览器）、"
        "list_templates/capture_template（图像锚点）、mark_elements（Set-of-Mark元素打标）、"
        "list_apps、health（权限自检）、chat_history/log_chat_message/delete_chat（对话记忆）、ai_config/ai_status/ai_stop。\n"
        "临时步骤用 execute_steps，看屏幕用 screen_text。运行前确保后端已启动；运行期间提醒用户别碰键鼠。"
    ),
)


# ---------------------------------------------------------------------
# HTTP 帮手
# ---------------------------------------------------------------------
class BackendDown(Exception):
    pass


def _request(method: str, path: str, body: Optional[dict] = None, timeout: float = 30.0) -> Any:
    try:
        # trust_env=False：本地回环 API 永远不走系统代理（HTTP_PROXY/SOCKS 等）
        with httpx.Client(trust_env=False, timeout=timeout) as client:
            resp = client.request(method, f"{BASE}{path}", json=body)
    except Exception as exc:  # noqa: BLE001
        raise BackendDown(
            f"连不上 Maestro 后端（{BASE}）。请先在目标 Mac 上运行 ./start.sh，"
            f"并确认终端已授予「屏幕录制」和「辅助功能」权限。原始错误：{exc}"
        ) from exc
    if resp.status_code >= 400:
        raise RuntimeError(f"后端返回 {resp.status_code}: {resp.text[:300]}")
    return resp.json()


def _get(path: str, timeout: float = 30.0) -> Any:
    return _request("GET", path, None, timeout)


def _post(path: str, body: Optional[dict] = None, timeout: float = 30.0) -> Any:
    return _request("POST", path, body or {}, timeout)


def _wait_run_done(max_seconds: float, log_since: int) -> str:
    """轮询直到流程结束，返回（状态 + 关键日志）的文字摘要。"""
    deadline = time.time() + max_seconds
    last_msg = ""
    while time.time() < deadline:
        status = _get("/api/status")
        last_msg = status.get("message", "")
        if not status.get("running"):
            break
        time.sleep(0.6)
    else:
        return f"⏱ 超过 {max_seconds:.0f}s 仍在运行（后台继续执行，可用 get_status 跟踪，stop_automation 停止）"

    logs = _get(f"/api/logs?since={log_since}")
    lines = [f"[{e['level']}] {e['message']}" for e in logs[-25:]]
    return f"结束：{last_msg}\n" + "\n".join(lines)


def _latest_log_seq() -> int:
    logs = _get("/api/logs?since=0")
    return logs[-1]["seq"] if logs else 0


# ---------------------------------------------------------------------
# 技能（已录流程）
# ---------------------------------------------------------------------
@mcp.tool()
def list_skills() -> str:
    """列出可执行的自动化技能（用户示教录制/编排好的流程），含每个技能的
    {{变量}} 参数和步骤摘要。先调这个，再用 run_skill 执行。"""
    data = _get("/api/ai/skills")
    skills = data.get("skills", [])
    if not skills:
        return "（技能库为空。让用户在 Maestro 控制台用「示教录制」录一条流程，或用 start_recording 远程录制。）"
    blocks = []
    for sk in skills:
        params = "、".join("{{" + p + "}}" for p in sk["params"]) or "无"
        steps = "；".join(sk["steps_brief"][:10])
        if sk["step_count"] > 10:
            steps += f"；…共 {sk['step_count']} 步"
        note = f"\n  说明: {sk['notes']}" if sk.get("notes") else ""
        blocks.append(f"id={sk['id']}「{sk['name']}」 参数: {params}{note}\n  步骤: {steps}")
    return "\n".join(blocks)


@mcp.tool()
def run_skill(skill: str, variables: Optional[dict[str, str]] = None, wait_seconds: float = 180) -> str:
    """执行一个技能（已录流程）并等待结束。

    Args:
        skill: 技能的 id 或名称（名称支持包含匹配，如「微信发消息」）
        variables: 填充流程里 {{变量}} 占位符的值，如 {"联系人": "张三", "内容": "你好"}
        wait_seconds: 最长等待秒数；超时后流程仍在后台跑

    执行期间目标 Mac 的鼠标键盘会被接管（拟人化操作）。
    紧急停止：用户按 ESC 或把鼠标甩到屏幕右上角，或调 stop_automation。
    """
    data = _get("/api/ai/skills")
    skills = data.get("skills", [])
    want = skill.strip()
    hit = next((s for s in skills if s["id"] == want), None) \
        or next((s for s in skills if s["name"] == want), None) \
        or next((s for s in skills if want in s["name"]), None)
    if hit is None:
        names = "、".join(f"「{s['name']}」" for s in skills) or "（空）"
        return f"找不到技能「{skill}」。可用技能：{names}"
    missing = [p for p in hit["params"] if p not in (variables or {})]
    if missing:
        return f"技能「{hit['name']}」缺少变量：{'、'.join(missing)}。请在 variables 里提供。"
    since = _latest_log_seq()
    _post("/api/run", {"profile_id": hit["id"], "variables": variables or {}})
    return f"▶ 已启动「{hit['name']}」\n{_wait_run_done(wait_seconds, since)}"


# ---------------------------------------------------------------------
# 临时步骤 / 看屏幕
# ---------------------------------------------------------------------
@mcp.tool()
def execute_steps(steps_json: str) -> str:
    """直接执行一小段临时步骤（不存成流程）。steps_json 是 JSON 数组，每项：

    {"action":"app","value":"微信"}                       切换/打开应用
    {"action":"click","target_text":"文件传输助手"}        OCR 找文字并拟人点击
    {"action":"input","value":"你好"}                      输入文本（中文直发，不过输入法）
    {"action":"hotkey","value":"enter"}                    快捷键（如 cmd+f）
    {"action":"scroll","value":"-5"}                       滚动（负数向下）
    {"action":"wait","value":"2"} / {"action":"wait_text","value":"已发送"}

    适合技能库覆盖不到的小操作；成体系的任务请优先 run_skill。
    """
    try:
        raw = json.loads(steps_json)
        assert isinstance(raw, list) and raw
    except Exception:  # noqa: BLE001
        return "steps_json 必须是非空 JSON 数组"
    steps = []
    for item in raw:
        action = str(item.get("action", ""))
        step: dict[str, Any] = {"action": action, "name": item.get("name") or action,
                                "value": str(item.get("value", ""))}
        if item.get("target_text"):
            step["target"] = {"mode": "text", "text": str(item["target_text"])}
        steps.append(step)
    result = _post("/api/record/advance",
                   {"steps": steps, "capture_delay": 0.2}, timeout=120.0)
    statuses = result.get("statuses", [])
    lines = [f"{i + 1}. {s['name']} → {st}" for i, (s, st) in enumerate(zip(steps, statuses))]
    if len(statuses) < len(steps):
        lines.append(f"（第 {len(statuses)} 步失败，后续 {len(steps) - len(statuses)} 步未执行）")
    return "\n".join(lines)


@mcp.tool()
def screen_text(delay_seconds: float = 0, max_items: int = 120) -> str:
    """整屏 OCR：返回当前屏幕上的文字及中心坐标（逻辑点），用于决定下一步
    点什么。delay_seconds 可留时间给用户切窗口。"""
    shot = _post("/api/screenshot", {"ocr": True, "delay": delay_seconds}, timeout=60.0)
    scale = shot.get("scale", 2.0) or 2.0
    rows = []
    for t in shot.get("texts", [])[:max_items]:
        x, y, w, h = t["box"]
        rows.append(f'"{t["text"]}" @({(x + w / 2) / scale:.0f},{(y + h / 2) / scale:.0f})')
    front = shot.get("front_app") or "未知"
    more = "" if len(shot.get("texts", [])) <= max_items else f"\n…还有 {len(shot['texts']) - max_items} 条"
    return f"前台应用: {front}\n" + "\n".join(rows) + more


# ---------------------------------------------------------------------
# AI / 状态 / 急停
# ---------------------------------------------------------------------
@mcp.tool()
def ai_run(goal: str, mode: str = "auto", wait_seconds: float = 240) -> str:
    """把自然语言任务交给 Maestro 内置 AI 执行：mode=auto 先匹配技能库
    （一次大模型调用+全速重放），覆盖不了再逐步看屏探索。
    与 run_skill 的区别：这里由内置 AI 自己挑技能/填变量/组合步骤。"""
    since = _latest_log_seq()
    _post("/api/ai/run", {"goal": goal, "mode": mode})
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if not _get("/api/ai/status").get("running"):
            break
        time.sleep(0.8)
    logs = _get(f"/api/logs?since={since}")
    return "\n".join(f"[{e['level']}] {e['message']}" for e in logs[-30:]) or "（无日志）"


@mcp.tool()
def get_status() -> str:
    """自动化引擎当前状态（是否在运行、哪个流程、哪一步）。"""
    s = _get("/api/status")
    ai = _get("/api/ai/status")
    return json.dumps({**s, "ai_running": ai.get("running", False)}, ensure_ascii=False)


@mcp.tool()
def get_logs(since_seq: int = 0, limit: int = 50) -> str:
    """拉取运行日志（增量：传上次看到的 seq）。"""
    logs = _get(f"/api/logs?since={since_seq}")
    return "\n".join(f"#{e['seq']} [{e['level']}] {e['message']}" for e in logs[-limit:]) or "（无新日志）"


@mcp.tool()
def stop_automation() -> str:
    """急停：停止正在运行的流程和 AI 执行。"""
    _post("/api/stop")
    try:
        _post("/api/ai/stop")
    except Exception:  # noqa: BLE001
        pass
    return "已发送停止请求"


# ---------------------------------------------------------------------
# 对话记忆库：让回复能接上之前的话茬（不止屏幕上可见的几条）
# ---------------------------------------------------------------------
@mcp.tool()
def chat_history(contact: str, limit: int = 20) -> str:
    """读取与某联系人的历史对话（本机对话记忆库）。给人发消息/回复前先调这个，
    措辞才能接上之前聊过的内容。通过技能发出的消息会自动入库。"""
    data = _get(f"/api/conversations/{contact}?limit={limit}")
    msgs = data.get("messages", [])
    if not msgs:
        return f"（与「{contact}」还没有对话记录）"
    return "\n".join(
        f"[{m['created_at']}] {'我' if m['role'] == 'me' else contact}：{m['text']}"
        for m in msgs
    )


@mcp.tool()
def log_chat_message(contact: str, role: str, text: str) -> str:
    """把一条消息写入对话记忆库。role: me=用户自己发的，them=对方发的。
    用 screen_text 读到对方的新消息后，应调用本工具存档（带时间窗去重，
    重复写同一条不会写重），下次回复才有完整上下文。"""
    res = _post(f"/api/conversations/{contact}/messages", {"role": role, "text": text})
    return "✅ 已记入对话库" if res.get("added") else "（重复消息，已在库中）"


@mcp.tool()
def list_chat_contacts() -> str:
    """列出对话记忆库里的所有联系人（消息数、最后一条、时间）。"""
    data = _get("/api/conversations")
    rows = data.get("contacts", [])
    if not rows:
        return "（对话库为空）"
    return "\n".join(
        f"{c['contact']}（{c['count']} 条，最后 {c['last_at']}）：{c['last_text']}"
        for c in rows
    )


# ---------------------------------------------------------------------
# 远程示教录制
# ---------------------------------------------------------------------
@mcp.tool()
def start_recording() -> str:
    """开始示教录制：用户在 Mac 上亲手操作一遍，每次点击自动存
    「OCR 文字锚点 + 图像模板 + 归一化坐标」，输入法打的中文自动还原。"""
    _post("/api/recorder/start")
    return "⏺ 录制中。请用户操作一遍要自动化的流程，完成后调 stop_recording 保存。"


@mcp.tool()
def stop_recording(save_as: str = "") -> str:
    """停止示教录制。save_as 非空时把录到的步骤存为新技能（流程），
    之后即可用 run_skill 调用；为空时只返回步骤预览不保存。"""
    result = _post("/api/recorder/stop", timeout=60.0)
    steps = result.get("steps", [])
    if not steps:
        return f"没有录到步骤（原始事件 {result.get('events', 0)} 个）。检查「辅助功能/输入监听」权限。"
    preview = "\n".join(f"{i + 1}. {s['name']}" for i, s in enumerate(steps))
    if not save_as.strip():
        return f"录到 {len(steps)} 步（未保存）：\n{preview}"
    profile = _post("/api/profiles", {"name": save_as.strip(), "notes": "MCP 远程示教录制", "steps": steps})
    return f"💾 已存为技能「{save_as}」（id={profile['id']}，{len(steps)} 步）：\n{preview}"


# ---------------------------------------------------------------------
# 封装块（让 AI 直接造可复用、可被流程当节点调用的块）
# ---------------------------------------------------------------------
@mcp.tool()
def list_blocks() -> str:
    """列出所有可用封装块（steps/extract/python/flow）。块可被流程当节点调用、可被循环。"""
    data = _get("/api/blocks")
    blocks = data.get("blocks", [])
    if not blocks:
        return "（还没有块）"
    lines = [f"{b['id']}  [{b['kind']}]  {b['name']} — {b.get('desc', '')}" for b in blocks]
    return f"共 {len(blocks)} 个块：\n" + "\n".join(lines)


@mcp.tool()
def create_block(name: str, kind: str, impl: dict, params: Optional[list] = None,
                 desc: str = "", autonomy: str = "safe") -> str:
    """创建一个可复用封装块，创建后立即可用、可被流程当节点调用（可被循环）。

    kind 与 impl 的对应：
      steps   : impl={"steps":[<Step dict>,...]}      —— 步骤组/子流程宏
      extract : impl={"rule":{...}}                    —— 提取规则(type=regex 用命名组，或 type=column 分栏)
      python  : impl={"flow_id":"<flows manifest id>"} —— 复用 flows/ 的 python 动词
      flow    : impl={"profile_id":"<profile id>"}     —— 整个流程当块
    params 是参数 schema 列表 [{"name","label","type","required","default"}]。
    建议创建后用 test_block 自检一次。"""
    body = {"name": name, "kind": kind, "impl": impl,
            "params": params or [], "desc": desc, "autonomy": autonomy}
    b = _post("/api/blocks", body)
    return f"✅ 已创建块 {b['id']}  [{b['kind']}]  {b['name']}（可在流程里以 action=block、value={b['id']} 调用）"


@mcp.tool()
def test_block(block_id: str, params: Optional[dict] = None) -> str:
    """试跑一个块并返回 status + 结果（造完块用它自检；运行中会被拒绝）。"""
    out = _post("/api/blocks/test", {"block_id": block_id, "params": params or {}})
    return json.dumps(out, ensure_ascii=False)


@mcp.tool()
def update_block(block_id: str, name: Optional[str] = None, impl: Optional[dict] = None,
                 params: Optional[list] = None, desc: Optional[str] = None) -> str:
    """改一个已编写的块（按 id，只传要改的字段）。py:/flow: 虚拟块不可改。"""
    cur = next((b for b in _get("/api/blocks").get("blocks", []) if b["id"] == block_id), None)
    if not cur or cur.get("source") != "authored":
        return f"找不到可编辑的已编写块 {block_id}（python/flow 虚拟块不可改）"
    body = dict(cur)
    if name is not None:
        body["name"] = name
    if impl is not None:
        body["impl"] = impl
    if params is not None:
        body["params"] = params
    if desc is not None:
        body["desc"] = desc
    b = _post("/api/blocks", body)
    return f"✅ 已更新块 {b['id']}"


@mcp.tool()
def delete_block(block_id: str) -> str:
    """删除一个已编写的块。"""
    r = _request("DELETE", f"/api/blocks/{block_id}")
    return "✅ 已删除" if r.get("deleted") else "未找到或无法删除（python/flow 虚拟块不可删）"


# ---------------------------------------------------------------------
# 节点图（graphs）：方块节点 + 连线，执行按边走、可分支，复用动作执行
# ---------------------------------------------------------------------
@mcp.tool()
def list_graphs() -> str:
    """列出所有节点图。图 = 方块节点 + 连线，执行沿边走、条件节点分流。"""
    graphs = _get("/api/graphs")
    if not graphs:
        return "（还没有图）"
    return "\n".join(
        f"{g['id']}  {g['name']}  ({len(g.get('nodes', []))} 节点 / {len(g.get('edges', []))} 边)"
        for g in graphs
    )


@mcp.tool()
def get_graph(graph_id: str) -> str:
    """取一个图的完整 JSON（节点 + 边），用于查看或在其基础上改。"""
    return json.dumps(_get(f"/api/graphs/{graph_id}"), ensure_ascii=False)


@mcp.tool()
def create_graph(name: str, nodes: list, edges: list) -> str:
    """创建/保存一个节点图（带 id 即更新）。创建后用 run_graph 运行。

    node: {id, type, position:{x,y}, label, ...}
      type=start | end                          —— 入口 / 出口
      type=action: step={action, value, extra}  —— 原子/对话节点(action ∈ 31种动作)
      type=block:  block_id, params{}, out       —— 调用块(用 list_blocks 拿 id；py:* / flow:* 也行)
      type=if:     cond_kind(text/not_text/var), cond  —— 条件分支
    edge: {id, source, target, branch?}  —— branch 仅 if 节点出边: "true"/"false"
    例：开始→block(py:<flow_id>, params)→结束。"""
    g = _post("/api/graphs", {"name": name, "nodes": nodes, "edges": edges})
    return f"✅ 已创建图 {g['id']}「{g['name']}」（{len(g.get('nodes', []))} 节点）。用 run_graph('{g['id']}') 运行。"


@mcp.tool()
def run_graph(graph_id: str, wait_seconds: float = 240) -> str:
    """运行一个节点图（异步起，轮询到结束返回状态 + 关键日志）。
    运行期间屏幕归自动化所有，提醒用户别碰鼠标键盘。"""
    since = _latest_log_seq()
    _post(f"/api/graphs/{graph_id}/run")
    return _wait_run_done(wait_seconds, since)


# ---------------------------------------------------------------------
# 技能（线性流程）增删改：补齐 list_skills/run_skill 之外的 CRUD。
#   存「亲手录制」用 stop_recording(save_as=...)；这里是从步骤直接建/改/删。
# ---------------------------------------------------------------------
@mcp.tool()
def create_skill(name: str, steps_json: str, notes: str = "") -> str:
    """从一组步骤创建新技能（线性流程），建完即可 run_skill 调用。
    steps_json = JSON 步骤数组，每项 {action,value,target?,name?,...}（同 execute_steps 格式）。
    想把亲手操作录下来存，用 start_recording + stop_recording(save_as=...) 更省事。"""
    try:
        steps = json.loads(steps_json)
        assert isinstance(steps, list)
    except Exception:  # noqa: BLE001
        return "steps_json 必须是 JSON 步骤数组"
    p = _post("/api/profiles", {"name": name, "notes": notes, "steps": steps})
    return f"✅ 已创建技能「{p['name']}」（id={p['id']}，{len(p.get('steps', []))} 步）。用 run_skill 调用。"


@mcp.tool()
def update_skill(skill_id: str, name: Optional[str] = None,
                 notes: Optional[str] = None, steps_json: Optional[str] = None) -> str:
    """改一个已存技能（按 id，只传要改的字段）。改步骤传 steps_json（整组替换）。"""
    cur = next((p for p in _get("/api/profiles") if p["id"] == skill_id), None)
    if not cur:
        return f"找不到技能 {skill_id}"
    if name is not None:
        cur["name"] = name
    if notes is not None:
        cur["notes"] = notes
    if steps_json is not None:
        try:
            steps = json.loads(steps_json)
            assert isinstance(steps, list)
            cur["steps"] = steps
        except Exception:  # noqa: BLE001
            return "steps_json 必须是 JSON 步骤数组"
    p = _request("PUT", f"/api/profiles/{skill_id}", cur)
    return f"✅ 已更新技能「{p['name']}」（{len(p.get('steps', []))} 步）"


@mcp.tool()
def delete_skill(skill_id: str) -> str:
    """删除一个技能（流程）。不可恢复。"""
    r = _request("DELETE", f"/api/profiles/{skill_id}")
    return "✅ 已删除" if r.get("deleted") else "未找到该技能"


# ---------------------------------------------------------------------
# flows/ 站点流程包（站点专属，跑在子进程）
# ---------------------------------------------------------------------
@mcp.tool()
def list_flows() -> str:
    """列出 flows/ 站点流程（仓库内站点专属流程包，与技能/块不同，跑在独立子进程）。用 run_flow 跑。"""
    flows = _get("/api/flows").get("flows", [])
    if not flows:
        return "（没有站点流程）"
    out = []
    for f in flows:
        ps = "、".join(p.get("name", "") for p in f.get("params", [])) or "无"
        auto = f.get("autonomy", "")
        tag = f" [{auto}]" if auto and auto != "safe" else ""
        out.append(
            f"id={f.get('id')}「{f.get('label', '')}」{tag} 站点={f.get('site', '')}/{f.get('verb', '')} "
            f"参数: {ps} — {f.get('desc', '')}"
        )
    return "\n".join(out)


@mcp.tool()
def run_flow(flow_id: str, params: Optional[dict] = None, wait_seconds: float = 300) -> str:
    """跑一个 flows/ 站点流程（子进程）并等待结束，返回结果/错误/关键进度。
    屏幕独占：已有流程或 AI 在跑会被拒。运行期间提醒用户别碰键鼠。"""
    r = _post("/api/flows/run", {"flow_id": flow_id, "params": params or {}})
    if r.get("status") != "started":
        return f"启动失败：{json.dumps(r, ensure_ascii=False)}"
    deadline = time.time() + wait_seconds
    st: dict = {}
    while time.time() < deadline:
        st = _get("/api/flows/status")
        if not st.get("running"):
            break
        time.sleep(0.8)
    else:
        return f"⏱ 超过 {wait_seconds:.0f}s 仍在跑（后台继续，用 flow_status 跟踪，stop_flow 停止）"
    logs = _get("/api/flows/logs?since=0")
    tail = "\n".join(
        str(e.get("message") or e.get("line") or e.get("text") or e) for e in logs[-15:]
    ) if isinstance(logs, list) else ""
    if st.get("error"):
        return f"❌ 失败（returncode={st.get('returncode')}）：{st['error']}\n{tail}"
    res = st.get("result")
    res_txt = json.dumps(res, ensure_ascii=False)[:600] if res is not None else "（无结构化结果）"
    return f"✅ 结束。结果：{res_txt}\n{tail}"


@mcp.tool()
def stop_flow() -> str:
    """停止正在跑的站点流程。"""
    return json.dumps(_post("/api/flows/stop"), ensure_ascii=False)


@mcp.tool()
def flow_status() -> str:
    """看站点流程运行状态（running / result / error / 进度）。"""
    return json.dumps(_get("/api/flows/status"), ensure_ascii=False)


# ---------------------------------------------------------------------
# 多人自动回复巡逻器
#   ⚠️ 红线：白名单默认空 = 谁都不自动回复；群聊/广播红点永远跳过；
#   高风险联系人（招聘/对口机会）别交给内置 qwen，让 Claude 在环。
# ---------------------------------------------------------------------
@mcp.tool()
def autoreply_status() -> str:
    """看自动回复巡逻器状态（是否在跑、白名单、冷却等）。"""
    return json.dumps(_get("/api/autoreply/status"), ensure_ascii=False)


@mcp.tool()
def autoreply_config(patch_json: str = "") -> str:
    """不传=查看当前自动回复配置；传 patch_json（JSON 对象）=合并进配置（只改你传的键）。
    ⚠️ 红线：whitelist 默认空（谁都不回复）、群聊/广播红点永远跳过——别为图省事把人塞进白名单。
    高风险联系人（招聘/对口机会）不要用内置 qwen 自动回复，让 Claude 在环。"""
    if not patch_json.strip():
        return json.dumps(_get("/api/autoreply/config"), ensure_ascii=False)
    try:
        patch = json.loads(patch_json)
        assert isinstance(patch, dict)
    except Exception:  # noqa: BLE001
        return "patch_json 必须是 JSON 对象"
    return json.dumps(_post("/api/autoreply/config", patch), ensure_ascii=False)


@mcp.tool()
def autoreply_start() -> str:
    """启动自动回复巡逻器（按当前白名单/人设/冷却跑）。⚠️ 白名单为空则不回复任何人（这是安全默认）。
    高风险联系人别用内置 qwen。运行期间屏幕归自动化，提醒用户别碰键鼠。"""
    return json.dumps(_post("/api/autoreply/start"), ensure_ascii=False)


@mcp.tool()
def autoreply_stop() -> str:
    """停止自动回复巡逻器。"""
    return json.dumps(_post("/api/autoreply/stop"), ensure_ascii=False)


# ---------------------------------------------------------------------
# 节点图删除（list/get/create/run 已有）
# ---------------------------------------------------------------------
@mcp.tool()
def delete_graph(graph_id: str) -> str:
    """删除一个节点图。不可恢复。"""
    r = _request("DELETE", f"/api/graphs/{graph_id}")
    return "✅ 已删除" if r.get("deleted") else "未找到该图"


# ---------------------------------------------------------------------
# 环境 / 视觉 / 浏览器 / 模板 / 对话 / 内置AI
# ---------------------------------------------------------------------
@mcp.tool()
def health() -> str:
    """检查后端可达 + 权限（屏幕录制/辅助功能）。自动化跑不动时先查这个。"""
    h = _get("/api/health")
    flags = (f"屏幕录制={'✓' if h.get('screen_recording') else '✗'} "
             f"辅助功能={'✓' if h.get('accessibility') else '✗'}")
    notes = "；".join(h.get("mac_notes", []))
    return f"{'就绪' if h.get('ok') else '权限不全'}：{flags}\n{notes}"


@mcp.tool()
def list_apps() -> str:
    """列出当前运行的应用（拿准确名字给 app 切换步骤用）。"""
    apps = _get("/api/apps")
    return "\n".join(f"{a.get('name', '')}  {a.get('bundle_id', '')}".strip() for a in apps) or "（无）"


@mcp.tool()
def mark_elements(delay: float = 0.0) -> str:
    """元素打标（Set-of-Mark）：截前台窗口→切分→给每个可点元素编号（含无文字的输入框）。
    比纯 OCR 更适合让 AI 判断点哪；delay 给用户切到目标窗口的时间。"""
    data = _post("/api/vision/elements", {"delay": delay})
    els = data.get("elements", [])
    head = f"前台={data.get('front_app', '')} scale={data.get('scale')} 共 {data.get('count', 0)} 个："
    lines = [f"[{e['mark']}] {e['kind']} '{e.get('text', '')}' box={e['box']}" for e in els]
    return head + "\n" + "\n".join(lines)


@mcp.tool()
def list_templates() -> str:
    """列出图像模板（分辨率无关的按钮锚点，步骤里 mode=image 用）。"""
    ts = _get("/api/templates")
    return "\n".join(f"{t.get('id')}  {t.get('name', '')}" for t in ts) or "（无模板）"


@mcp.tool()
def capture_template(name: str, x: int, y: int, width: int, height: int) -> str:
    """把当前屏幕一块区域（像素 x,y,width,height）存为图像模板，之后步骤可 mode=image 点它，
    比硬坐标抗缩放/重绘。区域 <8px 会被拒。坐标可从 screen_text/mark_elements 的 box 取。"""
    t = _post("/api/templates/capture",
              {"name": name, "region": {"x": x, "y": y, "width": width, "height": height}})
    return f"✅ 已存模板「{t.get('name')}」 id={t.get('id')}"


@mcp.tool()
def browser_launch(url: str = "") -> str:
    """启动独立调试浏览器（CDP，端口 9222，与用户日常 Chrome 分开），用于网页录制/网页步骤。"""
    return json.dumps(_post("/api/browser/launch", {"url": url}), ensure_ascii=False)


@mcp.tool()
def browser_stop() -> str:
    """关闭独立调试浏览器。"""
    return json.dumps(_post("/api/browser/stop"), ensure_ascii=False)


@mcp.tool()
def browser_status() -> str:
    """独立调试浏览器状态。"""
    return json.dumps(_get("/api/browser/status"), ensure_ascii=False)


@mcp.tool()
def web_tabs() -> str:
    """列出调试浏览器打开的标签（CDP）。网页步骤前置检查。"""
    d = _get("/api/web/tabs")
    if not d.get("ok"):
        return f"CDP 不可用：{d.get('error', '')}（先 browser_launch）"
    return "\n".join(f"{t['title']} — {t['url']}" for t in d.get("tabs", [])) or "（无标签）"


@mcp.tool()
def delete_chat(contact: str) -> str:
    """清空与某联系人的对话记忆。不可恢复。"""
    r = _request("DELETE", f"/api/conversations/{contact}")
    return f"✅ 已删除 {r.get('deleted', 0)} 条"


@mcp.tool()
def ai_status() -> str:
    """看内置 AI 智能体是否在跑（ai_run 启动的 ReAct 循环，独立于 run_skill/run_graph）。"""
    return json.dumps(_get("/api/ai/status"), ensure_ascii=False)


@mcp.tool()
def ai_stop() -> str:
    """停止内置 AI 智能体（ai_run 的循环）。注意 stop_automation 停的是流程引擎，不停 AI。"""
    return json.dumps(_post("/api/ai/stop"), ensure_ascii=False)


@mcp.tool()
def ai_config(api_key: Optional[str] = None, model: Optional[str] = None,
              vision: Optional[bool] = None) -> str:
    """看/改内置 AI（通义千问）配置。不传任何参数=只看；传则只改对应字段（None 不动）。"""
    if api_key is None and model is None and vision is None:
        return json.dumps(_get("/api/ai/config"), ensure_ascii=False)
    body = {"api_key": api_key, "model": model, "vision": vision}
    return json.dumps(_post("/api/ai/config", body), ensure_ascii=False)


if __name__ == "__main__":
    mcp.run()
