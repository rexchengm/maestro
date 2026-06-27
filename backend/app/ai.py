"""通义千问（DashScope）接入：让流程"长出大脑"。

两种能力：
1. plan_flow —— 自然语言任务 + 当前屏幕（截图 + OCR 文字坐标）→ 一串步骤，
   直接拼进现有流程（用户可审查后运行）。
2. decide_next —— 自主执行（ReAct）的单步决策：看当前屏幕决定下一个动作，
   目标不在可见区域时自己输出"滚动"再观察。

走 DashScope 的 OpenAI 兼容接口，只用 httpx，不引入额外 SDK。
默认用视觉模型 qwen-vl-max-latest（能看到 OCR 漏掉的图标），同时把
OCR 文字+坐标作为文本一起喂进去，既准又稳。

密钥存在 backend/data/ai.json（已 gitignore），也可用环境变量
DASHSCOPE_API_KEY 覆盖。
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from . import config

AI_CONFIG = config.DATA_DIR / "ai.json"
BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
DEFAULT_MODEL = "qwen-vl-max-latest"

# 允许 AI 生成/选择的动作（受控子集，避免它编出引擎不认识的动作）
ALLOWED_ACTIONS = [
    "app", "click", "double_click", "right_click", "input", "hotkey",
    "scroll", "wait", "wait_text", "click_unread", "stop",
    "triage_unread", "read_chat", "ai_reply", "focus_input", "log_chat",
]


# ---------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------
def load_config() -> dict:
    data: dict = {"api_key": "", "model": DEFAULT_MODEL}
    if AI_CONFIG.exists():
        try:
            data.update(json.loads(AI_CONFIG.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001
            pass
    env = os.environ.get("DASHSCOPE_API_KEY", "").strip()
    if env:
        data["api_key"] = env
    return data


def save_config(
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    vision: Optional[bool] = None,
) -> dict:
    data = load_config()
    if api_key is not None:
        data["api_key"] = api_key.strip()
    if model:
        data["model"] = model.strip()
    if vision is not None:
        data["vision"] = bool(vision)
    AI_CONFIG.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def available() -> bool:
    return bool(load_config().get("api_key"))


# ---------------------------------------------------------------------
# 屏幕上下文
# ---------------------------------------------------------------------
@dataclass
class ScreenContext:
    image_rgb: Any            # numpy RGB
    width_px: int
    height_px: int
    width_pts: float
    height_pts: float
    scale: float
    front_app: Optional[str]
    texts: list[dict]         # [{text, cx, cy}] —— 中心点，逻辑坐标(点)
    elements: list = field(default_factory=list)   # list[Element]（带编号）

    def texts_brief(self, limit: int = 80) -> str:
        rows = []
        for t in self.texts[:limit]:
            rows.append(f'- "{t["text"]}" @({t["cx"]:.0f},{t["cy"]:.0f})')
        more = "" if len(self.texts) <= limit else f"\n…还有 {len(self.texts) - limit} 个"
        return "\n".join(rows) + more

    def elements_brief(self) -> str:
        return "\n".join(el.brief() for el in self.elements) or "（无）"

    def element_by_mark(self, mark: int):
        for el in self.elements:
            if el.mark == mark:
                return el
        return None

    def image_data_url(self, max_side: int = 1100, marked: bool = False, quality: int = 72) -> str:
        from PIL import Image

        if marked and self.elements:
            from .elements import render_marked

            img = render_marked(self.image_rgb, self.elements)
        else:
            img = Image.fromarray(self.image_rgb)
        # 压一下：Retina 整屏图很大，base64 上传 + 视觉模型生成都慢。
        # 缩到 ~1100 边长、JPEG 质量 72，体积小很多、决策更快。
        w, h = img.size
        ratio = min(1.0, max_side / max(w, h))
        if ratio < 1.0:
            img = img.resize((int(w * ratio), int(h * ratio)), Image.LANCZOS)
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=quality)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}"


def is_vision_model() -> bool:
    """是否给模型发图。

    优先看配置里的显式开关 `vision`（true/false）；没设时按模型名猜，
    但默认偏向"发图"——因为千问主力模型（含 qwen3.x-plus）多数都支持视觉，
    猜错导致不发图比发图更糟（输入框就点不到了）。
    """
    cfg = load_config()
    if "vision" in cfg:
        return bool(cfg["vision"])
    name = str(cfg.get("model", DEFAULT_MODEL)).lower()
    # 明确的纯文本模型才关掉图像
    text_only = ("qwen-turbo", "qwen-long", "text-embedding")
    if any(t in name for t in text_only):
        return False
    return True


def build_context(crop_to_window: bool = True) -> ScreenContext:
    """截当前屏 → 裁到前台窗口 → OCR + 元素切分，整理成给 AI 的上下文。

    只发"当前 app 的窗口"那一块给 AI：图更小、更聚焦、模型更快更准，
    也不会被别的窗口干扰。所有元素坐标仍换算回整屏逻辑点，点击照样准。
    """
    from .capture import Screenshot, capture_screen
    from .elements import build_elements
    from .ocr import recognize

    shot = capture_screen()
    front = None
    try:
        from .apps import frontmost_app_name

        front = frontmost_app_name()
    except Exception:  # noqa: BLE001
        pass

    region = shot.image
    origin_px = (0.0, 0.0)
    cropped = False
    if crop_to_window:
        try:
            from .windows import frontmost_window_bounds

            bounds = frontmost_window_bounds(front)
            if bounds:
                bx, by, bw, bh = bounds       # 点
                s = shot.scale
                pad = 2
                x0 = max(0, int((bx - pad) * s))
                y0 = max(0, int((by - pad) * s))
                x1 = min(shot.width_px, int((bx + bw + pad) * s))
                y1 = min(shot.height_px, int((by + bh + pad) * s))
                if x1 - x0 > 80 and y1 - y0 > 80:
                    region = shot.image[y0:y1, x0:x1]
                    origin_px = (float(x0), float(y0))
                    cropped = True
        except Exception:  # noqa: BLE001
            pass

    # 在（裁剪后的）图上做 OCR
    crop_shot = Screenshot(
        image=region,
        width_px=region.shape[1],
        height_px=region.shape[0],
        width_pts=region.shape[1] / shot.scale,
        height_pts=region.shape[0] / shot.scale,
        scale=shot.scale,
        cg_image=None,
    )
    lines = recognize(crop_shot)

    ox, oy = origin_px
    texts = []
    for line in lines:
        x, y, w, h = line.box_px
        texts.append({
            "text": line.text,
            "cx": (ox + x + w / 2) / shot.scale,
            "cy": (oy + y + h / 2) / shot.scale,
        })
    try:
        elements = build_elements(region, shot.scale, lines, max_elements=45)
        for el in elements:
            el.origin_px = origin_px         # 让 center_pts 换算回整屏坐标
    except Exception:  # noqa: BLE001
        elements = []

    return ScreenContext(
        image_rgb=region,                    # 发给 AI 看的是裁剪图
        width_px=region.shape[1],
        height_px=region.shape[0],
        width_pts=region.shape[1] / shot.scale,
        height_pts=region.shape[0] / shot.scale,
        scale=shot.scale,
        front_app=(f"{front}（已聚焦窗口）" if cropped else front),
        texts=texts,
        elements=elements,
    )


# ---------------------------------------------------------------------
# 千问调用
# ---------------------------------------------------------------------
class AiError(RuntimeError):
    pass


def _chat(messages: list[dict], temperature: float = 0.2, retries: int = 1) -> str:
    """调千问。视觉模型 + 大图生成慢，所以读超时给足，并对网络抖动重试。"""
    import httpx

    cfg = load_config()
    key = cfg.get("api_key")
    if not key:
        raise AiError("没有配置通义千问 API Key（在设置里填，或设置环境变量 DASHSCOPE_API_KEY）")
    payload = {
        "model": cfg.get("model", DEFAULT_MODEL),
        "messages": messages,
        "temperature": temperature,
    }
    # 连接快、读慢：建连 15s，等模型生成最多 150s
    timeout = httpx.Timeout(connect=15.0, read=150.0, write=60.0, pool=15.0)
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = httpx.post(
                BASE_URL,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=payload,
                timeout=timeout,
            )
        except Exception as exc:  # noqa: BLE001  网络/超时 → 重试
            last_exc = exc
            continue
        if resp.status_code != 200:
            raise AiError(f"千问返回 {resp.status_code}: {resp.text[:300]}")
        try:
            return resp.json()["choices"][0]["message"]["content"]
        except Exception as exc:  # noqa: BLE001
            raise AiError(f"无法解析千问响应: {exc}") from exc
    raise AiError(f"连接通义千问失败（已重试）: {last_exc}")


def _extract_json(text: str) -> Any:
    """从模型输出里抠出 JSON（容忍 ```json 包裹或前后多余文字）。"""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    # 找第一个 { 或 [ 到对应的最后一个 } 或 ]
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    if start < 0:
        raise AiError(f"模型没有返回 JSON：{text[:200]}")
    end = max(text.rfind("}"), text.rfind("]"))
    snippet = text[start : end + 1]
    try:
        return json.loads(snippet)
    except Exception as exc:  # noqa: BLE001
        raise AiError(f"模型 JSON 解析失败：{snippet[:200]}") from exc


# ---------------------------------------------------------------------
# 能力 1：自然语言 → 步骤
# ---------------------------------------------------------------------
PLAN_SYS = """你是 macOS 屏幕自动化助手。根据用户任务和当前屏幕，输出一串可执行步骤。

只能使用这些动作（action）：
- app: 切换到某应用（value=应用名，如"微信"）
- click / double_click / right_click: 点击。优先用文字定位：target_text 填屏幕上的按钮/会话名字
- input: 输入文本（value=要输入的文字）
- hotkey: 快捷键（value 如 "enter"、"cmd+f"）
- scroll: 滚动（value=行数，正数向上、负数向下）。目标不在当前可见文字里时，先滚动再让运行引擎重新定位
- wait: 等待秒数（value=秒）
- wait_text: 等待某文字出现（value=文字）
- click_unread: 点击未读红点
- stop: 结束

定位优先级：能用文字（target_text）就用文字，运行引擎会用 OCR 自己找到位置并拟人点击，所以你不需要给精确坐标。只有在没有文字可依据时才用 scroll 去翻找。

输出严格的 JSON，格式：
{"steps":[{"action":"app","name":"切换到微信","value":"微信"},
          {"action":"click","name":"打开张三会话","target_text":"张三"},
          {"action":"input","name":"输入消息","value":"你好"},
          {"action":"hotkey","name":"发送","value":"enter"}]}
只输出 JSON，不要解释。"""


def plan_flow(task: str, ctx: ScreenContext) -> list[dict]:
    user_text = (
        f"任务：{task}\n\n"
        f"当前前台应用：{ctx.front_app or '未知'}\n"
        f"屏幕逻辑尺寸：{ctx.width_pts:.0f}x{ctx.height_pts:.0f}\n"
        f"当前屏幕上识别到的文字（含中心坐标）：\n{ctx.texts_brief()}\n\n"
        "请输出步骤 JSON。"
    )
    content: list[dict] = [{"type": "text", "text": user_text}]
    if is_vision_model():
        content.append({"type": "image_url", "image_url": {"url": ctx.image_data_url()}})
    messages = [
        {"role": "system", "content": PLAN_SYS},
        {"role": "user", "content": content},
    ]
    data = _extract_json(_chat(messages))
    steps = data.get("steps", data) if isinstance(data, dict) else data
    return _to_engine_steps(steps)


def _to_engine_steps(raw: list[dict]) -> list[dict]:
    """把 AI 的精简步骤转成引擎完整 Step（交给 pydantic 校验前的 dict）。"""
    from .models import Step, Target

    out: list[dict] = []
    for item in raw or []:
        action = str(item.get("action", "")).strip()
        if action not in ALLOWED_ACTIONS:
            continue
        step = Step(action=action, name=item.get("name") or "")  # type: ignore[arg-type]
        if not step.name:
            step.name = action
        target_text = item.get("target_text")
        if action in {"click", "double_click", "right_click"} and target_text:
            step.target = Target(mode="text", text=str(target_text))
        if action == "click_unread":
            step.target = Target(mode="none")
        value = item.get("value")
        if value is not None:
            step.value = str(value)
        if action in {"click", "double_click", "right_click"}:
            step.retry = -1
        out.append(step.model_dump())
    return out


# ---------------------------------------------------------------------
# 能力 2：自主执行的单步决策
# ---------------------------------------------------------------------
ACT_SYS = """你是 macOS 屏幕自动化智能体，正在一步步完成一个目标。
每一轮我会给你一张"带编号方框"的屏幕截图，以及编号元素清单。截图里每个可点
的元素（按钮、会话、**输入框**、图标等）都框出来并标了数字。

重要：要点击某个元素时，用它的编号 mark（数字），不要编坐标。
**输入框通常没有文字**，但它也被框了编号——先点输入框的编号，再 input 文本。

可用动作 JSON（每次只输出一个）：
{"thought":"点开张三会话","action":"click","mark":12}
{"thought":"目标不在可见区域，向下滚动查找","action":"scroll","value":-5}
{"thought":"先点底部输入框","action":"click","mark":34}
{"thought":"输入消息","action":"input","value":"你好"}
{"thought":"发送","action":"hotkey","value":"enter"}
{"thought":"切换应用","action":"app","value":"微信"}
{"thought":"任务已完成","action":"done"}

规则：
- 点击必须给 mark（编号）；找不到合适元素再用 scroll（value 负数=向下）翻找；
- 完成目标后必须输出 action="done"；
- 只输出一个 JSON，不要解释。"""


def decide_next(goal: str, ctx: ScreenContext, history: list[str], memo: str = "") -> dict:
    hist = "\n".join(f"- {h}" for h in history[-8:]) or "（还没有动作）"
    memo_block = f"{memo}\n\n" if memo else ""
    user_text = (
        f"目标：{goal}\n\n"
        f"{memo_block}"
        f"已执行的动作：\n{hist}\n\n"
        f"当前前台应用：{ctx.front_app or '未知'}\n"
        f"带编号的元素清单：\n{ctx.elements_brief()}\n\n"
        "看带编号方框的截图，输出下一个动作 JSON（点击给 mark 编号）。"
    )
    content: list[dict] = [{"type": "text", "text": user_text}]
    if is_vision_model():
        content.append({"type": "image_url", "image_url": {"url": ctx.image_data_url(marked=True)}})
    messages = [
        {"role": "system", "content": ACT_SYS},
        {"role": "user", "content": content},
    ]
    data = _extract_json(_chat(messages))
    if isinstance(data, list):
        data = data[0] if data else {}
    return data


# ---------------------------------------------------------------------
# 能力 2.5：替用户起草微信回复（自动回复巡逻器用，纯文本一次调用）
# ---------------------------------------------------------------------
REPLY_SYS = """你在替你的主人回复微信私聊消息。根据对话记录给出下一条要发的回复。

规则：
- 用主人的口吻第一人称说话，简短口语化（一般不超过 30 字），符合给定的关系/语气设定；
- 自然接住对方最新说的话，必要时往前推进（确认时间/地点/给出答复）；
- 对方只是表情、嗯哦之类寒暄收尾、或当前没有需要回的内容时 → skip=true；
- 对方重复发了相同/相近的问题 → 就当他没收到，把那个问题**直接再回答一遍**，
  不要质问"刚不是说了嘛"；
- 回复必须针对对方**最新的那条**消息，不要答成更早的问题；
- 涉及钱、转账、重要承诺、敏感内容时 → skip=true，并在 reason 里写明原因；
- 绝不暴露你是 AI 或自动回复，绝不署名。
只输出 JSON：{"reply":"要发送的内容","skip":false,"reason":"可选说明"}"""


def compose_reply(contact: str, persona: str, history_brief: str) -> dict:
    """对话记忆 + 人设 → 下一条回复。返回 {"reply","skip","reason"}。"""
    user_text = (
        f"对方：{contact}（关系/语气设定：{persona or '普通朋友，自然随和'}）\n\n"
        f"最近对话（旧→新）：\n{history_brief or '（还没有记录）'}\n\n"
        "请给出下一条回复 JSON。"
    )
    messages = [
        {"role": "system", "content": REPLY_SYS},
        {"role": "user", "content": [{"type": "text", "text": user_text}]},
    ]
    data = _extract_json(_chat(messages, temperature=0.5))
    if not isinstance(data, dict):
        return {"reply": "", "skip": True, "reason": "模型输出格式异常"}
    return {
        "reply": str(data.get("reply", "")).strip(),
        "skip": bool(data.get("skip", False)),
        "reason": str(data.get("reason", "")).strip(),
    }


# ---------------------------------------------------------------------
# 能力 3：技能调度 —— 把已录流程当"技能"，一次调用直接全速重放
#
# 用户示教录制好的流程是最稳、最快的执行单元（OCR 定位 + 图像兜底 + 拟人化，
# 完全不需要大模型参与）。这里只让 AI 做"理解命令 → 选流程 → 填参数 →
# （必要时）组合补步骤"这一件事——整个任务只调一次大模型，且不传截图，
# 比逐步 ReAct 快一个数量级。
# ---------------------------------------------------------------------
_ACTION_CN = {
    "click": "点击", "double_click": "双击", "right_click": "右键",
    "hover": "悬停", "input": "输入", "hotkey": "快捷键", "scroll": "滚动",
    "wait": "等待", "wait_text": "等待文字", "app": "切换应用",
    "click_unread": "点未读红点", "loop_start": "循环开始", "loop_end": "循环结束",
    "web_goto": "网页跳转", "web_click": "网页点击", "web_input": "网页输入",
    "web_wait": "网页等待",
    "triage_unread": "分诊未读", "read_chat": "读会话入记忆",
    "ai_reply": "AI生成回复", "focus_input": "点聊天输入框", "log_chat": "记入对话库",
}


def _step_brief(idx: int, step) -> str:  # noqa: ANN001
    action_cn = _ACTION_CN.get(step.action, step.action)
    t = step.target
    detail = ""
    if step.action in {"click", "double_click", "right_click", "hover"}:
        if t.mode == "text" and t.text:
            detail = f"「{t.text}」"
        elif t.mode == "image":
            detail = "（图像模板）"
        elif t.mode == "coordinate":
            detail = f"({t.x},{t.y})"
    elif step.value:
        detail = f"「{step.value}」" if step.action in {"app", "input", "wait_text"} else f" {step.value}"
    return f"{idx}.{action_cn}{detail}"


def skill_library() -> list[dict]:
    """把已保存的流程整理成 AI 可调用的技能清单。"""
    from .automation import extract_variables
    from .storage import load_profiles

    skills: list[dict] = []
    for profile in load_profiles():
        steps = [s for s in profile.steps if s.enabled]
        if not steps:
            continue
        skills.append({
            "id": profile.id,
            "name": profile.name,
            "notes": profile.notes,
            "params": extract_variables(steps),
            "steps_brief": [_step_brief(i + 1, s) for i, s in enumerate(steps)],
            "step_count": len(steps),
        })
    return skills


def _skills_brief(skills: list[dict]) -> str:
    blocks = []
    for sk in skills:
        params = "、".join("{{" + p + "}}" for p in sk["params"]) or "（无）"
        lines = "；".join(sk["steps_brief"][:14])
        if sk["step_count"] > 14:
            lines += f"；…共 {sk['step_count']} 步"
        note = f"\n  说明：{sk['notes']}" if sk.get("notes") else ""
        blocks.append(f"- 流程 id={sk['id']}「{sk['name']}」 参数：{params}{note}\n  步骤：{lines}")
    return "\n".join(blocks)


DISPATCH_SYS = """你是 macOS 自动化调度器。用户已经示教录制了一些流程（下面的"技能库"），
每条流程由引擎全速回放（OCR 文字定位 + 拟人化点击），又快又稳。你的工作只有一件事：
把用户的自然语言命令翻译成一个执行计划（plan），尽量复用已录流程。

plan 是一个数组，元素有三种：
1. 整条流程：{"use":"flow","flow_id":"<id>","vars":{"变量名":"值"}}
2. 流程片段（复用其中第 from 到 to 步，1 开始、含两端）：
   {"use":"steps","flow_id":"<id>","from":2,"to":4,"vars":{...}}
3. 补充单步（技能库覆盖不到的一小步）：
   {"use":"action","action":"app|click|double_click|right_click|input|hotkey|scroll|wait|wait_text|click_unread","value":"...","target_text":"..."}
   （click 类用 target_text 指明要点的文字；input 的 value 是要输入的内容；
    hotkey 如 "enter"、"cmd+f"；scroll 的 value 是行数，负数向下）

规则：
- 流程有 {{变量}} 参数时，必须从用户命令里提取实际值填进 vars；命令里没给的值不要编造，
  宁可在 thought 里说明缺什么并返回空 plan；
- 命令和某条流程意图一致 → 直接用整条 flow（首选）；
- 只需要流程的一部分，或要把几条流程接起来 → 用 steps/flow 组合，缺的小步骤用 action 补；
- 组合出了新东西且以后可能复用 → 给 "save_as" 起个名字（普通单流程调用不要 save_as）；
- 技能库完全覆盖不了这个命令 → 返回 {"thought":"原因","plan":[]}；
- 只输出 JSON：{"thought":"...","plan":[...],"save_as":"可选"}，不要解释。"""


def dispatch_skills(goal: str, skills: list[dict], front_app: str | None = None, memo: str = "") -> dict:
    """一次大模型调用：命令 → 执行计划（纯文本，不传截图，快）。

    memo: 对话记忆库里与命令相关联系人的近期聊天记录；填变量（如消息内容）时
    可据此把措辞接上之前的话茬，而不是凭空起头。"""
    memo_block = f"{memo}\n\n" if memo else ""
    user_text = (
        f"用户命令：{goal}\n\n"
        f"{memo_block}"
        f"当前前台应用：{front_app or '未知'}\n\n"
        f"技能库（已录流程）：\n{_skills_brief(skills)}\n\n"
        "输出执行计划 JSON。"
    )
    messages = [
        {"role": "system", "content": DISPATCH_SYS},
        {"role": "user", "content": [{"type": "text", "text": user_text}]},
    ]
    data = _extract_json(_chat(messages))
    if isinstance(data, list):
        data = {"plan": data}
    return data if isinstance(data, dict) else {"plan": []}
