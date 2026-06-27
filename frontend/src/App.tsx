import {
  Activity,
  AlertTriangle,
  AppWindow,
  ArrowDown,
  ArrowUp,
  Bell,
  Boxes,
  Camera,
  CornerUpLeft,
  Crosshair,
  Disc3,
  GitBranch,
  Globe2,
  Keyboard,
  LogOut,
  MousePointer2,
  PauseCircle,
  Pin,
  Play,
  Plus,
  Radar,
  RefreshCw,
  Repeat,
  Scissors,
  Search,
  Settings,
  Sparkles,
  Square,
  Trash2,
  Wand2,
  Workflow,
  X
} from "lucide-react";
import { PointerEvent, useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api";
import { FlowsPanel } from "./FlowsPanel";
import { BlocksPanel } from "./BlocksPanel";
import { GraphEditor } from "./GraphEditor";
import { NodePalette } from "./NodePalette";
import { ActivityBar } from "./ActivityBar";
import { SettingsWorkspace } from "./SettingsWorkspace";
import { RecordPanel } from "./RecordPanel";
import type {
  ActionType,
  AppInfo,
  AutomationSettings,
  Block,
  Graph,
  LogEntry,
  OcrText,
  Profile,
  Region,
  RunnerStatus,
  ScreenshotResponse,
  Step,
  TemplateAsset,
  TestMatchResponse,
  VisionOptions
} from "./types";

/* ================= 常量与元数据 ================= */

type ActionMeta = { label: string; icon: typeof MousePointer2; cat: "mouse" | "app" | "key" | "time" | "web" | "misc" | "chat" };

const ACTIONS: Record<ActionType, ActionMeta> = {
  app: { label: "切换应用", icon: AppWindow, cat: "app" },
  click: { label: "单击", icon: MousePointer2, cat: "mouse" },
  double_click: { label: "双击", icon: MousePointer2, cat: "mouse" },
  right_click: { label: "右键", icon: MousePointer2, cat: "mouse" },
  hover: { label: "悬停", icon: Crosshair, cat: "mouse" },
  click_unread: { label: "点未读红点", icon: Bell, cat: "mouse" },
  input: { label: "输入文本", icon: Keyboard, cat: "key" },
  wait: { label: "等待", icon: PauseCircle, cat: "time" },
  wait_text: { label: "等待文字", icon: Search, cat: "time" },
  scroll: { label: "滚轮", icon: Activity, cat: "mouse" },
  hotkey: { label: "快捷键", icon: Keyboard, cat: "key" },
  screenshot: { label: "截图存档", icon: Camera, cat: "misc" },
  drag: { label: "拖拽", icon: MousePointer2, cat: "mouse" },
  alert: { label: "系统提醒", icon: Bell, cat: "misc" },
  sound: { label: "提示音", icon: Disc3, cat: "misc" },
  stop: { label: "停止流程", icon: Square, cat: "misc" },
  loop_start: { label: "循环开始", icon: Repeat, cat: "time" },
  loop_end: { label: "循环结束", icon: CornerUpLeft, cat: "time" },
  if_start: { label: "条件开始", icon: GitBranch, cat: "time" },
  if_else: { label: "否则", icon: GitBranch, cat: "time" },
  if_end: { label: "条件结束", icon: GitBranch, cat: "time" },
  loop_break: { label: "跳出循环", icon: LogOut, cat: "time" },
  web_goto: { label: "网页跳转", icon: Globe2, cat: "web" },
  web_click: { label: "网页点击", icon: Globe2, cat: "web" },
  web_input: { label: "网页输入", icon: Globe2, cat: "web" },
  web_wait: { label: "网页等待", icon: Globe2, cat: "web" },
  triage_unread: { label: "分诊未读", icon: Radar, cat: "chat" },
  read_chat: { label: "读会话入记忆", icon: Search, cat: "chat" },
  ai_reply: { label: "AI生成回复", icon: Sparkles, cat: "chat" },
  focus_input: { label: "点聊天输入框", icon: Crosshair, cat: "chat" },
  log_chat: { label: "记入对话库", icon: Pin, cat: "chat" },
  block: { label: "封装块", icon: Workflow, cat: "misc" }
};

const ADD_GROUPS: { title: string; items: ActionType[] }[] = [
  { title: "鼠标 / 视觉目标", items: ["click", "double_click", "right_click", "hover", "click_unread", "scroll", "drag"] },
  { title: "键盘", items: ["input", "hotkey"] },
  { title: "应用 / 流程控制", items: ["app", "wait", "wait_text", "loop_start", "loop_end", "screenshot", "alert", "sound", "stop"] },
  { title: "逻辑判断（if / 跳出）", items: ["if_start", "if_else", "if_end", "loop_break"] },
  { title: "对话自动化（记忆 + AI）", items: ["triage_unread", "read_chat", "ai_reply", "focus_input", "log_chat"] },
  { title: "网页（CSS / XPath）", items: ["web_goto", "web_click", "web_input", "web_wait"] }
];

const PARAM_META: Partial<Record<ActionType, { label: string; ph: string }>> = {
  input: { label: "输入内容", ph: "支持 {{item}} / {{index}} 变量" },
  wait: { label: "等待秒数", ph: "如 1.5" },
  wait_text: { label: "等待出现的文字", ph: "如：发送成功" },
  scroll: { label: "滚动行数", ph: "正数向上，负数向下" },
  hotkey: { label: "组合键", ph: "如 cmd+s、enter" },
  screenshot: { label: "保存路径（可空）", ph: "默认存到 data/screenshots" },
  drag: { label: "拖拽路径", ph: "x1,y1 -> x2,y2" },
  alert: { label: "提醒内容", ph: "弹出系统通知" },
  web_goto: { label: "网址", ph: "https://example.com" },
  web_click: { label: "选择器 / XPath", ph: "//button[text()='发布']" },
  web_input: { label: "选择器 / XPath", ph: "input[name='q']" },
  web_wait: { label: "选择器 / XPath", ph: ".result-item" },
  triage_unread: { label: "白名单（逗号分隔，可空）", ph: "空 = 用自动回复配置；命中后设 {{联系人}}" },
  read_chat: { label: "联系人（可空）", ph: "空 = 用 {{联系人}}；新消息入库并设 {{对方消息}}" },
  ai_reply: { label: "人设/语气（可空）", ph: "空 = 用配置里的人设；结果存入 {{回复内容}}" },
  focus_input: { label: "应用名（可空）", ph: "空 = 当前前台窗口" },
  log_chat: { label: "消息内容", ph: "如 {{回复内容}}；高级里 extra 填 me/them" }
};

const TARGET_ACTIONS = new Set<ActionType>(["click", "double_click", "right_click", "hover"]);
const VERIFY_ACTIONS = new Set<ActionType>([
  "click", "double_click", "right_click", "hover", "click_unread",
  "app", "input", "hotkey", "scroll", "web_goto", "web_click", "web_input"
]);
const NO_ADVANCED = new Set<ActionType>(["wait", "alert", "sound", "stop", "screenshot", "loop_start", "loop_end", "if_else", "if_end", "loop_break"]);

// if_start 的条件判断类型
const COND_KINDS: { value: string; label: string; ph: string }[] = [
  { value: "text", label: "屏幕出现文字", ph: "如：已登录、发送成功" },
  { value: "not_text", label: "屏幕没有文字", ph: "如：登录、验证码" },
  { value: "web", label: "网页元素出现", ph: "CSS 选择器，如 #content_left" },
  { value: "var", label: "变量判断", ph: "如 {{index}}==2、{{状态}}!=空" }
];

const LOOP_KIND_LABEL: Record<string, string> = {
  screen: "屏幕采集数组",
  list: "手动列表",
  count: "固定次数",
  while: "条件循环 while"
};

// 录制时不为这些应用自动生成"切换应用"（控制台自己跑在浏览器里）
const BROWSER_NAMES = new Set([
  "google chrome", "safari", "arc", "microsoft edge", "firefox",
  "brave browser", "chromium", "opera", "dia"
]);

/* ================= 工厂函数 ================= */

function uid() {
  return crypto.randomUUID().replace(/-/g, "").slice(0, 12);
}

function defaultVision(): VisionOptions {
  return { confidence: 0.82, grayscale: true, scale_min: 1, scale_max: 1, scale_step: 0.05, region: null };
}

function defaultSettings(): AutomationSettings {
  return {
    loop_mode: "once",
    loop_value: 1,
    playback_speed: 1,
    default_timeout: 15,
    humanize: true,
    start_delay: 3,
    loop_list: "",
    detect_interval: 0.12,
    move_duration: 0.08,
    click_hold: 0.04,
    settle_delay: 0.15,
    dodge_enabled: false,
    dodge_point_one: { x: 80, y: 80 },
    dodge_point_two: { x: 180, y: 80 },
    double_dodge: false,
    corner_failsafe: true,
    esc_failsafe: true,
    global_region: null,
    global_vision: defaultVision()
  };
}

function newStep(action: ActionType = "click"): Step {
  return {
    id: uid(),
    name: ACTIONS[action].label,
    action,
    enabled: true,
    target: {
      mode: TARGET_ACTIONS.has(action) ? "text" : "none",
      text: null,
      match_index: 0,
      recorded_center_norm: null,
      recorded_box_norm: null,
      recorded_scale: null,
      position_fallback: true,
      template_id: null,
      x: null,
      y: null,
      offset_x: 0,
      offset_y: 0,
      coordinate_space: "auto"
    },
    value: action === "wait" ? "1" : "",
    retry: action === "click" ? -1 : 1,
    timeout: null,
    fail_skip: 0,
    vision: null,
    verify_text: "",
    extra: "",
    loop_kind: "screen",
    params: {},
    out: ""
  };
}

function newProfile(): Profile {
  const now = new Date().toISOString().slice(0, 19);
  return {
    id: uid(),
    name: "未命名流程",
    notes: "",
    settings: defaultSettings(),
    steps: [],
    created_at: now,
    updated_at: now
  };
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function statusLabel(message: string) {
  const map: Record<string, string> = {
    idle: "空闲",
    stopping: "正在停止",
    "Workflow completed": "已完成",
    "Workflow stopped": "已停止",
    "Workflow failed": "运行失败"
  };
  if (message.startsWith("running ")) return "运行中";
  const stepMatch = message.match(/^step (\d+):/);
  if (stepMatch) return `运行中 · 第 ${stepMatch[1]} 步`;
  return map[message] ?? message;
}

function stepSummary(step: Step): string {
  if (step.action === "loop_start") return LOOP_KIND_LABEL[step.loop_kind ?? "screen"] ?? "";
  if (step.action === "loop_end") {
    const lines = Number(step.value || 0);
    return lines !== 0 ? `翻页滚动 ${lines} 行` : "回到循环开始";
  }
  if (step.action === "if_start") {
    const k = COND_KINDS.find((c) => c.value === (step.extra || "text"));
    return `${k?.label ?? "条件"}：${step.value || "(未填)"}`;
  }
  if (step.action === "if_else") return "否则";
  if (step.action === "if_end") return "条件结束";
  if (step.action === "loop_break") return "跳出循环";
  if (step.action === "block") {
    const ps = step.params ? Object.entries(step.params).map(([k, v]) => `${k}=${v}`).join(" ") : "";
    const out = step.out ? `→{${step.out}}` : "";
    return [ps, out].filter(Boolean).join("  ") || step.value || "未选块";
  }
  if (step.action === "app") return step.value || "未填应用";
  if (TARGET_ACTIONS.has(step.action)) {
    if (step.target.mode === "text") return `「${step.target.text ?? ""}」${step.target.template_id ? " +图" : ""}`;
    if (step.target.mode === "image") return "图像模板";
    if (step.target.mode === "coordinate") return `${step.target.x ?? "?"}, ${step.target.y ?? "?"}`;
    return "";
  }
  if (step.action === "click_unread") return `第 ${(step.target.match_index ?? 0) + 1} 个`;
  if (step.action === "wait") return `${step.value || "?"} 秒`;
  if (step.action === "web_input") return `${step.value} ← ${step.extra}`;
  return step.value || "";
}

/* ================= 主组件 ================= */

export function App() {
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [selectedStepId, setSelectedStepId] = useState("");
  const [templates, setTemplates] = useState<TemplateAsset[]>([]);
  const [apps, setApps] = useState<AppInfo[]>([]);
  const [perms, setPerms] = useState({ screen: false, ax: false, known: false });
  const [status, setStatus] = useState<RunnerStatus>({ running: false, loop_index: 0, stop_requested: false, message: "idle" });
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [screen, setScreen] = useState<ScreenshotResponse | null>(null);
  const [capturing, setCapturing] = useState(false);
  const [shotDelay, setShotDelay] = useState(3);
  const [showOcrBoxes, setShowOcrBoxes] = useState(true);
  const [autoAppSwitch, setAutoAppSwitch] = useState(true);
  const [liveExec, setLiveExec] = useState(true);
  const [selection, setSelection] = useState<Region | null>(null);
  const [badges, setBadges] = useState<number[][]>([]);
  const [templateName, setTemplateName] = useState("目标");
  const [match, setMatch] = useState<TestMatchResponse | null>(null);
  const [error, setError] = useState("");
  const [sideTab, setSideTab] = useState<"steps" | "ai" | "logs" | "flows" | "blocks">("steps");
  const [ws, setWs] = useState<"build" | "record" | "capture" | "blocks" | "run" | "ai" | "reply" | "settings">("build");
  const [graphs, setGraphs] = useState<Graph[]>([]);
  const [selectedGraphId, setSelectedGraphId] = useState<string>("");
  const [showSettings, setShowSettings] = useState(false);
  const [aiConfigured, setAiConfigured] = useState(false);
  const [aiKeyHint, setAiKeyHint] = useState("");
  const [aiKeyInput, setAiKeyInput] = useState("");
  const [aiModel, setAiModel] = useState("");
  const [aiVision, setAiVision] = useState(true);
  const [aiTask, setAiTask] = useState("");
  const [aiBusy, setAiBusy] = useState(false);
  const [aiRunning, setAiRunning] = useState(false);
  const [aiMode, setAiMode] = useState<"auto" | "skills" | "react">("auto");
  const [showAddMenu, setShowAddMenu] = useState(false);
  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [dragOverIndex, setDragOverIndex] = useState<number | null>(null);
  const [saveState, setSaveState] = useState<"" | "saving" | "saved">("");

  const [floatbarOn, setFloatbarOn] = useState(false);
  const [browserOn, setBrowserOn] = useState(false);
  const [browserBusy, setBrowserBusy] = useState(false);
  const [recording, setRecording] = useState(false);
  const shotSeqRef = useRef(0);

  const [dragging, setDragging] = useState(false);
  const dragStart = useRef<{ x: number; y: number } | null>(null);
  const imageRef = useRef<HTMLImageElement | null>(null);
  const dirtyRef = useRef(false);
  const saveTimer = useRef<number | null>(null);
  const logsEndRef = useRef<HTMLDivElement | null>(null);
  const wasRunning = useRef(false);

  const current = useMemo(() => profiles.find((p) => p.id === selectedId) ?? profiles[0], [profiles, selectedId]);
  const selectedStep = useMemo(
    () => current?.steps.find((s) => s.id === selectedStepId),
    [current, selectedStepId]
  );
  const currentRef = useRef(current);
  currentRef.current = current;

  // 块嵌套缩进：loop_start / if_start 向右缩进，loop_end / if_end 收回；
  // if_else 自身回退一级显示（与 if_start 平齐），其后步骤仍在块内。
  const stepDepths = useMemo(() => {
    const out: number[] = [];
    let depth = 0;
    (current?.steps ?? []).forEach((s) => {
      if (s.action === "loop_end" || s.action === "if_end") depth = Math.max(0, depth - 1);
      out.push(s.action === "if_else" ? Math.max(0, depth - 1) : depth);
      if (s.action === "loop_start" || s.action === "if_start") depth += 1;
    });
    return out;
  }, [current]);

  /* ---------- 启动与轮询 ---------- */

  useEffect(() => {
    void boot();
  }, []);

  async function loadGraphs() {
    try {
      const gs = await api.graphsList();
      setGraphs(gs);
      setSelectedGraphId((cur) => cur || gs[0]?.id || "");
    } catch {
      /* ignore */
    }
  }
  useEffect(() => {
    if (ws === "build") void loadGraphs();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ws]);

  useEffect(() => {
    const timer = window.setInterval(() => void refreshStatus(), 800);
    return () => window.clearInterval(timer);
  }, [logs]);

  useEffect(() => {
    if (status.running && !wasRunning.current) setSideTab("logs");
    wasRunning.current = status.running;
  }, [status.running]);

  useEffect(() => {
    if (sideTab === "logs") logsEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [logs, sideTab]);

  async function boot() {
    try {
      const [health, loadedProfiles, loadedTemplates] = await Promise.all([api.health(), api.profiles(), api.templates()]);
      setPerms({ screen: health.screen_recording, ax: health.accessibility, known: true });
      setProfiles(loadedProfiles);
      setSelectedId(loadedProfiles[0]?.id ?? "");
      setTemplates(loadedTemplates);
      void refreshApps();
      try {
        const [fb, pending, aiCfg, br] = await Promise.all([
          api.floatbarStatus(),
          api.recordPending(999999999),
          api.aiConfig(),
          api.browserStatus()
        ]);
        setFloatbarOn(fb.running);
        setBrowserOn(br.running);
        shotSeqRef.current = pending.seq; // 同步序号，避免把历史截图当成新截图
        setAiConfigured(aiCfg.configured);
        setAiKeyHint(aiCfg.key_hint);
        setAiModel(aiCfg.model);
        setAiVision(aiCfg.vision);
      } catch {
        /* 可选能力，不阻塞 */
      }
    } catch (err) {
      setError(String(err));
    }
  }

  async function toggleFloatbar() {
    try {
      const result = floatbarOn ? await api.floatbarStop() : await api.floatbarStart();
      setFloatbarOn(result.running);
    } catch (err) {
      setError(String(err));
    }
  }

  /** 网页录制浏览器：用 Playwright 内核拉起一个独立的、带调试端口的 Chromium。
   *  开着它再录网页流程，点击会被记成 CSS 选择器（视觉兜底），还能抓接口请求。
   *  独立 profile，与日常 Chrome 隔离，登录态长期保持。 */
  async function toggleBrowser() {
    setBrowserBusy(true);
    try {
      if (browserOn) {
        const r = await api.browserStop();
        setBrowserOn(r.running);
      } else {
        const r = await api.browserLaunch();
        setBrowserOn(r.running);
        if (!r.cdp_ready) setError("浏览器已启动，但调试端口尚未就绪，请稍候重试");
      }
    } catch (err) {
      setError(String(err));
    } finally {
      setBrowserBusy(false);
    }
  }

  /** 示教录制：监听你的真实鼠标/键盘操作。后端在每次点击瞬间自动打标
   *  （OCR 文字锚点 + 图像模板 + 归一化坐标），打字合并为输入步骤，
   *  应用切换自动补"切换应用"步骤——录完即得可稳定重放的流程。 */
  async function toggleRecorder() {
    try {
      if (!recording) {
        await api.startRecorder();
        setRecording(true);
      } else {
        const result = await api.stopRecorder();
        setRecording(false);
        if (result.steps.length) {
          updateProfile((p) => p.steps.push(...result.steps));
          setSelectedStepId(result.steps[result.steps.length - 1]?.id ?? "");
          setSideTab("steps");
        } else if ((result.events ?? 0) > 0) {
          setError(`录到了 ${result.events} 个原始事件，但没有可转成步骤的操作（修饰键/ESC 等会被忽略）。`);
        } else {
          setError(
            "没有监听到任何鼠标键盘事件。请检查：系统设置 → 隐私与安全性 → 「辅助功能」和「输入监听」里勾选启动后端的终端，改完重启终端再试。"
          );
        }
      }
    } catch (err) {
      setRecording(false);
      setError(String(err));
    }
  }

  async function refreshApps() {
    try {
      setApps(await api.apps());
    } catch {
      /* 不阻塞 */
    }
  }

  async function refreshStatus() {
    try {
      const latest = await api.status();
      setStatus(latest);
      const lastSeq = logs[logs.length - 1]?.seq ?? 0;
      const next = await api.logs(lastSeq);
      if (next.length) setLogs((items) => [...items, ...next].slice(-400));
      // 悬浮小条拍的截图：自动接收并展示
      const pending = await api.recordPending(shotSeqRef.current);
      if (pending.screenshot) {
        shotSeqRef.current = pending.seq;
        setScreen(pending.screenshot);
        setSelection(null);
        setMatch(null);
        setBadges([]);
      } else {
        shotSeqRef.current = Math.max(shotSeqRef.current, pending.seq);
      }
      if (aiRunning) {
        const a = await api.aiStatus();
        if (!a.running) setAiRunning(false);
      }
    } catch {
      /* 后端重启期间保持界面 */
    }
  }

  /* ---------- 自动保存 ---------- */

  useEffect(() => {
    if (!dirtyRef.current) return;
    if (saveTimer.current) window.clearTimeout(saveTimer.current);
    saveTimer.current = window.setTimeout(async () => {
      const profile = currentRef.current;
      if (!profile) return;
      dirtyRef.current = false;
      try {
        await api.saveProfile(profile);
        setSaveState("saved");
      } catch (err) {
        setSaveState("");
        setError(String(err));
      }
    }, 900);
  }, [profiles]);

  function updateProfile(mutator: (draft: Profile) => void) {
    if (!current) return;
    dirtyRef.current = true;
    setSaveState("saving");
    setProfiles((items) =>
      items.map((p) => {
        if (p.id !== current.id) return p;
        const draft = clone(p);
        mutator(draft);
        return draft;
      })
    );
  }

  function updateSettings(mutator: (s: AutomationSettings) => void) {
    updateProfile((p) => mutator(p.settings));
  }

  function updateStep(stepId: string, mutator: (s: Step) => void) {
    updateProfile((p) => {
      const step = p.steps.find((s) => s.id === stepId);
      if (step) mutator(step);
    });
  }

  async function flushSave() {
    if (saveTimer.current) window.clearTimeout(saveTimer.current);
    const profile = currentRef.current;
    if (!profile) return;
    dirtyRef.current = false;
    await api.saveProfile(profile);
    setSaveState("saved");
  }

  /* ---------- 流程 CRUD ---------- */

  async function addProfile() {
    try {
      const created = await api.createProfile(newProfile());
      setProfiles((items) => [...items, created]);
      setSelectedId(created.id);
      setSelectedStepId("");
    } catch (err) {
      setError(String(err));
    }
  }

  async function removeCurrent() {
    if (!current) return;
    if (!window.confirm(`确认删除流程「${current.name}」？`)) return;
    await api.deleteProfile(current.id);
    const next = await api.profiles();
    setProfiles(next);
    setSelectedId(next[0]?.id ?? "");
    setSelectedStepId("");
    setShowSettings(false);
  }

  /* ---------- 步骤操作 ---------- */

  function addStep(action: ActionType) {
    const step = newStep(action);
    updateProfile((p) => p.steps.push(step));
    setSelectedStepId(step.id);
    setShowAddMenu(false);
    setSideTab("steps");
  }

  function insertBlock(block: Block, params: Record<string, string>, out: string) {
    if (!current) {
      setError("先选一个流程，再把块插进去");
      return;
    }
    const step = newStep("block");
    step.value = block.id;
    step.name = "🧩 " + block.name;
    step.params = params;
    step.out = out;
    updateProfile((p) => p.steps.push(step));
    setSelectedStepId(step.id);
    setSideTab("steps");
  }

  function deleteStep(stepId: string) {
    updateProfile((p) => {
      p.steps = p.steps.filter((s) => s.id !== stepId);
    });
    if (selectedStepId === stepId) setSelectedStepId("");
  }

  function moveStepTo(from: number, to: number) {
    updateProfile((p) => {
      if (from < 0 || from >= p.steps.length || to < 0 || to >= p.steps.length) return;
      const [step] = p.steps.splice(from, 1);
      p.steps.splice(to, 0, step);
    });
  }

  /* ---------- 截屏与录制 ---------- */

  async function takeScreenshot() {
    try {
      setCapturing(true);
      const shot = await api.screenshot(null, true, shotDelay);
      setScreen(shot);
      setSelection(null);
      setMatch(null);
      setBadges([]);
    } catch (err) {
      setError(String(err));
    } finally {
      setCapturing(false);
    }
  }

  /** 点选 OCR 文字框 → 生成"点击该文字"步骤（自动加切换应用 + 可选边录边执行） */
  async function addStepFromText(item: OcrText) {
    if (!screen || !current) return;
    const [x, y, w, h] = item.box;
    const step = newStep("click");
    step.name = `点击「${item.text}」`;
    step.target.mode = "text";
    step.target.text = item.text;
    step.target.recorded_center_norm = [(x + w / 2) / screen.width, (y + h / 2) / screen.height];
    step.target.recorded_box_norm = [x / screen.width, y / screen.height, w / screen.width, h / screen.height];
    step.target.recorded_scale = screen.scale;
    try {
      const pad = 10;
      const region: Region = {
        x: Math.max(0, Math.round(x - pad)),
        y: Math.max(0, Math.round(y - pad)),
        width: Math.min(screen.width, Math.round(w + pad * 2)),
        height: Math.min(screen.height, Math.round(h + pad * 2))
      };
      const asset = await api.captureTemplate(item.text.slice(0, 20) || "目标", region, screen.saved_path);
      step.target.template_id = asset.id;
      setTemplates((items) => [...items, asset]);
    } catch {
      /* 兜底模板失败不阻塞 */
    }

    const frontApp = (screen.front_app ?? "").trim();
    const created: Step[] = [];
    if (frontApp && autoAppSwitch && !BROWSER_NAMES.has(frontApp.toLowerCase())) {
      const lastApp = [...(current?.steps ?? [])].reverse().find((s) => s.action === "app");
      if (!lastApp || lastApp.value.trim().toLowerCase() !== frontApp.toLowerCase()) {
        const sw = newStep("app");
        sw.name = `切换到「${frontApp}」`;
        sw.value = frontApp;
        created.push(sw);
      }
    }
    created.push(step);
    updateProfile((p) => p.steps.push(...created));
    setSelectedStepId(step.id);

    if (liveExec && current) {
      try {
        setCapturing(true);
        const execSteps = [...created];
        if (frontApp && !BROWSER_NAMES.has(frontApp.toLowerCase()) && execSteps[0]?.action !== "app") {
          const ensure = newStep("app");
          ensure.name = `确保「${frontApp}」在前台`;
          ensure.value = frontApp;
          execSteps.unshift(ensure);
        }
        const result = await api.recordAdvance(execSteps, current.settings, 1.0);
        const failed = result.statuses.find((s) => s !== "success");
        if (failed) setError(`这一步执行结果：${failed}。已截回当前画面，请检查。`);
        setScreen(result.screenshot);
        setSelection(null);
        setBadges([]);
      } catch (err) {
        setError(String(err));
      } finally {
        setCapturing(false);
      }
    }
  }

  async function captureTemplate() {
    if (!selection || !screen) return;
    if (selection.width < 12 || selection.height < 12) {
      setError(`框选区域太小（${selection.width}x${selection.height}px），请拖出一个完整按钮大小的框。`);
      return;
    }
    try {
      const asset = await api.captureTemplate(templateName || "目标", selection, screen.saved_path);
      setTemplates((items) => [...items, asset]);
      setSelection(null);
    } catch (err) {
      setError(String(err));
    }
  }

  async function testSelectedMatch() {
    if (!selectedStep) return;
    try {
      setCapturing(true);
      // 红点步骤：可视化测试——截图 + 检测结果一起回显
      if (selectedStep.action === "click_unread") {
        const r = await api.visionBadges(shotDelay, selectedStep.target.region_norm ?? null);
        setScreen({
          image: r.image,
          width: r.width,
          height: r.height,
          scale: r.scale,
          saved_path: "",
          texts: [],
          front_app: r.front_app ?? null
        });
        setBadges(r.badges);
        setSelection(null);
        setMatch({
          found: r.count > 0,
          x: null,
          y: null,
          score: null,
          scale: null,
          message: r.count > 0 ? `检测到 ${r.count} 个红点（画布上红框标出）` : "没有检测到红点——确认目标在屏幕上，或调整搜索区域"
        });
        return;
      }
      // 循环采集步骤：把将要拿到的数组条目画在画布上
      if (selectedStep.action === "loop_start") {
        const r = await api.visionCollect(shotDelay, selectedStep.target.region_norm ?? null, selectedStep.extra || "");
        setScreen({
          image: r.image,
          width: r.width,
          height: r.height,
          scale: r.scale,
          saved_path: "",
          texts: [],
          front_app: null
        });
        setBadges(r.items.map((it) => it.box));
        setSelection(null);
        const preview = r.items.slice(0, 6).map((it) => it.text).join("、");
        setMatch({
          found: r.count > 0,
          x: null,
          y: null,
          score: null,
          scale: null,
          message: r.count > 0 ? `采集到 ${r.count} 项：${preview}${r.count > 6 ? "…" : ""}` : "没有采集到条目——检查区域和排除词"
        });
        return;
      }
      const vision = selectedStep.vision ?? current?.settings.global_vision ?? defaultVision();
      const result = await api.testMatch(selectedStep.target, vision, shotDelay);
      setMatch(result);
    } catch (err) {
      setError(String(err));
    } finally {
      setCapturing(false);
    }
  }

  /* ---------- 运行 ---------- */

  /** 收集步骤里的 {{变量}} 占位符（item/index 是循环内置变量，不算）。 */
  function collectVariables(steps: Step[]): string[] {
    const found: string[] = [];
    for (const s of steps) {
      for (const txt of [s.value, s.verify_text, s.extra, s.target?.text ?? ""]) {
        for (const m of String(txt ?? "").matchAll(/\{\{\s*([^{}\s]+)\s*\}\}/g)) {
          if (m[1] !== "item" && m[1] !== "index" && !found.includes(m[1])) found.push(m[1]);
        }
      }
    }
    return found;
  }

  async function runCurrent() {
    if (!current) return;
    try {
      await flushSave();
      // 参数化流程：运行前把 {{变量}} 的值问清楚（AI 调用时则由 AI 自动填）
      const vars: Record<string, string> = {};
      for (const name of collectVariables(current.steps)) {
        const v = window.prompt(`流程变量 {{${name}}} 的值：`);
        if (v === null) return;
        vars[name] = v;
      }
      await api.run(current.id, vars);
      await refreshStatus();
    } catch (err) {
      setError(String(err));
    }
  }

  async function stopRun() {
    await api.stop();
    await refreshStatus();
  }

  /* ---------- AI ---------- */

  async function aiGenerateSteps() {
    if (!aiTask.trim() || !current) return;
    try {
      setAiBusy(true);
      const result = await api.aiPlan(aiTask, shotDelay);
      if (result.steps.length) {
        updateProfile((p) => p.steps.push(...result.steps));
        setSelectedStepId(result.steps[result.steps.length - 1]?.id ?? "");
        setSideTab("steps");
      } else {
        setError("AI 没有生成步骤，换个说法或先截图让它看到屏幕。");
      }
    } catch (err) {
      setError(String(err));
    } finally {
      setAiBusy(false);
    }
  }

  async function aiAutonomousRun() {
    if (!aiTask.trim() || !current) return;
    try {
      setAiBusy(true);
      await api.aiRun(aiTask, current.settings, 25, aiMode);
      setAiRunning(true);
      setSideTab("logs");
    } catch (err) {
      setError(String(err));
    } finally {
      setAiBusy(false);
    }
  }

  async function aiStop() {
    await api.aiStop();
    setAiRunning(false);
  }

  async function markElements() {
    try {
      setCapturing(true);
      const r = await api.visionElements(shotDelay, null);
      setScreen({
        image: r.image,
        width: r.width,
        height: r.height,
        scale: r.scale,
        saved_path: "",
        texts: [],
        front_app: null
      });
      setBadges([]);
      setSelection(null);
      setMatch({
        found: r.count > 0,
        x: null,
        y: null,
        score: null,
        scale: null,
        message: r.count > 0
          ? `${r.front_app ?? ""} · 切分出 ${r.count} 个可点元素（含输入框/图标），编号已叠加`
          : "没有切分到元素，先切到目标应用"
      });
    } catch (err) {
      setError(String(err));
    } finally {
      setCapturing(false);
    }
  }

  async function saveAiKey() {
    try {
      const cfg = await api.aiSetConfig(aiKeyInput.trim() || null, aiModel.trim() || null, aiVision);
      setAiConfigured(cfg.configured);
      setAiKeyHint(cfg.key_hint);
      setAiModel(cfg.model);
      setAiVision(cfg.vision);
      setAiKeyInput("");
    } catch (err) {
      setError(String(err));
    }
  }

  async function saveAiModel(model: string, vision: boolean) {
    try {
      const cfg = await api.aiSetConfig(null, model, vision);
      setAiModel(cfg.model);
      setAiVision(cfg.vision);
    } catch (err) {
      setError(String(err));
    }
  }

  /* ---------- 画布框选 ---------- */

  function pointFromEvent(event: PointerEvent<HTMLImageElement>) {
    if (!screen || !imageRef.current) return null;
    const rect = imageRef.current.getBoundingClientRect();
    const x = Math.round(((event.clientX - rect.left) / rect.width) * screen.width);
    const y = Math.round(((event.clientY - rect.top) / rect.height) * screen.height);
    return { x: Math.max(0, Math.min(screen.width, x)), y: Math.max(0, Math.min(screen.height, y)) };
  }

  function beginCrop(event: PointerEvent<HTMLImageElement>) {
    const point = pointFromEvent(event);
    if (!point) return;
    dragStart.current = point;
    setDragging(true);
    setSelection({ x: point.x, y: point.y, width: 1, height: 1 });
  }

  function updateCrop(event: PointerEvent<HTMLImageElement>) {
    if (!dragging || !dragStart.current) return;
    const point = pointFromEvent(event);
    if (!point) return;
    setSelection({
      x: Math.min(dragStart.current.x, point.x),
      y: Math.min(dragStart.current.y, point.y),
      width: Math.max(1, Math.abs(point.x - dragStart.current.x)),
      height: Math.max(1, Math.abs(point.y - dragStart.current.y))
    });
  }

  function endCrop() {
    setDragging(false);
    dragStart.current = null;
    // 误点（没拖动）不留 1px 残影
    setSelection((sel) => (sel && (sel.width < 4 || sel.height < 4) ? null : sel));
  }

  /* ---------- 渲染 ---------- */

  const pillClass = status.running
    ? "pill running"
    : status.message === "Workflow failed"
      ? "pill failed"
      : status.message === "Workflow completed"
        ? "pill done"
        : "pill";

  return (
    <div className="shell">
      {/* ======== 顶栏 ======== */}
      <header className="topbar">
        <div className="brand">
          <Radar size={20} />
          <div>
            Maestro<br />
            <small>纯视觉 · 拟人化 · 本地运行</small>
          </div>
        </div>
        <input
          className="flow-name"
          value={current?.name ?? ""}
          placeholder="流程名称"
          onChange={(e) => updateProfile((p) => (p.name = e.target.value))}
        />
        <span className="save-hint">{saveState === "saving" ? "保存中…" : saveState === "saved" ? "已保存" : ""}</span>
        <div className="topbar-spacer" />
        <span className={pillClass}>
          <span className="dot" />
          {statusLabel(status.message)}
        </span>
        <button className="btn ghost" onClick={() => setShowSettings(true)} title="运行设置">
          <Settings size={16} />
        </button>
        <button className="btn primary" onClick={() => void runCurrent()} disabled={!current || status.running || !current?.steps.length}>
          <Play size={15} />
          运行
        </button>
        <button className="btn danger" onClick={() => void stopRun()} disabled={!status.running}>
          <Square size={13} />
          停止
        </button>
      </header>

      <div className={ws === "build" || ws === "record" || ws === "capture" ? "body" : "body workspace ws-" + ws}>
        <ActivityBar
          active={ws}
          running={status.running}
          onChange={(w) => {
            setWs(w);
            if (w === "blocks") setSideTab("blocks");
            else if (w === "run") setSideTab("flows");
            else if (w === "ai") setSideTab("ai");
            else setSideTab("steps");
          }}
        />
        {ws === "build" ? (
          <>
            <aside className="rail">
              <div className="rail-head">
                图
                <button className="icon-btn" onClick={() => setSelectedGraphId("")} title="新建图">
                  <Plus size={15} />
                </button>
              </div>
              <nav className="flow-list">
                {graphs.map((g) => (
                  <button
                    key={g.id}
                    className={g.id === selectedGraphId ? "flow-item active" : "flow-item"}
                    onClick={() => setSelectedGraphId(g.id)}
                  >
                    <span className="name">{g.name}</span>
                    <span className="count">{g.nodes?.length ?? 0} 节点</span>
                  </button>
                ))}
                {!graphs.length && (
                  <div className="empty" style={{ padding: "12px" }}>
                    还没有图。<br />从右侧拖块进画布、连线，点保存即建。
                  </div>
                )}
              </nav>
            </aside>
            <GraphEditor
              key={selectedGraphId || "new"}
              graphId={selectedGraphId || undefined}
              onGraphSaved={() => void loadGraphs()}
            />
            <NodePalette />
          </>
        ) : ws === "settings" ? (
          <div className="ws-page settings-page">
            <SettingsWorkspace />
          </div>
        ) : (
          <>
        {/* ======== 左栏：流程 ======== */}
        <aside className="rail">
          <div className="rail-head">
            流程
            <button className="icon-btn" onClick={() => void addProfile()} title="新建流程">
              <Plus size={15} />
            </button>
          </div>
          <nav className="flow-list">
            {profiles.map((p) => (
              <button
                key={p.id}
                className={p.id === current?.id ? "flow-item active" : "flow-item"}
                onClick={() => {
                  setSelectedId(p.id);
                  setSelectedStepId("");
                }}
              >
                <span className="name">{p.name}</span>
                <span className="count">{p.steps.length} 步</span>
              </button>
            ))}
          </nav>
          <div className="rail-foot">
            <div className="perm">
              <span className={`dot ${perms.known && perms.screen ? "ok" : "bad"}`} />
              屏幕录制权限{perms.known && perms.screen ? "正常" : "缺失"}
            </div>
            <div className="perm">
              <span className={`dot ${perms.known && perms.ax ? "ok" : "bad"}`} />
              辅助功能权限{perms.known && perms.ax ? "正常" : "缺失"}
            </div>
            <div className="kbd-hint">
              急停：鼠标甩到<b>右上角</b>或按 <b>ESC</b>
            </div>
          </div>
        </aside>

        {/* ======== 中栏：录制画布 ======== */}
        <main className="canvas">
          {ws === "record" ? (
            <RecordPanel
              recording={recording}
              onToggle={() => void toggleRecorder()}
              browserOn={browserOn}
              browserBusy={browserBusy}
              onToggleBrowser={() => void toggleBrowser()}
              autoAppSwitch={autoAppSwitch}
              onToggleAuto={setAutoAppSwitch}
              stepCount={current?.steps.length ?? 0}
              frontApp={screen?.front_app}
            />
          ) : (
            <>
          <div className="canvas-toolbar">
            <select value={shotDelay} onChange={(e) => setShotDelay(Number(e.target.value))} title="截图/测试前的倒计时，留时间切到目标应用">
              <option value={0}>立即</option>
              <option value={3}>3 秒后</option>
              <option value={5}>5 秒后</option>
            </select>
            <button className="btn primary" onClick={() => void takeScreenshot()} disabled={capturing}>
              <Camera size={15} />
              {capturing ? "请稍候…" : "截图并识别"}
            </button>
            <button
              className="btn"
              onClick={() => void markElements()}
              disabled={capturing}
              title="把屏幕切分成带编号的元素（含无文字的输入框），这就是 AI 眼中看到的可点目标"
            >
              <Sparkles size={15} />
              标注元素
            </button>
            <button
              className="btn"
              onClick={() => void testSelectedMatch()}
              disabled={
                capturing ||
                !selectedStep ||
                (!TARGET_ACTIONS.has(selectedStep.action) &&
                  selectedStep.action !== "click_unread" &&
                  !(selectedStep.action === "loop_start" && (selectedStep.loop_kind ?? "screen") === "screen"))
              }
              title="对当前选中步骤做一次定位测试（共用左侧倒计时；红点/循环采集会把结果画在画布上）"
            >
              <Crosshair size={15} />
              测试定位
            </button>
            <div className="spacer" />
            {screen?.front_app && (
              <span className="chip-static">
                前台应用 <b>{screen.front_app}</b>
              </span>
            )}
            <button
              className={floatbarOn ? "chip on" : "chip"}
              onClick={() => void toggleFloatbar()}
              title="桌面悬浮小条：置顶不抢焦点，在任何应用里随手点「📷 截图」，截图自动出现在这里（无需倒计时）"
            >
              <Pin size={12} /> 悬浮按钮
            </button>
            <button className={liveExec ? "chip on" : "chip"} onClick={() => setLiveExec(!liveExec)} title="点选文字后，引擎真实执行该步骤并自动截回新画面">
              <span className="tick">{liveExec ? "●" : "○"}</span> 边录边执行
            </button>
            <button className={autoAppSwitch ? "chip on" : "chip"} onClick={() => setAutoAppSwitch(!autoAppSwitch)} title="生成步骤时自动补一步「切换应用」" style={{ display: "none" }}>
              <span className="tick">{autoAppSwitch ? "●" : "○"}</span> 自动切应用
            </button>
            <button className={showOcrBoxes ? "chip on" : "chip"} onClick={() => setShowOcrBoxes(!showOcrBoxes)}>
              <span className="tick">{showOcrBoxes ? "●" : "○"}</span> 文字框 {screen ? `(${screen.texts.length})` : ""}
            </button>
          </div>

          <div className="canvas-stage">
            {screen ? (
              <div className="stage-frame">
                <img
                  ref={imageRef}
                  src={screen.image}
                  alt="屏幕截图"
                  onPointerDown={beginCrop}
                  onPointerMove={updateCrop}
                  onPointerUp={endCrop}
                  onPointerLeave={endCrop}
                  draggable={false}
                />
                {showOcrBoxes &&
                  screen.texts.map((item, index) => (
                    <button
                      key={`${index}-${item.text}`}
                      className="ocr-box"
                      title={`点击生成步骤：点击「${item.text}」`}
                      style={{
                        left: `${(item.box[0] / screen.width) * 100}%`,
                        top: `${(item.box[1] / screen.height) * 100}%`,
                        width: `${(item.box[2] / screen.width) * 100}%`,
                        height: `${(item.box[3] / screen.height) * 100}%`
                      }}
                      onPointerDown={(e) => e.stopPropagation()}
                      onClick={() => void addStepFromText(item)}
                    />
                  ))}
                {badges.map((b, i) => (
                  <div
                    key={`badge-${i}`}
                    className="badge-box"
                    title={`红点 ${i + 1}（匹配序号 ${i}）`}
                    style={{
                      left: `${(b[0] / screen.width) * 100}%`,
                      top: `${(b[1] / screen.height) * 100}%`,
                      width: `${(b[2] / screen.width) * 100}%`,
                      height: `${(b[3] / screen.height) * 100}%`
                    }}
                  />
                ))}
                {selection && (
                  <div
                    className="selection-box"
                    style={{
                      left: `${(selection.x / screen.width) * 100}%`,
                      top: `${(selection.y / screen.height) * 100}%`,
                      width: `${(selection.width / screen.width) * 100}%`,
                      height: `${(selection.height / screen.height) * 100}%`
                    }}
                  />
                )}
                {selection && selection.width >= 4 && (
                  <div className="crop-bar">
                    <input value={templateName} onChange={(e) => setTemplateName(e.target.value)} placeholder="模板名称" />
                    <button className="btn primary sm" onClick={() => void captureTemplate()}>
                      <Scissors size={13} />
                      存为图像模板
                    </button>
                    <button className="btn ghost sm" onClick={() => setSelection(null)}>
                      取消
                    </button>
                  </div>
                )}
              </div>
            ) : (
              <div className="stage-empty">
                <h3>三步录制一个自动化流程</h3>
                <p style={{ color: "var(--faint)", fontSize: 12.5, margin: "-8px 0 18px" }}>
                  或者切到右侧 <b style={{ color: "var(--accent)" }}>AI</b> 标签，直接用大白话让千问帮你做
                </p>
                <ol>
                  <li>
                    <span className="n">1</span>
                    <span>选「3 秒后」→ 点 <b>截图并识别</b> → 倒计时内切到目标应用（如 Chrome）</span>
                  </li>
                  <li>
                    <span className="n">2</span>
                    <span>屏幕文字会被绿框标出，<b>点一下要点击的文字</b>就生成一步；开着「边录边执行」会自动做完这步并截回新画面</span>
                  </li>
                  <li>
                    <span className="n">3</span>
                    <span>右侧补充输入/快捷键等步骤，点 <b>运行</b>。图标类按钮用拖拽框选存图像模板</span>
                  </li>
                </ol>
              </div>
            )}
          </div>

          <div className="canvas-foot">
            {match && (
              <span className="chip-static" style={{ color: match.found ? "var(--accent)" : "var(--danger)" }}>
                {match.found ? `✓ 命中 (${match.x}, ${match.y}) · ${match.message} · 分数 ${match.score}` : `✗ 未找到 · ${match.message}`}
              </span>
            )}
            {templates.length > 0 && selectedStep && TARGET_ACTIONS.has(selectedStep.action) ? (
              <div className="tpl-strip" title="点击图片设为当前步骤的图像模板/兜底">
                {templates.slice(-8).map((t) => (
                  <button
                    key={t.id}
                    onClick={() =>
                      updateStep(selectedStep.id, (s) => {
                        s.target.template_id = t.id;
                        if (s.target.mode === "coordinate") s.target.mode = "image";
                      })
                    }
                  >
                    <img src={`/api/templates/${t.id}/image`} alt={t.name} />
                  </button>
                ))}
              </div>
            ) : (
              <span className="tip">
                裁模板时避开会变的内容（选中高亮、消息预览、时间、角标）；能点文字就优先点文字框
              </span>
            )}
          </div>
            </>
          )}
        </main>

        {/* ======== 右栏：步骤 / 日志 ======== */}
        <aside className="side">
          <div className="side-tabs">
            <button className={sideTab === "steps" ? "side-tab active" : "side-tab"} onClick={() => setSideTab("steps")}>
              步骤<span className="badge">{current?.steps.length ?? 0}</span>
            </button>
            <button className={sideTab === "logs" ? "side-tab active" : "side-tab"} onClick={() => setSideTab("logs")}>
              日志<span className="badge">{logs.length}</span>
            </button>
          </div>

          <div className="side-body">
            {sideTab === "steps" ? (
              <>
                <div className="step-list">
                  {current?.steps.map((step, index) => {
                    const meta = ACTIONS[step.action];
                    const Icon = meta.icon;
                    const isSelected = selectedStep?.id === step.id;
                    return (
                      <div
                        key={step.id}
                        className={[
                          "step-card",
                          isSelected ? "selected" : "",
                          status.active_step_id === step.id ? "executing" : "",
                          dragIndex === index ? "dragging" : "",
                          dragOverIndex === index ? "drag-over" : ""
                        ].join(" ")}
                        style={stepDepths[index] ? { marginLeft: stepDepths[index] * 16 } : undefined}
                      >
                        <div
                          className="step-head"
                          draggable
                          onDragStart={() => setDragIndex(index)}
                          onDragOver={(e) => {
                            e.preventDefault();
                            setDragOverIndex(index);
                          }}
                          onDragLeave={() => setDragOverIndex((i) => (i === index ? null : i))}
                          onDrop={() => {
                            if (dragIndex !== null && dragIndex !== index) moveStepTo(dragIndex, index);
                            setDragIndex(null);
                            setDragOverIndex(null);
                          }}
                          onDragEnd={() => {
                            setDragIndex(null);
                            setDragOverIndex(null);
                          }}
                          onClick={() => setSelectedStepId(isSelected ? "" : step.id)}
                          title="点击展开编辑 · 拖拽调整顺序"
                        >
                          <span className="step-num">{index + 1}</span>
                          <span className={`step-icon cat-${meta.cat}`}>
                            <Icon size={14} />
                          </span>
                          <span className="step-title">{step.name}</span>
                          <span className="step-sub">{stepSummary(step)}</span>
                          <span className="step-actions">
                            <button
                              className="icon-btn"
                              title="上移"
                              onClick={(e) => {
                                e.stopPropagation();
                                moveStepTo(index, index - 1);
                              }}
                            >
                              <ArrowUp size={13} />
                            </button>
                            <button
                              className="icon-btn"
                              title="下移"
                              onClick={(e) => {
                                e.stopPropagation();
                                moveStepTo(index, index + 1);
                              }}
                            >
                              <ArrowDown size={13} />
                            </button>
                            <button
                              className="icon-btn danger"
                              title="删除"
                              onClick={(e) => {
                                e.stopPropagation();
                                deleteStep(step.id);
                              }}
                            >
                              <Trash2 size={13} />
                            </button>
                          </span>
                        </div>
                        {isSelected && (
                          <StepEditor
                            step={step}
                            templates={templates}
                            apps={apps}
                            selectionNorm={
                              selection && screen
                                ? [
                                    selection.x / screen.width,
                                    selection.y / screen.height,
                                    selection.width / screen.width,
                                    selection.height / screen.height
                                  ]
                                : null
                            }
                            onRefreshApps={() => void refreshApps()}
                            onChange={(mutator) => updateStep(step.id, mutator)}
                          />
                        )}
                      </div>
                    );
                  })}
                  {!current?.steps.length && (
                    <div className="empty">
                      还没有步骤。
                      <br />
                      在左侧截图点选文字，或点下方按钮手动添加。
                    </div>
                  )}
                </div>
              </>
            ) : sideTab === "ai" ? (
              <div className="ai-panel">
                {!aiConfigured ? (
                  <div className="ai-setup">
                    <Sparkles size={20} />
                    <p>先填入通义千问 API Key（DashScope，sk- 开头）即可启用 AI。</p>
                    <input
                      type="password"
                      value={aiKeyInput}
                      placeholder="sk-..."
                      onChange={(e) => setAiKeyInput(e.target.value)}
                    />
                    <input
                      type="text"
                      value={aiModel}
                      placeholder="模型名，如 qwen3.7-plus / qwen-vl-max-latest"
                      onChange={(e) => setAiModel(e.target.value)}
                    />
                    <label className="switch-line" style={{ alignSelf: "start" }}>
                      <input type="checkbox" checked={aiVision} onChange={(e) => setAiVision(e.target.checked)} />
                      这是看图（视觉）模型 —— 打标点输入框需要开启
                    </label>
                    <button className="btn primary" style={{ width: "100%" }} onClick={() => void saveAiKey()}>
                      保存并启用
                    </button>
                  </div>
                ) : (
                  <>
                    <div className="ai-hello">
                      <Sparkles size={15} />
                      <span>用大白话描述要做的事，AI 优先调用你示教录制的流程（技能），秒级开跑</span>
                    </div>
                    <textarea
                      className="ai-task"
                      value={aiTask}
                      placeholder={"例如：\n找到联系人「张三」，发送：你好\n或：把会话列表里每个联系人都发一遍：在吗"}
                      onChange={(e) => setAiTask(e.target.value)}
                    />
                    <label className="switch-line" title="技能优先：AI 只调一次大模型挑流程/填参数，然后引擎全速重放；逐步探索：每一步都截图问大模型（慢，但能应付没录过的任务）">
                      执行方式
                      <select value={aiMode} onChange={(e) => setAiMode(e.target.value as "auto" | "skills" | "react")}>
                        <option value="auto">技能优先，没录过的再逐步探索（推荐）</option>
                        <option value="skills">只用已录流程（最快最稳）</option>
                        <option value="react">逐步探索（每步问 AI，慢）</option>
                      </select>
                    </label>
                    <div className="ai-actions">
                      {aiRunning ? (
                        <button className="btn danger" style={{ width: "100%" }} onClick={() => void aiStop()}>
                          <Square size={14} />
                          停止 AI
                        </button>
                      ) : (
                        <>
                          <button className="btn primary" onClick={() => void aiAutonomousRun()} disabled={aiBusy || !aiTask.trim()}>
                            <Wand2 size={15} />
                            {aiBusy ? "请稍候…" : "AI 自主执行"}
                          </button>
                          <button className="btn" onClick={() => void aiGenerateSteps()} disabled={aiBusy || !aiTask.trim()}>
                            <Plus size={15} />
                            生成步骤
                          </button>
                        </>
                      )}
                    </div>
                    <div className="ai-tips">
                      <p><b>技能优先（快）</b>：左侧每条流程都是 AI 的"技能"。流程里写 {"{{变量}}"} 占位符（如点击「{"{{联系人}}"}」、输入「{"{{内容}}"}」），AI 理解命令后自动填值，一次调用、引擎全速重放，还能把几条流程组合成新流程存起来。用<b>示教录制</b>亲手做一遍就能生成这样的流程。</p>
                      <p><b>逐步探索（慢）</b>：先给屏幕元素打编号（含无字的输入框），千问看带编号的图选"点几号"→执行→再截图，循环到完成。倒计时{shotDelay}秒内切到目标应用，过程在「日志」标签实时显示。</p>
                      <p><b>生成步骤</b>：只规划不执行，步骤追加到流程，你审查后再运行。</p>
                      <p>想看 AI 眼里的元素编号？画布工具条点<b>「标注元素」</b>。打标看图需要<b>视觉模型</b>（模型名建议含 vl，如 qwen-vl-max-latest）。</p>
                      <p className="ai-key-row">
                        <span>模型 <b>{aiModel}</b> · 密钥 {aiKeyHint}</span>
                        <button className="btn ghost sm" onClick={() => setAiConfigured(false)}>更换</button>
                      </p>
                      <label className="switch-line">
                        <input
                          type="checkbox"
                          checked={aiVision}
                          onChange={(e) => void saveAiModel(aiModel, e.target.checked)}
                        />
                        视觉模型（给 AI 发带编号截图）{aiVision ? "" : " —— 当前关闭，输入框可能点不准"}
                      </label>
                    </div>
                  </>
                )}
              </div>
            ) : sideTab === "logs" ? (
              <>
                <div className="log-list">
                  {logs.map((entry) => (
                    <div key={entry.seq} className={`log-line ${entry.level}`}>
                      <time>{entry.ts.split("T").pop()}</time>
                      <span>{entry.message}</span>
                    </div>
                  ))}
                  {!logs.length && <div className="empty">还没有运行日志。</div>}
                  <div ref={logsEndRef} />
                </div>
                {logs.length > 0 && (
                  <button className="btn ghost sm" style={{ marginTop: 8 }} onClick={() => setLogs([])}>
                    清空日志
                  </button>
                )}
              </>
            ) : sideTab === "flows" ? (
              <FlowsPanel />
            ) : (
              <BlocksPanel onInsert={insertBlock} hasFlow={!!current} />
            )}
          </div>

          {sideTab === "steps" && (
            <div className="side-foot">
              {showAddMenu && (
                <div className="add-menu">
                  {ADD_GROUPS.map((group) => (
                    <div key={group.title}>
                      <h4>{group.title}</h4>
                      <div className="add-grid">
                        {group.items.map((action) => {
                          const meta = ACTIONS[action];
                          const Icon = meta.icon;
                          return (
                            <button key={action} onClick={() => addStep(action)}>
                              <Icon size={15} />
                              {meta.label}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  ))}
                </div>
              )}
              <button className="btn" style={{ width: "100%" }} onClick={() => setShowAddMenu(!showAddMenu)}>
                <Plus size={15} />
                {showAddMenu ? "收起" : "添加步骤"}
              </button>
            </div>
          )}
        </aside>
          </>
        )}
      </div>

      {/* ======== 错误条 ======== */}
      {error && (
        <div className="error-strip">
          <AlertTriangle size={15} />
          <span>{error}</span>
          <button onClick={() => setError("")}>
            <X size={14} />
          </button>
        </div>
      )}

      {/* ======== 设置弹窗 ======== */}
      {showSettings && current && (
        <div className="modal-mask" onClick={() => setShowSettings(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h3>
              运行设置
              <button className="icon-btn" onClick={() => setShowSettings(false)}>
                <X size={16} />
              </button>
            </h3>
            <div className="modal-grid">
              <label className="field">
                <span>循环模式</span>
                <select
                  value={current.settings.loop_mode}
                  onChange={(e) => updateSettings((s) => (s.loop_mode = e.target.value as never))}
                >
                  <option value="once">执行一次</option>
                  <option value="count">指定次数</option>
                  <option value="seconds">指定秒数</option>
                  <option value="minutes">指定分钟</option>
                  <option value="hours">指定小时</option>
                  <option value="forever">持续运行</option>
                  <option value="list">循环列表（逐项）</option>
                </select>
              </label>
              {["count", "seconds", "minutes", "hours"].includes(current.settings.loop_mode) ? (
                <NumField label="循环参数" value={current.settings.loop_value} onChange={(v) => updateSettings((s) => (s.loop_value = v))} />
              ) : (
                <span />
              )}
              {current.settings.loop_mode === "list" && (
                <label className="field full">
                  <span>循环列表 · 一行一项 · 步骤里用 {"{{item}}"} 引用当前项、{"{{index}}"} 引用序号</span>
                  <textarea
                    value={current.settings.loop_list}
                    placeholder={"张三\n李四\n王五"}
                    onChange={(e) => updateSettings((s) => (s.loop_list = e.target.value))}
                  />
                </label>
              )}
              <NumField label="启动倒计时（秒）" value={current.settings.start_delay} onChange={(v) => updateSettings((s) => (s.start_delay = v))} />
              <NumField label="默认超时（秒）" value={current.settings.default_timeout} onChange={(v) => updateSettings((s) => (s.default_timeout = v))} />
              <hr className="divider" />
              <label className="switch-line full">
                <input
                  type="checkbox"
                  checked={current.settings.humanize}
                  onChange={(e) => updateSettings((s) => (s.humanize = e.target.checked))}
                />
                拟人化操作 —— 贝塞尔轨迹、随机节奏、落点随机化（推荐开启）
              </label>
              {!current.settings.humanize && (
                <>
                  <NumField label="检测间隔（秒）" step={0.01} value={current.settings.detect_interval} onChange={(v) => updateSettings((s) => (s.detect_interval = v))} />
                  <NumField label="移动耗时（秒）" step={0.01} value={current.settings.move_duration} onChange={(v) => updateSettings((s) => (s.move_duration = v))} />
                </>
              )}
              <NumField label="图像匹配相似度" step={0.01} value={current.settings.global_vision.confidence} onChange={(v) => updateSettings((s) => (s.global_vision.confidence = v))} />
              <label className="switch-line">
                <input
                  type="checkbox"
                  checked={current.settings.corner_failsafe}
                  onChange={(e) => updateSettings((s) => (s.corner_failsafe = e.target.checked))}
                />
                右上角急停
              </label>
              <label className="switch-line">
                <input
                  type="checkbox"
                  checked={current.settings.esc_failsafe}
                  onChange={(e) => updateSettings((s) => (s.esc_failsafe = e.target.checked))}
                />
                ESC 急停
              </label>
              <hr className="divider" />
              <button className="btn danger full" onClick={() => void removeCurrent()}>
                <Trash2 size={14} />
                删除此流程
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

/* ================= 步骤编辑器 ================= */

function StepEditor({
  step,
  templates,
  apps,
  selectionNorm,
  onChange,
  onRefreshApps
}: {
  step: Step;
  templates: TemplateAsset[];
  apps: AppInfo[];
  selectionNorm: number[] | null;
  onChange: (mutator: (s: Step) => void) => void;
  onRefreshApps: () => void;
}) {
  const param = PARAM_META[step.action];

  return (
    <div className="step-editor">
      <label className="field">
        <span>步骤名称</span>
        <input value={step.name} onChange={(e) => onChange((s) => (s.name = e.target.value))} />
      </label>

      {/* 切换应用 */}
      {step.action === "app" && (
        <label className="field">
          <span>应用名称</span>
          <div className="app-pick">
            <input
              list="running-apps"
              value={step.value}
              placeholder="如：Chrome / Notes"
              onChange={(e) => onChange((s) => (s.value = e.target.value))}
            />
            <button className="btn sm" onClick={onRefreshApps} title="刷新正在运行的应用列表" type="button">
              <RefreshCw size={13} />
            </button>
          </div>
          <datalist id="running-apps">
            {apps.map((a) => (
              <option key={a.pid} value={a.name}>
                {a.active ? "（当前前台）" : ""}
              </option>
            ))}
          </datalist>
        </label>
      )}

      {/* 条件开始 if_start */}
      {step.action === "if_start" && (() => {
        const kind = step.extra || "text";
        const meta = COND_KINDS.find((k) => k.value === kind) ?? COND_KINDS[0];
        return (
          <>
            <label className="field">
              <span>判断条件</span>
              <select value={kind} onChange={(e) => onChange((s) => (s.extra = e.target.value))}>
                {COND_KINDS.map((k) => (
                  <option key={k.value} value={k.value}>{k.label}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>{kind === "var" ? "变量表达式" : kind === "web" ? "CSS 选择器" : "文字内容"}</span>
              <input
                value={step.value}
                placeholder={meta.ph}
                onChange={(e) => onChange((s) => (s.value = e.target.value))}
              />
            </label>
            {kind !== "var" && (
              <label className="field">
                <span>最长等待秒数（等元素出现）</span>
                <input
                  type="number"
                  value={step.timeout ?? 5}
                  placeholder="5"
                  onChange={(e) => onChange((s) => (s.timeout = e.target.value === "" ? null : Number(e.target.value)))}
                />
              </label>
            )}
            <p className="hint">条件成立走「条件开始」到「否则」之间的步骤；不成立走「否则」到「条件结束」之间的步骤（没有「否则」就整段跳过）。</p>
          </>
        );
      })()}

      {/* 通用参数 */}
      {param && step.action !== "if_start" && (
        <label className="field">
          <span>{param.label}</span>
          <input value={step.value} placeholder={param.ph} onChange={(e) => onChange((s) => (s.value = e.target.value))} />
        </label>
      )}
      {step.action === "web_input" && (
        <label className="field">
          <span>输入内容</span>
          <input
            value={step.extra}
            placeholder="支持 {{item}} / {{index}}"
            onChange={(e) => onChange((s) => (s.extra = e.target.value))}
          />
        </label>
      )}
      {step.action === "log_chat" && (
        <label className="field">
          <span>角色（me=我发的，them=对方发的）</span>
          <input
            value={step.extra}
            placeholder="me"
            onChange={(e) => onChange((s) => (s.extra = e.target.value))}
          />
        </label>
      )}
      {(step.action === "triage_unread" || step.action === "read_chat" || step.action === "focus_input") && (
        <label className="field">
          <span>平台布局预设（空 = 默认；其他平台在自动回复配置 layouts 里标定）</span>
          <input
            value={step.extra}
            placeholder="如：自定义平台"
            onChange={(e) => onChange((s) => (s.extra = e.target.value))}
          />
        </label>
      )}

      {/* 视觉目标 */}
      {TARGET_ACTIONS.has(step.action) && (
        <>
          <label className="field">
            <span>定位方式</span>
            <select
              value={step.target.mode}
              onChange={(e) => onChange((s) => (s.target.mode = e.target.value as never))}
            >
              <option value="text">按钮文字（推荐）</option>
              <option value="image">图像模板</option>
              <option value="coordinate">固定坐标</option>
            </select>
          </label>

          {step.target.mode === "text" && (
            <>
              <div className="field-row">
                <label className="field">
                  <span>目标文字</span>
                  <input
                    value={step.target.text ?? ""}
                    placeholder="如：确定，支持 {{item}}"
                    onChange={(e) => onChange((s) => (s.target.text = e.target.value))}
                  />
                </label>
                <label className="field">
                  <span>匹配第几个（0 = 最优）</span>
                  <input
                    type="number"
                    min={0}
                    value={step.target.match_index ?? 0}
                    onChange={(e) => onChange((s) => (s.target.match_index = Math.max(0, Number(e.target.value))))}
                  />
                </label>
              </div>
              <label className="field">
                <span>图像兜底模板（OCR 找不到时启用）</span>
                <select
                  value={step.target.template_id ?? ""}
                  onChange={(e) => onChange((s) => (s.target.template_id = e.target.value || null))}
                >
                  <option value="">不使用</option>
                  {templates.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name} · {t.width}x{t.height}
                    </option>
                  ))}
                </select>
              </label>
            </>
          )}

          {step.target.mode === "image" && (
            <label className="field">
              <span>图像模板</span>
              <select
                value={step.target.template_id ?? ""}
                onChange={(e) => onChange((s) => (s.target.template_id = e.target.value || null))}
              >
                <option value="">选择模板</option>
                {templates.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name} · {t.width}x{t.height}
                  </option>
                ))}
              </select>
            </label>
          )}

          {step.target.mode === "coordinate" && (
            <div className="field-row-3">
              <label className="field">
                <span>坐标单位</span>
                <select
                  value={step.target.coordinate_space ?? "auto"}
                  onChange={(e) => onChange((s) => (s.target.coordinate_space = e.target.value as never))}
                >
                  <option value="auto">自动</option>
                  <option value="screenshot">截图像素</option>
                  <option value="pointer">鼠标坐标</option>
                </select>
              </label>
              <label className="field">
                <span>X</span>
                <input type="number" value={step.target.x ?? 0} onChange={(e) => onChange((s) => (s.target.x = Number(e.target.value)))} />
              </label>
              <label className="field">
                <span>Y</span>
                <input type="number" value={step.target.y ?? 0} onChange={(e) => onChange((s) => (s.target.y = Number(e.target.value)))} />
              </label>
            </div>
          )}

          <div className="field-row">
            <label className="field">
              <span>偏移 X</span>
              <input type="number" value={step.target.offset_x} onChange={(e) => onChange((s) => (s.target.offset_x = Number(e.target.value)))} />
            </label>
            <label className="field">
              <span>偏移 Y</span>
              <input type="number" value={step.target.offset_y} onChange={(e) => onChange((s) => (s.target.offset_y = Number(e.target.value)))} />
            </label>
          </div>
          {step.target.mode !== "coordinate" && (
            <label className="switch-line">
              <input
                type="checkbox"
                checked={step.target.position_fallback ?? true}
                onChange={(e) => onChange((s) => (s.target.position_fallback = e.target.checked))}
              />
              文字和图像都找不到时，点录制位置兜底
            </label>
          )}
        </>
      )}

      {/* 未读红点 */}
      {step.action === "click_unread" && (
        <>
          <div className="field-row-3">
            <label className="field">
              <span>第几个红点</span>
              <input
                type="number"
                min={0}
                value={step.target.match_index ?? 0}
                title="从上到下排序，0 = 最上面的"
                onChange={(e) => onChange((s) => (s.target.match_index = Math.max(0, Number(e.target.value))))}
              />
            </label>
            <label className="field">
              <span>偏移 X</span>
              <input type="number" value={step.target.offset_x} onChange={(e) => onChange((s) => (s.target.offset_x = Number(e.target.value)))} />
            </label>
            <label className="field">
              <span>偏移 Y</span>
              <input type="number" value={step.target.offset_y} onChange={(e) => onChange((s) => (s.target.offset_y = Number(e.target.value)))} />
            </label>
          </div>
          <label className="field">
            <span>搜索区域（推荐限定在会话列表，排除书签栏图标等干扰）</span>
            <div className="app-pick">
              <button
                className="btn sm"
                type="button"
                disabled={!selectionNorm}
                title={selectionNorm ? "把画布上框选的范围设为红点搜索区域" : "先在左侧截图上拖拽框选一个范围"}
                onClick={() => selectionNorm && onChange((s) => (s.target.region_norm = selectionNorm))}
              >
                用画布框选设为区域
              </button>
              {step.target.region_norm ? (
                <button className="btn ghost sm" type="button" onClick={() => onChange((s) => (s.target.region_norm = null))}>
                  已限定 ✓ 点击清除
                </button>
              ) : (
                <span className="tip-inline">未限定（全屏搜索）</span>
              )}
            </div>
          </label>
        </>
      )}

      {/* 循环开始 */}
      {step.action === "loop_start" && (
        <>
          <label className="field">
            <span>循环方式</span>
            <select
              value={step.loop_kind ?? "screen"}
              onChange={(e) => onChange((s) => (s.loop_kind = e.target.value as never))}
            >
              <option value="screen">屏幕采集数组（框选区域内的文字逐项循环）</option>
              <option value="list">手动列表（一行一项）</option>
              <option value="count">固定次数 for</option>
              <option value="while">条件循环 while（文字存在才继续）</option>
            </select>
          </label>

          {(step.loop_kind ?? "screen") === "screen" && (
            <>
              <label className="field">
                <span>采集区域（在画布上框选联系人列表等区域后点下方按钮）</span>
                <div className="app-pick">
                  <button
                    className="btn sm"
                    type="button"
                    disabled={!selectionNorm}
                    onClick={() => selectionNorm && onChange((s) => (s.target.region_norm = selectionNorm))}
                  >
                    用画布框选设为区域
                  </button>
                  {step.target.region_norm ? (
                    <button className="btn ghost sm" type="button" onClick={() => onChange((s) => (s.target.region_norm = null))}>
                      已设定 ✓ 点击清除
                    </button>
                  ) : (
                    <span className="tip-inline">未设定（全屏采集，强烈建议框选）</span>
                  )}
                </div>
              </label>
              <label className="field">
                <span>排除关键词（逗号分隔，过滤时间/消息预览等）</span>
                <input
                  value={step.extra}
                  placeholder="如：:, 昨天, [动画表情]"
                  onChange={(e) => onChange((s) => (s.extra = e.target.value))}
                />
              </label>
            </>
          )}
          {step.loop_kind === "list" && (
            <label className="field">
              <span>列表内容（一行一项）</span>
              <textarea
                value={step.value}
                placeholder={"张三\n李四\n王五"}
                onChange={(e) => onChange((s) => (s.value = e.target.value))}
              />
            </label>
          )}
          {step.loop_kind === "count" && (
            <label className="field">
              <span>循环次数</span>
              <input type="number" min={1} value={step.value} onChange={(e) => onChange((s) => (s.value = e.target.value))} />
            </label>
          )}
          {step.loop_kind === "while" && (
            <label className="field">
              <span>条件文字（屏幕上存在才继续；以 ! 开头 = 不存在才继续）</span>
              <input
                value={step.value}
                placeholder="如：加载中  或  !已全部处理"
                onChange={(e) => onChange((s) => (s.value = e.target.value))}
              />
            </label>
          )}
          <span className="tip-inline">循环体内用 {"{{item}}"} 引用当前项、{"{{index}}"} 引用序号；记得在后面加一个「循环结束」</span>
        </>
      )}

      {/* 循环结束 */}
      {step.action === "loop_end" && (
        <label className="field">
          <span>翻页滚动行数（仅对"屏幕采集"循环生效；0 = 不翻页，负数向下滚）</span>
          <input
            type="number"
            value={step.value || "0"}
            onChange={(e) => onChange((s) => (s.value = e.target.value))}
          />
          <span className="tip-inline">本页条目循环完后：滚动采集区域 → 重新识别 → 自动去重 → 有新条目就继续，没有就结束</span>
        </label>
      )}

      {/* 结果验证 */}
      {VERIFY_ACTIONS.has(step.action) && (
        <label className="field">
          <span>结果验证（可选）—— 动作完成后屏幕上应出现的文字，验证失败自动停</span>
          <input
            value={step.verify_text}
            placeholder="如：发送成功"
            onChange={(e) => onChange((s) => (s.verify_text = e.target.value))}
          />
        </label>
      )}

      {/* 高级 */}
      {!NO_ADVANCED.has(step.action) && (
        <div className="field-row-3">
          <label className="field">
            <span>超时（秒）</span>
            <input
              type="number"
              value={step.timeout ?? ""}
              placeholder="默认"
              onChange={(e) => onChange((s) => (s.timeout = e.target.value === "" ? null : Number(e.target.value)))}
            />
          </label>
          <label className="field">
            <span>失败跳过 N 步</span>
            <input type="number" value={step.fail_skip} onChange={(e) => onChange((s) => (s.fail_skip = Number(e.target.value)))} />
          </label>
          <label className="field">
            <span>重试次数</span>
            <input type="number" value={step.retry} onChange={(e) => onChange((s) => (s.retry = Number(e.target.value)))} />
          </label>
        </div>
      )}
    </div>
  );
}

/* ================= 小组件 ================= */

function NumField({
  label,
  value,
  step = 1,
  onChange
}: {
  label: string;
  value: number;
  step?: number;
  onChange: (value: number) => void;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      <input type="number" step={step} value={value} onChange={(e) => onChange(Number(e.target.value))} />
    </label>
  );
}
