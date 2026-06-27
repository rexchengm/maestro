from __future__ import annotations

import platform
import random
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from . import config
from .capture import capture_screen
from .coordinates import get_screen_calibration
from .humanize import AbortRequested, HumanInput, click_point_in_box, rand_lognorm, think_pause
from .matcher import (
    collect_text_items,
    find_text,
    find_unread_badges,
    match_template,
    match_template_near,
)
from .models import (
    AutomationSettings,
    Graph,
    GraphEdge,
    GraphNode,
    LogEntry,
    Profile,
    StatusResponse,
    Step,
    Target,
)
from .ocr import recognize
from .storage import SCREENSHOT_DIR, get_template, template_path


def substitute_vars(text: str | None, variables: dict[str, str]) -> str | None:
    """Replace {{item}} / {{index}} style placeholders. Pure function."""
    if not text or not variables:
        return text
    for key, val in variables.items():
        text = text.replace("{{" + key + "}}", val)
    return text


def parse_loop_list(raw: str) -> list[str]:
    """One item per line; blank lines and surrounding spaces ignored."""
    return [line.strip() for line in (raw or "").splitlines() if line.strip()]


# ---------------------------------------------------------------------
# 逻辑/控制流：块匹配 + 条件求值（纯函数，便于测试）
# ---------------------------------------------------------------------
def find_block_end(actions: list[str], start: int, open_act: str, close_act: str) -> int:
    """从 start 处的开块标记找配对的闭块标记（支持同类型嵌套）。
    没配对时返回最后一步下标（= 跳到流程末尾）。"""
    depth = 0
    for i in range(start + 1, len(actions)):
        if actions[i] == open_act:
            depth += 1
        elif actions[i] == close_act:
            if depth == 0:
                return i
            depth -= 1
    return len(actions) - 1


def match_if(actions: list[str], start: int) -> tuple[int | None, int]:
    """给 if_start 找它的 (if_else 下标或 None, if_end 下标)。内层 if 不会抢外层的。"""
    depth = 0
    else_idx: int | None = None
    for i in range(start + 1, len(actions)):
        a = actions[i]
        if a == "if_start":
            depth += 1
        elif a == "if_else" and depth == 0 and else_idx is None:
            else_idx = i
        elif a == "if_end":
            if depth == 0:
                return else_idx, i
            depth -= 1
    return else_idx, len(actions) - 1


def eval_var_condition(expr: str) -> bool:
    """变量条件求值（{{变量}} 已替换）。支持 == != >= <= > <；
    无运算符时非空即真。数字比较两边都得是数字，否则 False。"""
    expr = (expr or "").strip()
    for op in ("==", "!=", ">=", "<=", ">", "<"):
        if op in expr:
            left, right = expr.split(op, 1)
            left, right = left.strip(), right.strip()
            if op in (">=", "<=", ">", "<"):
                try:
                    lf, rf = float(left), float(right)
                except ValueError:
                    return False
                return {">=": lf >= rf, "<=": lf <= rf, ">": lf > rf, "<": lf < rf}[op]
            eq = left == right
            return eq if op == "==" else not eq
    return bool(expr)


def extract_variables(steps: list[Step]) -> list[str]:
    """收集步骤里出现的 {{变量}} 占位符（item/index 是循环内置变量，不算）。

    有占位符的流程就是一个"可参数化技能"：运行时传入变量，或由 AI 理解
    自然语言命令后自动填入。
    """
    import re

    found: list[str] = []
    pattern = re.compile(r"\{\{\s*([^{}\s]+)\s*\}\}")
    for step in steps:
        for text in (step.value, step.verify_text, step.extra, step.target.text or ""):
            for name in pattern.findall(text or ""):
                if name not in ("item", "index") and name not in found:
                    found.append(name)
    return found


class AutomationRunner:
    """Executes a profile step by step.

    Targeting strategy per step (in priority order):
      1. text   — full screenshot + Vision OCR, fuzzy match the label;
      2. image  — multi-scale template matching (also used as automatic
                  fallback when a text target has a recorded template);
      3. coordinate — normalized through screen calibration.

    All mouse/keyboard output goes through HumanInput: Bezier paths,
    Fitts's-law travel time, log-normal pauses, randomized click points.
    """

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._logs: list[LogEntry] = []
        self._seq = 0
        self._status = StatusResponse(running=False)
        self._keyboard_listener = None
        self._vars: dict[str, str] = {}
        self._base_vars: dict[str, str] = {}   # 本次运行的 {{变量}} 实参
        # python 块内联：块子进程会回调 /api/record/advance → execute_single。
        # 运行中本应拒绝单步执行，但块子进程是当前运行的一部分，故用重入计数放行。
        self._reentrant = 0

    # ------------------------------------------------------------------
    # public api (used by main.py)
    # ------------------------------------------------------------------
    def status(self) -> StatusResponse:
        with self._lock:
            return self._status.model_copy()

    def logs_since(self, since: int = 0) -> list[LogEntry]:
        with self._lock:
            return [entry for entry in self._logs if entry.seq > since][-500:]

    def start(self, profile: Profile, variables: dict[str, str] | None = None) -> None:
        with self._lock:
            if self._status.running:
                raise RuntimeError("automation is already running")
            self._stop.clear()
            self._base_vars = dict(variables or {})
            self._status = StatusResponse(
                running=True,
                active_profile_id=profile.id,
                message=f"running {profile.name}",
            )
        self._log("info", f"启动流程: {profile.name}")
        if self._base_vars:
            pretty = "，".join(f"{k}={v}" for k, v in self._base_vars.items())
            self._log("info", f"本次运行变量：{pretty}")
        missing = [v for v in extract_variables(profile.steps) if v not in self._base_vars]
        if missing:
            self._log("warn", f"流程包含未赋值的变量：{'、'.join(missing)}（将按字面执行）")
        self._thread = threading.Thread(target=self._run_profile, args=(profile,), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            self._status.stop_requested = True
            self._status.message = "stopping"
        self._log("warn", "收到停止请求")

    def _execute_step_public(self, step: Step, settings: AutomationSettings) -> str:
        """供 AI 智能体调用：执行单步，不做 running 状态检查（agent 自己串行）。"""
        self._vars = {}
        profile = Profile(name="_ai_step", settings=settings, steps=[step])
        return self._execute_step(profile, step)

    def execute_single(self, step: Step, settings: AutomationSettings) -> str:
        """Run one step synchronously — powers '边录边执行' in the recorder.
        Refuses while a full flow run is active (除非来自 python 块的重入回调)。"""
        with self._lock:
            if self._status.running and self._reentrant == 0:
                raise RuntimeError("流程正在运行，无法单步执行")
        if self._reentrant == 0:
            self._stop.clear()
        # 保存/恢复变量上下文：重入时不能冲掉外层流程的循环变量。
        saved_vars = self._vars
        self._vars = {}
        profile = Profile(name="_single_step", settings=settings, steps=[step])
        try:
            status = self._execute_step(profile, step)
        except AbortRequested:
            return "stopped"
        finally:
            self._vars = saved_vars
        self._log("success" if status == "success" else "warn",
                  f"单步执行「{step.name}」: {self._status_cn(status)}")
        return status

    def preview_block(self, block_id: str, params: dict | None,
                      settings: AutomationSettings) -> dict:
        """试跑一个块（给前端「测试块」用）。返回 {status, result}。运行中拒绝。"""
        import json as _json

        with self._lock:
            if self._status.running and self._reentrant == 0:
                raise RuntimeError("流程正在运行，无法测试块")
        self._stop.clear()
        self._vars = {}
        step = Step(action="block", value=block_id,
                    params={k: str(v) for k, v in (params or {}).items()}, out="_preview")
        profile = Profile(name="_preview_block", settings=settings, steps=[step])
        try:
            status = self._execute_step(profile, step)
        except AbortRequested:
            return {"status": "stopped", "result": None}
        out = self._vars.get("_preview")
        return {"status": status, "result": _json.loads(out) if out else None}

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    def _log(self, level: str, message: str) -> None:
        ts = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            self._seq += 1
            self._logs.append(
                LogEntry(
                    seq=self._seq,
                    ts=ts,
                    level=level,  # type: ignore[arg-type]
                    message=message,
                )
            )
            self._logs = self._logs[-1000:]
        # 持久化：界面日志重启就没了，文件留档便于事后排查
        try:
            with open(config.RUNS_DIR / "runner.log", "a", encoding="utf-8") as f:
                f.write(f"{ts} [{level}] {message}\n")
        except Exception:  # noqa: BLE001
            pass

    def _set_active_step(self, step_id: str | None, loop_index: int, message: str) -> None:
        with self._lock:
            self._status.active_step_id = step_id
            self._status.loop_index = loop_index
            self._status.message = message

    def _finish(self, message: str) -> None:
        self._stop_keyboard_listener()
        with self._lock:
            self._status = StatusResponse(running=False, message=message)
        self._log("success", message)

    def _human(self, settings: AutomationSettings) -> HumanInput:
        return HumanInput(
            should_stop=self._stop.is_set,
            corner_failsafe=settings.corner_failsafe,
        )

    def _run_profile(self, profile: Profile) -> None:
        try:
            self._start_keyboard_listener(profile.settings)
            self._countdown(profile.settings)
            self._run_loops(profile)
            if self._stop.is_set():
                self._finish("Workflow stopped")
            else:
                self._finish("Workflow completed")
        except AbortRequested as exc:
            self._log("warn", f"紧急停止: {exc}")
            self._finish("Workflow stopped")
        except Exception as exc:  # noqa: BLE001
            self._log("error", f"执行器异常: {exc}")
            self._finish("Workflow failed")

    def _countdown(self, settings: AutomationSettings) -> None:
        delay = max(settings.start_delay, 0.0)
        if delay <= 0:
            return
        self._log("info", f"{delay:.0f} 秒后开始执行，请切换到目标窗口…")
        end = time.time() + delay
        while time.time() < end:
            if self._stop.is_set():
                return
            time.sleep(0.1)

    def _run_loops(self, profile: Profile) -> None:
        settings = profile.settings
        start = time.time()
        loop_index = 0
        loop_items = parse_loop_list(settings.loop_list) if settings.loop_mode == "list" else []
        if settings.loop_mode == "list" and not loop_items:
            self._log("warn", "循环列表为空，没有可执行的内容")
            return
        while not self._stop.is_set():
            loop_index += 1
            if not self._should_run_loop(settings, loop_index, start, loop_items):
                break
            self._vars = {**self._base_vars, "index": str(loop_index)}
            if loop_items:
                self._vars["item"] = loop_items[loop_index - 1]
                self._log("info", f"第 {loop_index}/{len(loop_items)} 项: {self._vars['item']}")
            else:
                self._log("info", f"第 {loop_index} 轮开始")
            step_index = 0
            loop_stack: list[dict] = []   # 循环块栈（支持嵌套）
            while step_index < len(profile.steps):
                if self._stop.is_set():
                    return
                step = profile.steps[step_index]
                if not step.enabled:
                    step_index += 1
                    continue

                # ---- 循环块控制（不算动作，由引擎直接处理）----
                if step.action == "loop_start":
                    self._set_active_step(step.id, loop_index, f"step {step_index + 1}: {step.name}")
                    state = self._loop_begin(step, settings)
                    if state is None:
                        end_i = self._find_loop_end(profile.steps, step_index)
                        self._log("info", f"循环「{step.name}」没有可执行项，跳过循环体")
                        step_index = end_i + 1
                        continue
                    state["start_idx"] = step_index
                    loop_stack.append(state)
                    self._apply_loop_vars(state)
                    self._log("info", self._loop_msg(state))
                    step_index += 1
                    continue

                if step.action == "loop_end":
                    if not loop_stack:
                        self._log("warn", "「循环结束」前面没有「循环开始」，已忽略")
                        step_index += 1
                        continue
                    state = loop_stack[-1]
                    if self._loop_advance(state, step, settings):
                        self._apply_loop_vars(state)
                        self._log("info", self._loop_msg(state))
                        step_index = state["start_idx"] + 1
                    else:
                        self._vars = state["prev_vars"]
                        loop_stack.pop()
                        self._log("info", "循环结束")
                        step_index += 1
                    continue

                # ---- 条件分支（if / else / endif）----
                if step.action == "if_start":
                    actions = [s.action for s in profile.steps]
                    else_i, end_i = match_if(actions, step_index)
                    self._set_active_step(step.id, loop_index, f"step {step_index + 1}: {step.name}")
                    cond = self._eval_condition(step, settings)
                    self._log("info", f"条件「{step.name}」→ {'成立' if cond else '不成立'}")
                    if cond:
                        step_index += 1                      # 进 then 分支
                    elif else_i is not None:
                        step_index = else_i + 1              # 进 else 分支
                    else:
                        step_index = end_i + 1               # 无 else，跳过整块
                    continue

                if step.action == "if_else":
                    # 自然走到 else 说明 then 分支已执行完 → 跳过 else 分支
                    actions = [s.action for s in profile.steps]
                    step_index = find_block_end(actions, step_index, "if_start", "if_end") + 1
                    continue

                if step.action == "if_end":
                    step_index += 1
                    continue

                # ---- 跳出最内层循环 ----
                if step.action == "loop_break":
                    if loop_stack:
                        state = loop_stack.pop()
                        self._vars = state["prev_vars"]
                        actions = [s.action for s in profile.steps]
                        end_i = find_block_end(actions, state["start_idx"], "loop_start", "loop_end")
                        self._log("info", "跳出循环（break）")
                        step_index = end_i + 1
                    else:
                        self._log("warn", "「跳出循环」不在任何循环内，已忽略")
                        step_index += 1
                    continue

                self._set_active_step(step.id, loop_index, f"step {step_index + 1}: {step.name}")

                # A person glances at the screen before each action.
                if settings.humanize:
                    self._sleep(think_pause())

                status = self._execute_step(profile, step)
                ok = status == "success"
                self._log("success" if ok else "warn",
                          f"步骤 {step_index + 1}「{step.name}」: {self._status_cn(status)}")
                if not ok:
                    self._save_failure_shot(step)
                    if step.fail_skip > 0:
                        self._log("warn", f"失败分支：跳过接下来 {step.fail_skip} 个步骤")
                        step_index += step.fail_skip
                    elif status in {"not_found", "timeout", "verify_failed"}:
                        # No failure branch configured: stop instead of
                        # blindly clicking through the rest of the flow.
                        self._log("error", "目标未找到且未配置失败分支，停止本次执行")
                        self.stop()
                        return
                step_index += 1

    # ------------------------------------------------------------------
    # 图执行（GraphRunner）—— 纯加法：与线性 _run_loops 并存，复用 _execute_step /
    # _eval_condition。遍历真节点图（start/action/block/if/end），支持环（带最大步数
    # 安全阀）。屏幕独占，故顺序执行、不真并行。见 docs/graph-model.md。
    # ------------------------------------------------------------------
    GRAPH_MAX_STEPS = 2000   # 安全阀：防回边（环）造成的死循环

    def start_graph(self, graph: Graph, variables: dict[str, str] | None = None) -> None:
        """后台线程跑一张图（镜像 start()/_run_profile）。运行中拒绝。"""
        with self._lock:
            if self._status.running:
                raise RuntimeError("automation is already running")
            self._stop.clear()
            self._base_vars = dict(variables or {})
            self._status = StatusResponse(
                running=True,
                active_profile_id=graph.id,
                message=f"running {graph.name}",
            )
        self._log("info", f"启动图: {graph.name}")
        if self._base_vars:
            pretty = "，".join(f"{k}={v}" for k, v in self._base_vars.items())
            self._log("info", f"本次运行变量：{pretty}")
        self._thread = threading.Thread(target=self._run_graph, args=(graph,), daemon=True)
        self._thread.start()

    def _run_graph(self, graph: Graph) -> None:
        try:
            self._start_keyboard_listener(graph.settings)
            self._countdown(graph.settings)
            self._vars = {**self._base_vars}
            self._traverse_graph(graph)
            if self._stop.is_set():
                self._finish("Workflow stopped")
            else:
                self._finish("Workflow completed")
        except AbortRequested as exc:
            self._log("warn", f"紧急停止: {exc}")
            self._finish("Workflow stopped")
        except Exception as exc:  # noqa: BLE001
            self._log("error", f"执行器异常: {exc}")
            self._finish("Workflow failed")

    def _traverse_graph(self, graph: Graph) -> None:
        """图遍历：用显式栈做 DFS，天然支持单出边/分支/环/扇出（顺序执行各子树）。"""
        nodes = {n.id: n for n in graph.nodes}
        out_edges: dict[str, list[GraphEdge]] = {}
        indeg: dict[str, int] = {n.id: 0 for n in graph.nodes}
        for e in graph.edges:
            out_edges.setdefault(e.source, []).append(e)
            if e.target in indeg:
                indeg[e.target] += 1

        entry = self._graph_entry(graph, indeg)
        if entry is None:
            self._log("warn", "图没有可执行的入口节点（缺 start 且无无入边节点）")
            return

        steps_run = 0
        stack: list[str] = [entry.id]
        while stack and not self._stop.is_set():
            node = nodes.get(stack.pop())
            if node is None:
                continue
            steps_run += 1
            if steps_run > self.GRAPH_MAX_STEPS:
                self._log("warn", f"图执行超过 {self.GRAPH_MAX_STEPS} 步，强制停止（防止死循环）")
                self.stop()
                return
            self._set_active_node(node.id, f"节点 {node.label or node.type}")
            nexts = self._exec_graph_node(graph, node, out_edges.get(node.id, []))
            # 逆序入栈，使多条出边按声明顺序依次执行（顺序子树，非并行）
            for nid in reversed(nexts):
                stack.append(nid)

    @staticmethod
    def _graph_entry(graph: Graph, indeg: dict[str, int]) -> GraphNode | None:
        starts = [n for n in graph.nodes if n.type == "start"]
        if starts:
            return starts[0]
        no_in = [n for n in graph.nodes if indeg.get(n.id, 0) == 0]
        if no_in:
            return no_in[0]
        return graph.nodes[0] if graph.nodes else None

    def _exec_graph_node(
        self, graph: Graph, node: GraphNode, out_edges: list[GraphEdge]
    ) -> list[str]:
        """执行一个节点，返回下一批要走的目标节点 id。"""
        if node.type in ("start", "end"):
            return [e.target for e in out_edges]

        if node.type == "if":
            cond = self._eval_graph_condition(node, graph.settings)
            self._log("info", f"条件「{node.label}」→ {'成立' if cond else '不成立'}")
            return self._graph_if_next(node, out_edges, cond)

        if node.type == "action":
            if node.step is None:
                self._log("warn", f"动作节点「{node.label}」缺少 step，跳过")
            else:
                status = self._execute_step(self._graph_profile(graph), node.step)
                self._log("success" if status == "success" else "warn",
                          f"节点「{node.label or node.step.name}」: {self._status_cn(status)}")
            return [e.target for e in out_edges]

        if node.type == "block":
            if not node.block_id:
                self._log("warn", f"块节点「{node.label}」缺少 block_id，跳过")
            else:
                step = Step(action="block", value=node.block_id,
                            params=dict(node.params or {}), out=node.out or "")
                status = self._execute_step(self._graph_profile(graph), step)
                self._log("success" if status == "success" else "warn",
                          f"块节点「{node.label or node.block_id}」: {self._status_cn(status)}")
            return [e.target for e in out_edges]

        self._log("warn", f"未知节点类型「{node.type}」，跳过")
        return [e.target for e in out_edges]

    @staticmethod
    def _graph_profile(graph: Graph) -> Profile:
        """给 _execute_step 用的一次性 Profile（只为带上 settings，镜像 execute_single）。"""
        return Profile(name=f"_graph_{graph.id}", settings=graph.settings, steps=[])

    def _eval_graph_condition(self, node: GraphNode, settings: AutomationSettings) -> bool:
        """图 if 节点条件求值：把节点条件包成 if_start 步骤，复用 _eval_condition（与线性
        引擎完全同一套逻辑，不另写分支）。"""
        step = Step(action="if_start", extra=(node.cond_kind or "text"), value=node.cond or "")
        return self._eval_condition(step, settings)

    @staticmethod
    def _graph_if_next(node: GraphNode, out_edges: list[GraphEdge], cond: bool) -> list[str]:
        want = "true" if cond else "false"
        matching = [e.target for e in out_edges if e.branch == want]
        if matching:
            return matching
        # 没标 branch 的出边当无条件边（容错：if 也能接普通边）
        return [e.target for e in out_edges if not e.branch]

    def _set_active_node(self, node_id: str | None, message: str) -> None:
        with self._lock:
            self._status.active_node_id = node_id
            self._status.message = message

    # ------------------------------------------------------------------
    # 循环块（loop_start / loop_end）
    # ------------------------------------------------------------------
    def _find_loop_end(self, steps: list[Step], start_index: int) -> int:
        """找到与 start_index 处 loop_start 配对的 loop_end（支持嵌套）。
        没配对时返回最后一步的下标（等于跳到流程末尾）。"""
        depth = 0
        for i in range(start_index + 1, len(steps)):
            if not steps[i].enabled:
                continue
            if steps[i].action == "loop_start":
                depth += 1
            elif steps[i].action == "loop_end":
                if depth == 0:
                    return i
                depth -= 1
        return len(steps) - 1

    def _loop_begin(self, step: Step, settings: AutomationSettings) -> dict | None:
        """初始化循环状态；返回 None 表示循环体一次都不执行。"""
        prev = dict(self._vars)
        kind = step.loop_kind
        if kind == "list":
            items = parse_loop_list(substitute_vars(step.value, self._vars) or "")
            if not items:
                return None
            return {"kind": "list", "items": items, "i": 0, "prev_vars": prev, "guard": 0}
        if kind == "count":
            try:
                n = int(float(substitute_vars(step.value, self._vars) or "0"))
            except ValueError:
                n = 0
            if n <= 0:
                return None
            return {"kind": "count", "n": n, "i": 0, "prev_vars": prev, "guard": 0}
        if kind == "while":
            cond = (substitute_vars(step.value, self._vars) or "").strip()
            if not cond or not self._while_holds(cond):
                return None
            return {"kind": "while", "cond": cond, "i": 0, "prev_vars": prev, "guard": 0}
        # screen：把框选区域里的文字采集为数组
        items = self._collect_items(step)
        if not items:
            return None
        return {
            "kind": "screen", "items": items, "i": 0, "seen": set(items),
            "step": step, "prev_vars": prev, "guard": 0, "pages": 0,
        }

    def _while_holds(self, cond: str) -> bool:
        invert = cond.startswith("!")
        text = cond[1:].strip() if invert else cond
        if not text:
            return False
        shot = capture_screen()
        found = find_text(text, recognize(shot), shot) is not None
        return (not found) if invert else found

    def _eval_condition(self, step: Step, settings: AutomationSettings) -> bool:
        """if_start 的条件求值。判断类型存在 step.extra：

        - text     : 屏幕上**等到**该文字出现（OCR，最长等 timeout 秒）→ 真
        - not_text : 等不到该文字（适合"如果没弹窗"）→ 真
        - web      : 网页 CSS 选择器元素在 timeout 内出现（CDP）→ 真
        - var      : 变量表达式，如 {{n}}==3 / {{x}}!=空（== != >= <= > <）
        """
        kind = (step.extra or "text").strip() or "text"
        operand = substitute_vars(step.value, self._vars) or ""
        timeout = step.timeout if step.timeout is not None else 5.0
        if kind == "var":
            return eval_var_condition(operand)
        if not operand.strip():
            return False
        if kind == "web":
            from .webdriver import CDPError, ChromeCDP
            try:
                return ChromeCDP().wait(operand, timeout, sleep=self._sleep)
            except CDPError:
                return False
        appeared = self._wait_for_text(operand, timeout, settings)
        return (not appeared) if kind == "not_text" else appeared

    def _apply_loop_vars(self, state: dict) -> None:
        base = dict(state["prev_vars"])
        if state["kind"] in ("list", "screen"):
            base["item"] = state["items"][state["i"]]
        base["index"] = str(state["i"] + 1)
        self._vars = base

    def _loop_msg(self, state: dict) -> str:
        kind = state["kind"]
        if kind in ("list", "screen"):
            total = len(state["items"])
            return f"循环第 {state['i'] + 1}/{total} 项：{state['items'][state['i']]}"
        if kind == "count":
            return f"循环第 {state['i'] + 1}/{state['n']} 次"
        return f"while 循环第 {state['i'] + 1} 次"

    def _loop_advance(self, state: dict, end_step: Step, settings: AutomationSettings) -> bool:
        """到达 loop_end：还有下一项返回 True（跳回循环体开头）。"""
        state["guard"] += 1
        if state["guard"] > 1000:
            self._log("warn", "循环超过 1000 次，强制退出")
            return False
        kind = state["kind"]
        if kind == "count":
            state["i"] += 1
            return state["i"] < state["n"]
        if kind == "list":
            state["i"] += 1
            return state["i"] < len(state["items"])
        if kind == "while":
            state["i"] += 1
            return self._while_holds(state["cond"])
        # screen：本页耗尽后按配置翻页，重新采集并去重
        state["i"] += 1
        if state["i"] < len(state["items"]):
            return True
        try:
            lines = int(float(end_step.value or "0"))
        except ValueError:
            lines = 0
        if lines == 0:
            return False
        state["pages"] += 1
        if state["pages"] > 50:
            self._log("warn", "翻页超过 50 页，停止")
            return False
        self._page_scroll(state["step"], lines, settings)
        fresh = self._collect_items(state["step"])
        new_items = [t for t in fresh if t not in state["seen"]]
        if not new_items:
            self._log("info", "翻页后没有新条目，循环收尾")
            return False
        self._log("info", f"翻页采集到 {len(new_items)} 个新条目")
        state["items"] = new_items
        state["seen"].update(new_items)
        state["i"] = 0
        return True

    def _collect_items(self, step: Step) -> list[str]:
        shot = capture_screen()
        region = None
        if step.target.region_norm and len(step.target.region_norm) == 4:
            region = tuple(step.target.region_norm)
        exclude = substitute_vars(step.extra, self._vars) or ""
        pairs = collect_text_items(
            recognize(shot), shot.width_px, shot.height_px,
            region_norm=region, exclude=exclude,
        )
        return [text for (text, _box) in pairs]

    def _page_scroll(self, loop_step: Step, lines: int, settings: AutomationSettings) -> None:
        """把鼠标移到采集区域中心再滚动（滚轮作用于光标下的窗口）。"""
        from .capture import screen_size_pts

        human = self._human(settings)
        w, h = screen_size_pts()
        region = loop_step.target.region_norm
        if region and len(region) == 4:
            cx = (region[0] + region[2] / 2) * w
            cy = (region[1] + region[3] / 2) * h
        else:
            cx, cy = w / 2, h / 2
        human.move_to((cx, cy))
        human.scroll(lines)
        self._sleep(rand_lognorm(0.8, 0.4, 0.4, 2.0) if settings.humanize else 0.5)

    @staticmethod
    def _status_cn(status: str) -> str:  # noqa: D401
        # 中文化的步骤结果，直接进运行日志
        return {
            "success": "成功",
            "not_found": "未找到目标",
            "timeout": "等待超时",
            "verify_failed": "结果验证失败",
            "error": "出错",
        }.get(status, status)

    def _should_run_loop(
        self,
        settings: AutomationSettings,
        loop_index: int,
        start: float,
        loop_items: list[str] | None = None,
    ) -> bool:
        mode = settings.loop_mode
        if mode == "list":
            return loop_index <= len(loop_items or [])
        if mode == "once":
            return loop_index <= 1
        if mode == "forever":
            return True
        if mode == "count":
            return loop_index <= int(settings.loop_value)
        elapsed = time.time() - start
        if mode == "seconds":
            return elapsed < settings.loop_value
        if mode == "minutes":
            return elapsed < settings.loop_value * 60
        if mode == "hours":
            return elapsed < settings.loop_value * 3600
        return False

    # ------------------------------------------------------------------
    # step execution
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # 封装块（block 动作）—— 纯加法：按 kind 执行可复用块，结果写入 out 变量
    # ------------------------------------------------------------------
    def _grab_texts(self) -> tuple[list[dict], float, tuple[float, float]]:
        """整屏截图 + OCR → ([{text,box}], scale, (逻辑宽,逻辑高))。供 extract 块用。"""
        from .capture import capture_screen
        from .ocr import recognize

        shot = capture_screen()
        texts = [{"text": l.text, "box": list(l.box_px)} for l in recognize(shot)]
        wh = (shot.width_px / shot.scale, shot.height_px / shot.scale)
        return texts, shot.scale, wh

    def _execute_block(self, profile: Profile, step: Step) -> str:
        from . import blocks as blocks_mod

        block = blocks_mod.get_block(step.value)
        if not block:
            self._log("error", f"找不到封装块「{step.value}」")
            return "not_found"
        params = {k: (substitute_vars(v, self._vars) or "")
                  for k, v in (step.params or {}).items()}
        kind = block.get("kind")
        name = block.get("name", step.value)
        if kind == "steps":
            return self._run_block_steps(profile, block, params)
        if kind == "extract":
            return self._run_block_extract(block, params, step.out)
        if kind == "python":
            return self._run_block_python(block, params, step.out)
        if kind == "flow":
            return self._run_block_flow(profile, block, params)
        self._log("warn", f"块「{name}」类型 {kind} 未知，本步跳过")
        return "success"

    def _run_block_steps(self, profile: Profile, block: dict, params: dict[str, str]) -> str:
        """steps 块：参数并入变量上下文，顺序执行块内步骤；块结束后恢复外层变量。"""
        saved = dict(self._vars)
        self._vars = {**self._vars, **params}
        try:
            for sd in block.get("impl", {}).get("steps", []):
                sub = sd if isinstance(sd, Step) else Step(**sd)
                if not sub.enabled:
                    continue
                status = self._execute_step(profile, sub)
                if status != "success" and sub.fail_skip == 0:
                    return status
        finally:
            self._vars = saved
        return "success"

    def _run_block_extract(self, block: dict, params: dict[str, str], out_var: str) -> str:
        """extract 块：截屏 OCR → 套规则 → 行数组 JSON 写入 out 变量。"""
        import json

        from . import extract as extract_mod

        texts, scale, wh = self._grab_texts()
        rule = block.get("impl", {}).get("rule", {})
        rows = extract_mod.apply_rule(texts, scale, rule, screen_wh=wh)
        if out_var:
            self._vars[out_var] = json.dumps(rows, ensure_ascii=False)
        tail = f" → {{{{{out_var}}}}}" if out_var else ""
        self._log("info", f"提取「{block.get('name', '')}」{len(rows)} 行{tail}")
        return "success"

    def _run_block_python(self, block: dict, params: dict[str, str], out_var: str) -> str:
        """python 块：把 flows/ 的动词当子进程跑（它会回调 /api/record/advance 驱动屏幕）。
        引擎在此阻塞等待；期间用重入计数放行子进程的单步回调。__RESULT__ 写入 out 变量。"""
        import json
        import subprocess
        from pathlib import Path

        flow_id = block.get("impl", {}).get("flow_id")
        if not flow_id:
            self._log("error", f"python 块「{block.get('name', '')}」缺 flow_id")
            return "error"
        flows_dir = Path(__file__).resolve().parents[2] / "flows"
        run_py = flows_dir / "run.py"
        if not run_py.exists():
            self._log("error", "找不到 flows/run.py")
            return "error"
        argv = ["python3", str(run_py), flow_id, json.dumps(params, ensure_ascii=False)]
        result = None
        rc = None
        self._reentrant += 1
        try:
            proc = subprocess.Popen(argv, cwd=str(flows_dir), stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, bufsize=1)
            assert proc.stdout is not None
            for raw in proc.stdout:
                line = raw.rstrip("\n")
                if line.startswith("__RESULT__ "):
                    try:
                        result = json.loads(line[len("__RESULT__ "):])
                    except json.JSONDecodeError:
                        pass
                elif line.startswith("__ERROR__ "):
                    self._log("error", line[len("__ERROR__ "):])
                elif line.startswith("__PROGRESS__ "):
                    pass
                elif line.strip():
                    self._log("info", line[:200])
                if self._stop.is_set():
                    proc.terminate()
                    break
            proc.wait()
            rc = proc.returncode
        finally:
            self._reentrant -= 1
        if out_var and result is not None:
            self._vars[out_var] = json.dumps(result, ensure_ascii=False)
        if rc not in (0, None):
            self._log("warn", f"python 块「{block.get('name', '')}」退出码 {rc}")
            return "error"
        return "success"

    def _run_block_flow(self, profile: Profile, block: dict, params: dict[str, str]) -> str:
        """flow 块：把一个已存 profile 的步骤当子流程**线性**内联跑（内部 loop/if 不在内联展开，
        需要循环请把它作为独立流程运行）。参数并入变量，结束后恢复外层变量。"""
        from .storage import get_profile

        sub_id = block.get("impl", {}).get("profile_id")
        sub = get_profile(sub_id) if sub_id else None
        if not sub:
            self._log("error", f"flow 块找不到子流程「{sub_id}」")
            return "not_found"
        if any(s.action in {"loop_start", "if_start"} for s in sub.steps):
            self._log("warn", f"子流程「{sub.name}」含循环/条件，内联仅按线性执行")
        saved = dict(self._vars)
        self._vars = {**self._vars, **params}
        try:
            for sub_step in sub.steps:
                if not sub_step.enabled:
                    continue
                status = self._execute_step(sub, sub_step)
                if status != "success" and sub_step.fail_skip == 0:
                    return status
        finally:
            self._vars = saved
        return "success"

    def _execute_step(self, profile: Profile, step: Step) -> str:
        settings = profile.settings
        human = self._human(settings)

        # Apply {{item}} / {{index}} variables on a copy — the stored flow
        # is never mutated across loop iterations.
        if self._vars:
            step = step.model_copy(deep=True)
            step.value = substitute_vars(step.value, self._vars) or ""
            step.verify_text = substitute_vars(step.verify_text, self._vars) or ""
            step.extra = substitute_vars(step.extra, self._vars) or ""
            if step.target.text:
                step.target.text = substitute_vars(step.target.text, self._vars)

        try:
            action = step.action

            if action in {"loop_start", "loop_end", "if_start", "if_else", "if_end", "loop_break"}:
                # 流程控制标记：只在运行整个流程时由引擎处理，单步执行视为空操作
                return "success"

            if action == "block":
                return self._execute_block(profile, step)

            if action == "app":
                from .apps import activate_app

                name = step.value.strip()
                if not name:
                    self._log("error", "切换应用步骤没有填应用名称")
                    return "error"
                timeout = step.timeout if step.timeout is not None else settings.default_timeout
                if activate_app(name, timeout=max(timeout, 3.0), sleep=self._sleep):
                    self._log("info", f"已切换到「{name}」")
                    # 给界面一点出场动画/Space 切换的时间
                    self._sleep(rand_lognorm(0.6, 0.35, 0.3, 2.0) if settings.humanize else 0.5)
                    return self._verify(step, settings)
                self._log("warn", f"找不到也打不开应用「{name}」（检查名字，或先手动打开它）")
                return "timeout"

            if action == "click_unread":
                found = self._find_unread(step, settings)
                if found is None:
                    return "not_found"
                point_pts, box_pts = found
                human.click(point_pts, target_w=box_pts[2] if box_pts else 18.0)
                self._settle(settings)
                return self._verify(step, settings)

            if action in {"web_goto", "web_click", "web_input", "web_wait"}:
                return self._execute_web(profile, step, settings)

            if action in {"click", "double_click", "right_click", "hover"}:
                found = self._resolve_target(profile, step)
                if found is None:
                    return "not_found"
                point_pts, box_pts = found
                if box_pts is not None and settings.humanize:
                    point_pts = click_point_in_box(box_pts)
                elif settings.humanize:
                    point_pts = (point_pts[0] + random.gauss(0, 1.0),
                                 point_pts[1] + random.gauss(0, 1.0))
                target_w = box_pts[2] if box_pts else 24.0

                if action == "hover":
                    human.move_to(point_pts, target_w)
                else:
                    button = "right" if action == "right_click" else "left"
                    count = 2 if action == "double_click" else 1
                    human.click(point_pts, button=button, count=count, target_w=target_w)
                self._settle(settings)
                return self._verify(step, settings)

            if action == "input":
                human.type_text(step.value)
                self._settle(settings)
                return self._verify(step, settings)

            if action == "wait":
                seconds = float(step.value or "0") / max(settings.playback_speed, 0.1)
                if settings.humanize:
                    seconds *= random.uniform(0.95, 1.10)
                self._sleep(seconds)
                return "success"

            if action == "wait_text":
                text = (step.target.text or step.value or "").strip()
                if not text:
                    return "error"
                timeout = step.timeout if step.timeout is not None else settings.default_timeout
                if self._wait_for_text(text, timeout, settings):
                    return "success"
                return "timeout"

            if action == "scroll":
                human.scroll(int(float(step.value or "0")))
                self._settle(settings)
                return self._verify(step, settings)

            if action == "hotkey":
                human.hotkey(self._parse_hotkey(step.value))
                self._settle(settings)
                return self._verify(step, settings)

            if action == "screenshot":
                target = Path(step.value).expanduser() if step.value.strip() else SCREENSHOT_DIR
                if target.suffix == "":
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                shot = capture_screen()
                name = f"screen_{time.strftime('%Y%m%d_%H%M%S')}.png"
                final_path = target / name if target.is_dir() else target
                shot.save_png(final_path)
                self._log("info", f"已保存截图: {final_path}")
                return "success"

            if action == "drag":
                start, end = self._parse_drag(step.value)
                human.drag((float(start[0]), float(start[1])), (float(end[0]), float(end[1])))
                self._settle(settings)
                return self._verify(step, settings)

            if action == "alert":
                self._notify(step.value or "Automation alert")
                return "success"

            if action == "sound":
                print("\a", end="", flush=True)
                return "success"

            if action == "stop":
                self.stop()
                return "success"

            # ---- 对话自动化节点：自动回复的透明流程积木 ----
            if action == "triage_unread":
                return self._exec_triage_unread(step, settings)
            if action == "read_chat":
                return self._exec_read_chat(step)
            if action == "ai_reply":
                return self._exec_ai_reply(step)
            if action == "focus_input":
                return self._exec_focus_input(step, settings)
            if action == "log_chat":
                return self._exec_log_chat(step)

        except AbortRequested:
            raise
        except TimeoutError:
            return "timeout"
        except Exception as exc:  # noqa: BLE001
            self._log("error", f"步骤执行出错: {exc}")
            return "error"
        return "error"

    def _settle(self, settings: AutomationSettings) -> None:
        """Short pause after an action — a human watches the result land."""
        if settings.humanize:
            self._sleep(rand_lognorm(0.35, 0.45, 0.12, 1.6))
        elif settings.settle_delay > 0:
            self._sleep(settings.settle_delay)

    # ------------------------------------------------------------------
    # 对话自动化节点：把自动回复拆成可拖拽的流程积木。
    # 任何带"红点+左右气泡"的 IM 都适用；记忆和冷却全局共享。
    # 失败语义统一为 not_found → 在流程里配「失败跳过 N 步」走空转分支。
    # ------------------------------------------------------------------
    def _exec_triage_unread(self, step: Step, settings: AutomationSettings) -> str:
        """分诊未读：白名单红点 → 点开会话并设 {{联系人}}。
        没红点时，若当前打开的会话就是白名单的人且对方收尾，也算命中
        （同一人连发的第二条不出红点，只能这样补）。
        value=白名单（空=用配置）；extra=平台布局预设名（空=微信）。"""
        from . import autoreply
        from .matcher import find_unread_badges
        from .ocr import recognize
        from .windows import frontmost_window_bounds

        human = self._human(settings)
        whitelist = autoreply.step_whitelist(step.value)
        if not whitelist:
            self._log("error", "分诊未读：白名单为空（步骤参数留空时，需先在自动回复配置里加联系人）")
            return "error"
        lay_name = (step.extra or "").strip()
        lay = autoreply.get_layout(lay_name)
        app_name = lay.get("app") or lay_name or "微信"
        shot = capture_screen()
        texts = autoreply.texts_pts(recognize(shot), shot.scale)
        badges = find_unread_badges(shot.image, shot.scale,
                                    region_norm=autoreply.sidebar_region(shot, app_name, lay))
        hits = autoreply.match_badges_to_contacts(badges, texts, whitelist, shot.scale,
                                                  band=lay["row_band_pts"])
        if hits:
            contact, (cx, cy) = hits[0]
            human.click((cx, cy), target_w=120.0)
            self._settle(settings)
            self._sleep(0.9)
            self._vars["联系人"] = contact
            self._log("info", f"分诊：「{contact}」有未读，已点开会话")
            return "success"
        bounds = frontmost_window_bounds()
        if bounds:
            parsed = autoreply.split_bubbles(texts, bounds, whitelist, lay)
            if parsed["title"] and parsed["last_role"] == "them":
                self._vars["联系人"] = parsed["title"]
                self._log("info", f"分诊：当前打开的「{parsed['title']}」有待回内容")
                return "success"
        return "not_found"

    def _exec_read_chat(self, step: Step) -> str:
        """读会话入记忆：标题确认身份 → 对方消息入对话库 → 设 {{对方消息}}。
        没有需要回的内容（自己收尾/没新消息且不欠账）→ not_found。"""
        from . import autoreply, conversations
        from .ocr import recognize
        from .windows import frontmost_window_bounds

        contact = (step.value or "").strip() or str(self._vars.get("联系人", "")).strip()
        if not contact:
            self._log("error", "读会话：不知道联系人是谁（前面放「分诊未读」，或在参数里填名字）")
            return "error"
        bounds = frontmost_window_bounds()
        if not bounds:
            return "not_found"
        shot = capture_screen()
        parsed = autoreply.split_bubbles(
            autoreply.texts_pts(recognize(shot), shot.scale), bounds, [contact],
            autoreply.get_layout(step.extra))
        if parsed["title"] != contact:
            self._log("warn", f"读会话：当前会话不是「{contact}」，防串聊，跳过")
            return "not_found"
        fresh = 0
        for msg in parsed["them"][-6:]:
            if conversations.add_message(contact, "them", msg, source="ocr"):
                fresh += 1
        if fresh:
            self._log("info", f"读会话：「{contact}」新消息 {fresh} 条，最新：{parsed['them'][-1]}")
        db_last = conversations.recent(contact, limit=1)
        db_last_role = db_last[0]["role"] if db_last else None
        if not autoreply.chat_needs_reply(fresh, parsed["last_role"], db_last_role):
            return "not_found"
        if parsed["them"]:
            self._vars["对方消息"] = parsed["them"][-1]
        self._vars["联系人"] = contact
        return "success"

    def _exec_ai_reply(self, step: Step) -> str:
        """AI 生成回复：{{联系人}} 的对话记忆 + 人设 → 设 {{回复内容}}。
        冷却中 / AI 决定不回 → not_found。value=人设（空=用自动回复配置）。"""
        from . import ai, autoreply, conversations

        contact = str(self._vars.get("联系人", "")).strip()
        if not contact:
            self._log("error", "AI回复：缺少 {{联系人}}（前面先放「分诊未读」或「读会话」）")
            return "error"
        cfg = autoreply.load_config()
        cd = autoreply.engine_cooldown(cfg)
        if not cd.allow(contact):
            self._log("info", f"AI回复：「{contact}」在冷却期/每小时上限内，本轮不回")
            return "not_found"
        persona = (step.value or "").strip() or cfg["contacts"].get(contact, {}).get("persona", "")
        try:
            decision = ai.compose_reply(
                contact, persona, conversations.brief(contact, limit=cfg["history_limit"]))
        except Exception as exc:  # noqa: BLE001
            self._log("warn", f"AI回复：生成失败：{exc}")
            return "error"
        if decision.get("skip") or not str(decision.get("reply", "")).strip():
            self._log("info", f"AI回复：决定不回（{decision.get('reason') or '无需回复'}）")
            return "not_found"
        reply = str(decision["reply"]).strip()
        self._vars["回复内容"] = reply
        cd.stamp(contact)
        self._log("info", f"AI回复：拟好给「{contact}」的回复：{reply}")
        return "success"

    def _exec_focus_input(self, step: Step, settings: AutomationSettings) -> str:
        """点聊天输入框：窗口底部输入区，窗口相对定位（分辨率无关）。
        value=应用名（空=当前前台窗口）；extra=平台布局预设名（空=微信）。"""
        from . import autoreply
        from .windows import frontmost_window_bounds

        bounds = frontmost_window_bounds((step.value or "").strip() or None)
        if not bounds:
            return "not_found"
        human = self._human(settings)
        human.click(autoreply.input_click_point(bounds, autoreply.get_layout(step.extra)),
                    target_w=200.0)
        self._settle(settings)
        return "success"

    def _exec_log_chat(self, step: Step) -> str:
        """写一条消息进对话记忆库。value=内容（支持 {{变量}}），
        extra=角色 me/them（默认 me），联系人取 {{联系人}}。"""
        from . import conversations

        contact = str(self._vars.get("联系人", "")).strip()
        text = (step.value or "").strip()
        role = (step.extra or "").strip() or "me"
        if not contact or not text:
            self._log("error", "记入对话库：缺少联系人或内容")
            return "error"
        try:
            conversations.add_message(contact, role, text,
                                      source="sent" if role == "me" else "ocr")
        except ValueError as exc:
            self._log("error", f"记入对话库失败：{exc}")
            return "error"
        return "success"

    def _detect_interval(self, settings: AutomationSettings) -> float:
        """Pause between locate attempts. Humanized: ~0.5–2.5 s, jittered."""
        if settings.humanize:
            return rand_lognorm(config.LOCATE_POLL_BASE, 0.4, 0.45, 2.6)
        return settings.detect_interval

    # ------------------------------------------------------------------
    # unread badges & web steps
    # ------------------------------------------------------------------
    def _find_unread(
        self, step: Step, settings: AutomationSettings
    ) -> tuple[tuple[float, float], tuple[float, float, float, float] | None] | None:
        """Locate the Nth red unread badge on screen (top to bottom)."""
        timeout = step.timeout if step.timeout is not None else settings.default_timeout
        deadline = time.time() + max(timeout, 0.5)
        while True:
            if self._stop.is_set():
                return None
            shot = capture_screen()
            region = None
            if step.target.region_norm and len(step.target.region_norm) == 4:
                region = tuple(step.target.region_norm)
            badges = find_unread_badges(shot.image, shot.scale, region_norm=region)
            if badges:
                idx = min(max(step.target.match_index, 0), len(badges) - 1)
                box_pts = shot.px_box_to_pts(badges[idx])
                box_pts = (
                    box_pts[0] + step.target.offset_x,
                    box_pts[1] + step.target.offset_y,
                    box_pts[2],
                    box_pts[3],
                )
                center = (box_pts[0] + box_pts[2] / 2, box_pts[1] + box_pts[3] / 2)
                self._log("info", f"发现 {len(badges)} 个未读红点，点击第 {idx + 1} 个")
                return (center, box_pts)
            if time.time() >= deadline:
                return None
            self._sleep(self._detect_interval(settings))

    def _execute_web(self, profile: Profile, step: Step, settings: AutomationSettings) -> str:
        from .webdriver import CDPError, ChromeCDP

        cdp = ChromeCDP()
        selector = step.value.strip()
        timeout = step.timeout if step.timeout is not None else settings.default_timeout

        # web_click 录制时同时存了视觉锚点：选择器走不通就回退到图像/文字点击。
        def _vision_fallback(reason: str) -> str:
            if step.action == "web_click" and self._has_vision_target(step):
                self._log("info", f"网页选择器{reason}，回退到视觉点击")
                return self._click_via_vision(profile, step, settings)
            return "not_found"

        try:
            if step.action == "web_goto":
                if not selector:
                    return "error"
                cdp.goto(selector)
                self._log("info", f"网页跳转: {selector}")
                self._settle(settings)
                return self._verify(step, settings)

            if not selector:
                if step.action == "web_click" and self._has_vision_target(step):
                    return self._click_via_vision(profile, step, settings)
                self._log("error", "网页步骤需要 CSS 选择器或 XPath（填在参数里）")
                return "error"

            if step.action == "web_wait":
                ok = cdp.wait(selector, timeout, sleep=self._sleep)
                return "success" if ok else "timeout"

            # click / input: wait for the element first, like a person would.
            if not cdp.wait(selector, timeout, sleep=self._sleep):
                return _vision_fallback("未命中元素")
            if settings.humanize:
                self._sleep(rand_lognorm(0.4, 0.4, 0.15, 1.5))

            if step.action == "web_click":
                ok = cdp.click(selector)
            else:  # web_input
                ok = cdp.input(selector, step.extra)
            if not ok:
                return _vision_fallback("点击失败")
            self._settle(settings)
            return self._verify(step, settings)
        except CDPError as exc:
            # Chrome 没开调试端口等 → web_click 仍可走视觉兜底
            if step.action == "web_click" and self._has_vision_target(step):
                self._log("info", f"CDP 不可用（{exc}），回退到视觉点击")
                return self._click_via_vision(profile, step, settings)
            self._log("error", f"网页步骤失败: {exc}")
            return "error"

    @staticmethod
    def _has_vision_target(step: Step) -> bool:
        t = step.target
        if t is None:
            return False
        if t.mode in ("text", "image"):
            return bool(t.text or t.template_id)
        if t.mode == "coordinate":
            return t.x is not None and t.y is not None
        return False

    def _click_via_vision(self, profile: Profile, step: Step, settings: AutomationSettings) -> str:
        """用录制时存的视觉锚点（图像/文字/坐标）拟人点击——web_click 的兜底。"""
        found = self._resolve_target(profile, step)
        if found is None:
            return "not_found"
        point_pts, box_pts = found
        if box_pts is not None and settings.humanize:
            point_pts = click_point_in_box(box_pts)
        self._human(settings).click(point_pts, target_w=box_pts[2] if box_pts else 24.0)
        self._settle(settings)
        return self._verify(step, settings)

    # ------------------------------------------------------------------
    # target resolution
    # ------------------------------------------------------------------
    def _resolve_target(
        self, profile: Profile, step: Step
    ) -> tuple[tuple[float, float], tuple[float, float, float, float] | None] | None:
        """Returns (point_pts, box_pts|None) or None if not found."""
        target = step.target
        settings = profile.settings

        if target.mode == "coordinate":
            if target.x is None or target.y is None:
                return None
            calibration = get_screen_calibration()
            point = calibration.normalize_target_point(
                target.x + target.offset_x,
                target.y + target.offset_y,
                target.coordinate_space,
            )
            return ((float(point[0]), float(point[1])), None)

        if target.mode not in {"text", "image"}:
            return None
        if target.mode == "text" and not (target.text or "").strip():
            return None
        if target.mode == "image" and not target.template_id:
            return None

        timeout = settings.default_timeout if step.timeout is None else step.timeout
        wait_forever = step.retry == -1 and timeout == 0
        deadline = None if wait_forever else time.time() + max(timeout or 0, 0.01)

        template_gray = self._load_template_gray(target)

        while True:
            if self._stop.is_set():
                return None

            shot = capture_screen()
            found = self._match_once(target, shot, template_gray)
            if found is not None:
                box_px, how = found
                box_pts = shot.px_box_to_pts(box_px)
                box_pts = (
                    box_pts[0] + target.offset_x,
                    box_pts[1] + target.offset_y,
                    box_pts[2],
                    box_pts[3],
                )
                center = (box_pts[0] + box_pts[2] / 2, box_pts[1] + box_pts[3] / 2)
                self._log("info", f"已定位目标（{how}）")
                return (center, box_pts)

            if deadline and time.time() >= deadline:
                fallback = self._position_fallback(target, shot)
                if fallback is not None:
                    return fallback
                raise TimeoutError("target wait timed out")
            self._sleep(self._detect_interval(settings))

    def _position_fallback(self, target: Target, shot):
        """Last resort: click where the element was at record time.

        Only used when explicitly allowed and a recorded position exists.
        Positions are stored normalized, so they survive resolution and
        scaling changes (window MOVES will miss — that's why this is the
        third tier, after text and image)."""
        if not target.position_fallback or not target.recorded_center_norm:
            return None
        cx = target.recorded_center_norm[0] * shot.width_pts
        cy = target.recorded_center_norm[1] * shot.height_pts
        box_pts = None
        if target.recorded_box_norm and len(target.recorded_box_norm) == 4:
            bx, by, bw, bh = target.recorded_box_norm
            box_pts = (
                bx * shot.width_pts + target.offset_x,
                by * shot.height_pts + target.offset_y,
                bw * shot.width_pts,
                bh * shot.height_pts,
            )
        self._log("warn", "文字和图像都没匹配到，回退为点击录制时的位置（可在步骤里关闭）")
        return ((cx + target.offset_x, cy + target.offset_y), box_pts)

    def _match_once(self, target: Target, shot, template_gray):
        """One locate attempt on one screenshot. Returns (box_px, how)|None."""
        # 1) text first
        if target.mode == "text":
            lines = recognize(shot)
            prefer = None
            if target.recorded_center_norm and len(target.recorded_center_norm) == 2:
                prefer = (target.recorded_center_norm[0], target.recorded_center_norm[1])
            hit = find_text(
                target.text or "",
                lines,
                shot,
                prefer_center_norm=prefer,
                index=max(target.match_index, 0),
            )
            if hit is not None:
                return (hit.box_px, f"文字 OCR，相似度 {hit.score:.2f}")

        # 2) image fallback (or image-only target). Search near the recorded
        #    position first — faster and immune to lookalikes elsewhere.
        if template_gray is not None:
            expected_ratio = 1.0
            if target.recorded_scale:
                expected_ratio = shot.scale / target.recorded_scale
            if target.recorded_center_norm and len(target.recorded_center_norm) == 2:
                t_hit = match_template_near(
                    shot.gray(), template_gray,
                    (target.recorded_center_norm[0], target.recorded_center_norm[1]),
                    expected_ratio,
                )
            else:
                t_hit = match_template(shot.gray(), template_gray, expected_ratio)
            if t_hit is not None:
                how = "图像匹配" if t_hit.channel == "gray" else "图像匹配·梯度通道"
                return (t_hit.box_px, f"{how}，分数 {t_hit.score:.2f}")
        return None

    def _load_template_gray(self, target: Target):
        if not target.template_id:
            return None
        asset = get_template(target.template_id)
        if not asset:
            return None
        path = template_path(asset)
        if not path.exists():
            return None
        import cv2
        import numpy as np
        from PIL import Image

        img = np.asarray(Image.open(path).convert("RGB"))
        return cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)

    # ------------------------------------------------------------------
    # verification
    # ------------------------------------------------------------------
    def _verify(self, step: Step, settings: AutomationSettings) -> str:
        text = (step.verify_text or "").strip()
        if not text:
            return "success"
        timeout = step.timeout if step.timeout is not None else 10.0
        if self._wait_for_text(text, timeout, settings):
            self._log("info", f"验证通过：屏幕上出现「{text}」")
            return "success"
        return "verify_failed"

    def _wait_for_text(self, text: str, timeout: float, settings: AutomationSettings) -> bool:
        deadline = time.time() + max(timeout, 0.5)
        while time.time() < deadline:
            if self._stop.is_set():
                return False
            shot = capture_screen()
            if find_text(text, recognize(shot), shot) is not None:
                return True
            self._sleep(self._detect_interval(settings))
        return False

    def _save_failure_shot(self, step: Step) -> None:
        try:
            shot = capture_screen()
            name = f"fail_{step.id}_{time.strftime('%Y%m%d_%H%M%S')}.png"
            path = config.RUNS_DIR / name
            shot.save_png(path)
            self._log("info", f"已保存失败现场截图: {path}")
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    # misc
    # ------------------------------------------------------------------
    def _sleep(self, seconds: float) -> None:
        end = time.time() + max(seconds, 0)
        while time.time() < end:
            if self._stop.is_set():
                return
            time.sleep(min(0.05, max(end - time.time(), 0)))

    def _parse_hotkey(self, value: str) -> list[str]:
        aliases = {"command": "cmd", "meta": "cmd", "return": "enter",
                   "escape": "esc", "option": "alt", "control": "ctrl"}
        keys = [part.strip().lower() for part in value.replace(",", "+").split("+") if part.strip()]
        return [aliases.get(key, key) for key in keys]

    def _parse_drag(self, value: str) -> tuple[tuple[int, int], tuple[int, int]]:
        if "->" not in value:
            raise ValueError("drag value must be formatted as 'x1,y1 -> x2,y2'")
        left, right = value.split("->", 1)
        return self._parse_point(left), self._parse_point(right)

    def _parse_point(self, raw: str) -> tuple[int, int]:
        x_str, y_str = raw.strip().split(",", 1)
        return int(x_str.strip()), int(y_str.strip())

    def _notify(self, message: str) -> None:
        if platform.system() == "Darwin":
            escaped = message.replace('"', '\\"')
            subprocess.run(
                ["osascript", "-e", f'display notification "{escaped}" with title "Maestro"'],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        self._log("info", f"提醒: {message}")

    def _start_keyboard_listener(self, settings: AutomationSettings) -> None:
        if not settings.esc_failsafe:
            return
        try:
            from pynput import keyboard

            def on_press(key: object) -> None:
                if key == keyboard.Key.esc:
                    self._log("warn", "ESC 急停触发")
                    self.stop()

            self._keyboard_listener = keyboard.Listener(on_press=on_press)
            self._keyboard_listener.daemon = True
            self._keyboard_listener.start()
        except Exception as exc:  # noqa: BLE001
            self._log("warn", f"ESC 急停监听不可用: {exc}")

    def _stop_keyboard_listener(self) -> None:
        if self._keyboard_listener:
            try:
                self._keyboard_listener.stop()
            except Exception:
                pass
            self._keyboard_listener = None
