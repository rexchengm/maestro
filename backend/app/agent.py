"""AI 自主执行：技能调度优先，ReAct 兜底。

两条路（mode 控制，默认 auto）：

1. **技能调度（快）**：把已录流程当技能库，整个任务只问一次大模型——
   "用哪条流程/哪几段步骤、变量填什么"，然后交给引擎全速重放
   （OCR 定位 + 图像兜底 + 拟人化，全程不再调大模型）。
   AI 还能把几条流程的片段组合成新计划，并按需保存为新流程，越用越快。

2. **ReAct 循环（慢，兜底）**：技能库覆盖不了时，退回逐步探索——
   截图 → 问千问下一步 → 执行 → 再截图，直到 done 或步数上限。

两条路都复用 AutomationRunner：拟人化点击、文字 OCR 定位、输入全都和
手工流程一致，所以同样稳、同样可被 ESC / 右上角急停。
"""
from __future__ import annotations

import threading
import time

from . import ai
from .models import AutomationSettings, Profile, Step, Target, new_id


class AiAgent:
    def __init__(self, runner) -> None:
        self.runner = runner
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self) -> None:
        self._stop.set()
        self.runner._stop.set()  # 中断正在执行的某一步

    def start(
        self,
        goal: str,
        settings: AutomationSettings,
        max_steps: int = 25,
        mode: str = "auto",
    ) -> None:
        if self.is_running():
            raise RuntimeError("AI 正在执行，请先停止")
        if not ai.available():
            raise RuntimeError("没有配置通义千问 API Key")
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, args=(goal, settings, max_steps, mode), daemon=True
        )
        self._thread.start()

    # ------------------------------------------------------------------
    def _run(self, goal: str, settings: AutomationSettings, max_steps: int, mode: str) -> None:
        log = self.runner._log
        memo = self._conversation_memo(goal)
        if memo:
            log("info", "🧠 找到相关对话记忆，已注入上下文")
        if mode in ("auto", "skills"):
            if self._try_skills(goal, settings, memo):
                return
            if mode == "skills":
                log("warn", "技能库没有匹配的流程，已停止（纯技能模式不做逐步探索）")
                return
            log("info", "↩️ 技能库覆盖不了，转入逐步探索模式（截图 → AI 决策 → 执行）…")
        self._loop(goal, settings, max_steps, memo)

    @staticmethod
    def _conversation_memo(goal: str) -> str:
        """goal 里提到聊过天的联系人 → 取其近期对话作为记忆上下文（没有则空串）。"""
        try:
            from . import conversations

            for name in conversations.contact_names():
                if name and name in goal:
                    text = conversations.brief(name)
                    if text:
                        return f"与「{name}」的近期聊天记录（本机对话记忆库，可据此个性化措辞）：\n{text}"
        except Exception:  # noqa: BLE001
            pass
        return ""

    # ------------------------------------------------------------------
    # 技能调度：一次大模型调用 → 引擎全速重放（不再逐步问模型）
    # ------------------------------------------------------------------
    def _try_skills(self, goal: str, settings: AutomationSettings, memo: str = "") -> bool:
        log = self.runner._log
        try:
            skills = ai.skill_library()
        except Exception as exc:  # noqa: BLE001
            log("warn", f"读取技能库失败：{exc}")
            return False
        if not skills:
            log("info", "技能库为空——先用「示教录制」录一条流程，AI 就能直接调用它")
            return False

        log("info", f"🧠 正在匹配技能库（{len(skills)} 条已录流程，单次调用）…")
        front_app = None
        try:
            from .apps import frontmost_app_name

            front_app = frontmost_app_name()
        except Exception:  # noqa: BLE001
            pass
        try:
            decision = ai.dispatch_skills(goal, skills, front_app, memo=memo)
        except ai.AiError as exc:
            log("warn", f"技能调度失败：{exc}")
            return False
        except Exception as exc:  # noqa: BLE001
            log("warn", f"技能调度异常：{exc}")
            return False

        thought = str(decision.get("thought", "")).strip()
        if thought:
            log("info", f"💭 {thought}")
        plan = decision.get("plan") or []
        if not isinstance(plan, list) or not plan:
            return False

        steps, variables, summary = self._resolve_plan(plan)
        if not steps:
            log("warn", "AI 给出的计划无法解析为可执行步骤")
            return False
        for line in summary:
            log("info", f"🎯 {line}")

        # 组合出的新计划按 AI 建议存成流程（保留 {{变量}}，下次直达）
        save_as = str(decision.get("save_as", "") or "").strip()
        if save_as:
            try:
                from .storage import upsert_profile

                saved = [s.model_copy(deep=True) for s in steps]
                for s in saved:
                    s.id = new_id()
                upsert_profile(Profile(
                    name=save_as,
                    notes=f"AI 组合自命令：{goal}",
                    settings=settings,
                    steps=saved,
                ))
                log("success", f"💾 已把组合计划存为新流程「{save_as}」，下次同类任务直接复用")
            except Exception as exc:  # noqa: BLE001
                log("warn", f"保存组合流程失败：{exc}")

        # 交给引擎全速重放（倒计时 / ESC / 角落急停 / 循环块都由引擎处理）
        profile = Profile(name=f"AI·{goal[:24]}", settings=settings, steps=steps)
        try:
            self.runner.start(profile, variables=variables)
        except RuntimeError as exc:
            log("error", f"无法启动执行：{exc}")
            return True
        time.sleep(0.5)
        while self.runner.status().running:
            if self._stop.is_set():
                self.runner.stop()
            time.sleep(0.3)
        final = self.runner.status().message or ""
        log("info", f"🤖 技能执行结束：{final}")

        # 发出去的消息记入对话库（带 联系人/内容 变量且执行成功才记）
        contact = (variables.get("联系人") or "").strip()
        content = (variables.get("内容") or "").strip()
        if contact and content and "completed" in final.lower():
            try:
                from . import conversations

                conversations.add_message(contact, "me", content, source="sent")
                log("info", f"💾 已记入与「{contact}」的对话记忆")
            except Exception:  # noqa: BLE001
                pass
        return True

    def _resolve_plan(self, plan: list) -> tuple[list[Step], dict[str, str], list[str]]:
        """plan → (步骤, 变量, 日志摘要)。步骤里的 {{占位符}} 保持原样，
        变量交给引擎运行时替换（与循环 {{item}}/{{index}} 同一套机制）。"""
        from .storage import get_profile

        steps: list[Step] = []
        variables: dict[str, str] = {}
        summary: list[str] = []

        for item in plan:
            if not isinstance(item, dict):
                continue
            use = str(item.get("use", "")).strip()
            item_vars = item.get("vars") or {}
            if isinstance(item_vars, dict):
                variables.update({str(k): str(v) for k, v in item_vars.items()})

            if use in ("flow", "steps"):
                profile = get_profile(str(item.get("flow_id", "")))
                if profile is None:
                    continue
                chosen = [s for s in profile.steps if s.enabled]
                if use == "steps":
                    try:
                        lo = max(int(item.get("from", 1)), 1)
                        hi = min(int(item.get("to", len(chosen))), len(chosen))
                    except (TypeError, ValueError):
                        continue
                    chosen = chosen[lo - 1:hi]
                copies = [s.model_copy(deep=True) for s in chosen]
                for s in copies:
                    s.id = new_id()
                steps.extend(copies)
                pretty = "，".join(f"{k}={v}" for k, v in item_vars.items()) if isinstance(item_vars, dict) else ""
                span = "" if use == "flow" else f" 第{item.get('from')}-{item.get('to')}步"
                summary.append(
                    f"调用流程「{profile.name}」{span}（{len(copies)} 步）"
                    + (f"，变量：{pretty}" if pretty else "")
                )
            elif use == "action":
                step = self._to_step(item, None)
                if step is not None:
                    steps.append(step)
                    summary.append(f"补充动作：{self._describe(step)}")
        return steps, variables, summary

    # ------------------------------------------------------------------
    def _loop(self, goal: str, settings: AutomationSettings, max_steps: int, memo: str = "") -> None:
        log = self.runner._log
        log("info", f"🤖 AI 开始执行目标：{goal}")
        # 倒计时，给用户时间切到目标窗口
        delay = max(settings.start_delay, 0.0)
        if delay:
            log("info", f"{delay:.0f} 秒后开始……")
            end = time.time() + delay
            while time.time() < end:
                if self._stop.is_set():
                    log("warn", "AI 已停止")
                    return
                time.sleep(0.1)

        history: list[str] = []
        last_key: tuple | None = None
        repeats = 0
        for turn in range(1, max_steps + 1):
            if self._stop.is_set():
                log("warn", "AI 已停止")
                return
            try:
                ctx = ai.build_context()
                log("info", f"🤔 正在请求 AI 决策（第 {turn} 步，看 {len(ctx.elements)} 个元素）…")
                decision = ai.decide_next(goal, ctx, history, memo=memo)
            except ai.AiError as exc:
                log("error", f"AI 调用失败：{exc}")
                return
            except Exception as exc:  # noqa: BLE001
                log("error", f"AI 决策异常：{exc}")
                return

            thought = str(decision.get("thought", "")).strip()
            action = str(decision.get("action", "")).strip()
            if thought:
                log("info", f"💭 {thought}")

            if action in {"done", "stop", ""}:
                log("success", "🤖 AI 判断任务完成")
                return

            step = self._to_step(decision, ctx)
            if step is None:
                log("warn", f"AI 给了无法执行的动作：{decision}")
                history.append(f"无效动作 {action}")
                continue

            # 复用引擎执行单步（拟人化 + 文字定位 + 急停）
            self.runner._stop.clear()
            try:
                status = self.runner._execute_step_public(step, settings)
            except Exception as exc:  # noqa: BLE001
                log("error", f"执行 {action} 出错：{exc}")
                status = "error"

            desc = self._describe(step)
            history.append(f"{desc} → {status}")
            log("success" if status == "success" else "warn", f"第 {turn} 步：{desc} → {status}")

            # 原地踏步检测：同一动作反复执行说明它没有改变画面（如前台切不过去、
            # 弹窗挡住焦点）。先提醒模型换思路，仍无效就停下来，不空烧大模型调用。
            key = (action, str(decision.get("mark", "")), str(decision.get("value", "")))
            if key == last_key:
                repeats += 1
            else:
                last_key, repeats = key, 1
            if repeats == 3:
                history.append(
                    "⚠️ 上面这个动作已连续做了 3 次都没让画面前进，换一种做法"
                    "（点别的元素 / 滚动 / 直接 done 并说明原因），不要再重复它"
                )
            elif repeats >= 5:
                log("error",
                    f"同一动作「{desc}」连续重复 {repeats} 次仍无进展，已停止执行。"
                    "常见原因：目标应用切不到前台（有人正在用电脑/弹窗抢焦点），"
                    "请清空屏幕后重试")
                return
            time.sleep(0.4)

        log("warn", f"达到最大步数 {max_steps}，AI 停止")

    # ------------------------------------------------------------------
    def _to_step(self, decision: dict, ctx) -> Step | None:
        action = str(decision.get("action", "")).strip()
        if action not in ai.ALLOWED_ACTIONS:
            return None
        step = Step(action=action, name=action)  # type: ignore[arg-type]
        target_text = decision.get("target_text")
        mark = decision.get("mark")
        value = decision.get("value")
        if action in {"click", "double_click", "right_click"}:
            # 优先用编号（Set-of-Mark）→ 解析成坐标点击，能点无字输入框
            el = None
            if mark is not None and ctx is not None:
                try:
                    el = ctx.element_by_mark(int(mark))
                except (TypeError, ValueError):
                    el = None
            if el is not None:
                cx, cy = el.center_pts
                step.target = Target(mode="coordinate", x=int(cx), y=int(cy), coordinate_space="pointer")
                step.name = f"点击#{el.mark}" + (f"「{el.text}」" if el.text else "（输入框/图标）")
            elif target_text:
                step.target = Target(mode="text", text=str(target_text))
                step.retry = 1
                step.timeout = 6.0
                step.name = f"点击「{target_text}」"
            else:
                return None
        elif action == "click_unread":
            step.target = Target(mode="none")
        if value is not None:
            step.value = str(value)
        return step

    @staticmethod
    def _describe(step: Step) -> str:
        if step.action in {"click", "double_click", "right_click"}:
            return step.name
        if step.action == "app":
            return f"切换到「{step.value}」"
        if step.action == "input":
            return f"输入「{step.value}」"
        if step.action == "hotkey":
            return f"快捷键 {step.value}"
        if step.action == "scroll":
            return f"滚动 {step.value}"
        return f"{step.action} {step.value}"
