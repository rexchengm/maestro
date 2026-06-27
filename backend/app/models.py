from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field


ActionType = Literal[
    "app",
    "click",
    "double_click",
    "right_click",
    "hover",
    "click_unread",
    "input",
    "wait",
    "wait_text",
    "scroll",
    "hotkey",
    "screenshot",
    "drag",
    "alert",
    "sound",
    "stop",
    "loop_start",
    "loop_end",
    # 逻辑/控制流节点：条件分支 + 跳出循环
    "if_start",    # 条件开始：extra=判断类型(text/not_text/web/var)，value=操作数，timeout=等待秒数
    "if_else",     # 否则分支（可选）
    "if_end",      # 条件结束
    "loop_break",  # 跳出最内层循环
    "web_goto",
    "web_click",
    "web_input",
    "web_wait",
    # 对话自动化节点：把"自动回复"拆成透明的流程积木（各类 IM 通用）
    "triage_unread",   # 分诊未读：白名单红点 → 点开会话，设 {{联系人}}
    "read_chat",       # 读会话入记忆：对方消息入对话库，设 {{对方消息}}
    "ai_reply",        # AI 生成回复：记忆+人设 → 设 {{回复内容}}（含冷却保护）
    "focus_input",     # 点聊天输入框（窗口相对定位）
    "log_chat",        # 把一条消息写入对话记忆库
    # 封装块调用：把一个可复用的块(步骤组/提取规则/python/子流程)当作一个节点跑
    "block",           # value=block_id，params={参数}，out=结果写入的变量名
]

LoopKind = Literal["screen", "list", "count", "while"]

LoopMode = Literal["once", "count", "seconds", "minutes", "hours", "forever", "list"]
TargetMode = Literal["text", "image", "coordinate", "none"]
CoordinateSpace = Literal["auto", "screenshot", "pointer"]


def new_id() -> str:
    return uuid4().hex[:12]


class Region(BaseModel):
    x: int = 0
    y: int = 0
    width: int = Field(default=300, gt=0)
    height: int = Field(default=200, gt=0)


class Point(BaseModel):
    x: int = 0
    y: int = 0


class Target(BaseModel):
    mode: TargetMode = "none"
    # --- text mode (primary): locate a button by its label via OCR -------
    text: str | None = None
    match_index: int = 0                      # 0 = best match, 1 = second, ...
    recorded_center_norm: list[float] | None = None  # [cx, cy] 0..1, for tie-breaking
    recorded_box_norm: list[float] | None = None     # [x, y, w, h] 0..1, recorded element box
    recorded_scale: float | None = None       # screenshot px-per-point at record time
    # When text+image both fail and a recorded position exists, click there
    # as a last resort instead of failing the whole flow.
    position_fallback: bool = True
    # Optional search region [x, y, w, h] normalized 0..1 (click_unread 用：
    # 把红点搜索限定在会话列表区域，排除书签栏图标等干扰).
    region_norm: list[float] | None = None
    # --- image mode (fallback or standalone) ------------------------------
    template_id: str | None = None
    # --- coordinate mode ---------------------------------------------------
    x: int | None = None
    y: int | None = None
    offset_x: int = 0
    offset_y: int = 0
    coordinate_space: CoordinateSpace = "auto"


class VisionOptions(BaseModel):
    confidence: float = Field(default=0.82, ge=0.1, le=1.0)
    grayscale: bool = True
    scale_min: float = Field(default=1.0, gt=0)
    scale_max: float = Field(default=1.0, gt=0)
    scale_step: float = Field(default=0.05, gt=0)
    region: Region | None = None


class AutomationSettings(BaseModel):
    loop_mode: LoopMode = "once"
    loop_value: float = Field(default=1, ge=0)
    playback_speed: float = Field(default=1.0, gt=0)
    default_timeout: float = Field(default=15.0, ge=0)
    # When humanize=True (default), detect_interval / move_duration /
    # click_hold / settle_delay are IGNORED — the engine samples human-like
    # randomized values for every action instead.
    humanize: bool = True
    start_delay: float = Field(default=3.0, ge=0)   # countdown before first action
    # loop_mode="list": iterate these lines; steps may reference {{item}} /
    # {{index}} in target text, value, verify text and web fields.
    loop_list: str = ""
    detect_interval: float = Field(default=0.12, ge=0.01)
    move_duration: float = Field(default=0.08, ge=0)
    click_hold: float = Field(default=0.04, ge=0)
    settle_delay: float = Field(default=0.15, ge=0)
    dodge_enabled: bool = False
    dodge_point_one: Point = Field(default_factory=lambda: Point(x=80, y=80))
    dodge_point_two: Point = Field(default_factory=lambda: Point(x=180, y=80))
    double_dodge: bool = False
    corner_failsafe: bool = True
    esc_failsafe: bool = True
    global_region: Region | None = None
    global_vision: VisionOptions = Field(default_factory=VisionOptions)


class Step(BaseModel):
    id: str = Field(default_factory=new_id)
    name: str = "Untitled step"
    action: ActionType = "click"
    enabled: bool = True
    target: Target = Field(default_factory=Target)
    value: str = ""
    retry: int = 1
    timeout: float | None = None
    fail_skip: int = 0
    vision: VisionOptions | None = None
    # Optional post-action check: wait until this text shows up on screen.
    # Empty string = no verification.
    verify_text: str = ""
    # Secondary parameter: e.g. the text to type for web_input
    # (value holds the selector/xpath), or 排除关键词 for loop_start(screen).
    extra: str = ""
    # loop_start 的循环方式:
    #   screen — 框选区域 OCR 采集为数组（target.region_norm 是区域）
    #   list   — value 按行分割为数组
    #   count  — value 是循环次数
    #   while  — value 是条件文字（屏幕上存在才继续；前缀 "!" 表示不存在才继续）
    # loop_end 的 value = 翻页滚动行数（仅 screen 循环，0 = 不翻页）
    loop_kind: LoopKind = "screen"
    # block 动作专用：调用块时传入的参数（值可含 {{变量}}），与结果写入的变量名。
    # 对其它动作无影响（默认空），故是纯加法、向后兼容旧 profiles。
    params: dict[str, str] = Field(default_factory=dict)
    out: str = ""


class Profile(BaseModel):
    id: str = Field(default_factory=new_id)
    name: str = "Default workflow"
    notes: str = ""
    settings: AutomationSettings = Field(default_factory=AutomationSettings)
    steps: list[Step] = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    updated_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


# ---------------------------------------------------------------------
# 图执行模型（选项 B：真节点图）—— 与线性 Profile/Step 引擎并存，
# 复用同一套动作执行（_execute_step）。见 docs/graph-model.md。
# 纯加法：不改动任何现有模型。
# ---------------------------------------------------------------------
NodeType = Literal["start", "action", "block", "if", "end"]
CondKind = Literal["text", "not_text", "web", "var"]
Branch = Literal["true", "false"]


class GraphPosition(BaseModel):
    x: float = 0
    y: float = 0


class GraphNode(BaseModel):
    id: str = Field(default_factory=new_id)
    type: NodeType = "action"
    position: GraphPosition = Field(default_factory=GraphPosition)  # 画布坐标（前端存）
    label: str = ""
    # type=action：执行一个原子步骤（复用 Step；action 不含控制流标记）
    step: Step | None = None
    # type=block：调用一个封装块（复用 blocks）
    block_id: str | None = None
    params: dict[str, str] = Field(default_factory=dict)
    out: str = ""                                # 结果写入变量
    # type=if：条件分支（复用 if_start 语义）
    cond_kind: CondKind | None = None            # text/not_text/web/var
    cond: str | None = None                      # 操作数


class GraphEdge(BaseModel):
    id: str = Field(default_factory=new_id)
    source: str
    target: str
    branch: Branch | None = None                 # 仅当 source 是 if 节点：走哪个分支
    label: str | None = None


class Graph(BaseModel):
    id: str = Field(default_factory=new_id)
    name: str = "Untitled graph"
    notes: str = ""
    settings: AutomationSettings = Field(default_factory=AutomationSettings)
    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    updated_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class TemplateAsset(BaseModel):
    id: str = Field(default_factory=new_id)
    name: str
    filename: str
    width: int
    height: int
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


class ScreenshotRequest(BaseModel):
    region: Region | None = None
    ocr: bool = False              # also run OCR and return text boxes
    delay: float = Field(default=0.0, ge=0, le=15)  # wait before capturing


class OcrText(BaseModel):
    text: str
    confidence: float
    box: list[float]               # [x, y, w, h] in screenshot PIXELS


class ScreenshotResponse(BaseModel):
    image: str
    width: int
    height: int
    saved_path: str
    scale: float = 1.0             # screenshot pixels per screen point
    texts: list[OcrText] = Field(default_factory=list)
    front_app: str | None = None   # frontmost application at capture time


class AppInfo(BaseModel):
    name: str
    bundle_id: str
    active: bool
    pid: int


class CaptureTemplateRequest(BaseModel):
    name: str
    region: Region
    source_path: str | None = None


class RunRequest(BaseModel):
    profile_id: str
    # 运行时变量：替换步骤里的 {{变量名}} 占位符（联系人、消息内容等）
    variables: dict[str, str] = Field(default_factory=dict)


class RecordAdvanceRequest(BaseModel):
    """边录边执行：要执行的步骤 + 执行后自动截图的延迟。"""
    steps: list[Step] = Field(default_factory=list)
    settings: AutomationSettings | None = None
    capture_delay: float = Field(default=0.8, ge=0, le=15)


class StatusResponse(BaseModel):
    running: bool
    active_profile_id: str | None = None
    active_step_id: str | None = None
    # 图执行时当前所在节点 id（线性流程为空）——纯加法字段，默认 None。
    active_node_id: str | None = None
    loop_index: int = 0
    stop_requested: bool = False
    message: str = "idle"


class LogEntry(BaseModel):
    seq: int
    ts: str
    level: Literal["info", "warn", "error", "success"] = "info"
    message: str


class TestMatchRequest(BaseModel):
    target: Target
    vision: VisionOptions = Field(default_factory=VisionOptions)
    delay: float = Field(default=0.0, ge=0, le=15)  # 留时间切到目标窗口再截屏


class BadgeTestRequest(BaseModel):
    delay: float = Field(default=0.0, ge=0, le=15)
    region_norm: list[float] | None = None


class CollectTestRequest(BaseModel):
    delay: float = Field(default=0.0, ge=0, le=15)
    region_norm: list[float] | None = None
    exclude: str = ""


class AiConfigBody(BaseModel):
    api_key: str | None = None
    model: str | None = None
    vision: bool | None = None


class AiPlanBody(BaseModel):
    task: str
    delay: float = Field(default=0.0, ge=0, le=15)


class AiRunBody(BaseModel):
    goal: str
    max_steps: int = Field(default=25, ge=1, le=80)
    settings: AutomationSettings | None = None
    # auto: 先尝试匹配已录流程（技能），没有再逐步探索（ReAct）
    # skills: 只用已录流程；react: 只用逐步探索
    mode: Literal["auto", "skills", "react"] = "auto"


class ChatMessageBody(BaseModel):
    """对话记忆库的一条消息。role: me=用户自己发的，them=对方发的。"""
    role: Literal["me", "them"]
    text: str
    source: str = "manual"


class TestMatchResponse(BaseModel):
    found: bool
    x: int | None = None
    y: int | None = None
    score: float | None = None
    scale: float | None = None
    message: str = ""


class RecorderStatus(BaseModel):
    recording: bool
    events: int = 0
    pending: int = 0   # 还在后台打标（OCR/裁模板）的点击数


class WebsiteTestRequest(BaseModel):
    query: str = "OpenAI"
    browser: str = "Google Chrome"
    click_result: bool = True
    click_x: int | None = None
    click_y: int | None = None
    wait_after_open: float = Field(default=2.0, ge=0)
    wait_after_search: float = Field(default=2.5, ge=0)


class WebsiteTestResponse(BaseModel):
    ok: bool
    message: str
    actions: list[str] = Field(default_factory=list)
