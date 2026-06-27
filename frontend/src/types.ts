export type ActionType =
  | "app"
  | "click"
  | "double_click"
  | "right_click"
  | "hover"
  | "click_unread"
  | "input"
  | "wait"
  | "wait_text"
  | "scroll"
  | "hotkey"
  | "screenshot"
  | "drag"
  | "alert"
  | "sound"
  | "stop"
  | "loop_start"
  | "loop_end"
  | "if_start"
  | "if_else"
  | "if_end"
  | "loop_break"
  | "web_goto"
  | "web_click"
  | "web_input"
  | "web_wait"
  | "triage_unread"
  | "read_chat"
  | "ai_reply"
  | "focus_input"
  | "log_chat"
  | "block";

export type LoopKind = "screen" | "list" | "count" | "while";

export type LoopMode = "once" | "count" | "seconds" | "minutes" | "hours" | "forever" | "list";
export type TargetMode = "text" | "image" | "coordinate" | "none";
export type CoordinateSpace = "auto" | "screenshot" | "pointer";

export type Region = {
  x: number;
  y: number;
  width: number;
  height: number;
};

export type Point = {
  x: number;
  y: number;
};

export type Target = {
  mode: TargetMode;
  text?: string | null;
  match_index?: number;
  recorded_center_norm?: number[] | null;
  recorded_box_norm?: number[] | null;
  recorded_scale?: number | null;
  position_fallback?: boolean;
  region_norm?: number[] | null;
  template_id?: string | null;
  x?: number | null;
  y?: number | null;
  offset_x: number;
  offset_y: number;
  coordinate_space: CoordinateSpace;
};

export type VisionOptions = {
  confidence: number;
  grayscale: boolean;
  scale_min: number;
  scale_max: number;
  scale_step: number;
  region?: Region | null;
};

export type AutomationSettings = {
  loop_mode: LoopMode;
  loop_value: number;
  playback_speed: number;
  default_timeout: number;
  humanize: boolean;
  start_delay: number;
  loop_list: string;
  detect_interval: number;
  move_duration: number;
  click_hold: number;
  settle_delay: number;
  dodge_enabled: boolean;
  dodge_point_one: Point;
  dodge_point_two: Point;
  double_dodge: boolean;
  corner_failsafe: boolean;
  esc_failsafe: boolean;
  global_region?: Region | null;
  global_vision: VisionOptions;
};

export type Step = {
  id: string;
  name: string;
  action: ActionType;
  enabled: boolean;
  target: Target;
  value: string;
  retry: number;
  timeout?: number | null;
  fail_skip: number;
  vision?: VisionOptions | null;
  verify_text: string;
  extra: string;
  loop_kind?: LoopKind;
  // block 动作专用：调用块的参数 + 结果写入的变量名（其它动作不用，纯加法）
  params?: Record<string, string>;
  out?: string;
};

// 封装块（/api/blocks）
export type Block = {
  id: string;
  name: string;
  kind: "steps" | "extract" | "python" | "flow";
  desc?: string;
  params?: FlowParam[];
  autonomy?: "safe" | "L1";
  impl?: Record<string, unknown>;
  source?: "authored" | "flows" | "profiles";
};

export type Profile = {
  id: string;
  name: string;
  notes: string;
  settings: AutomationSettings;
  steps: Step[];
  created_at: string;
  updated_at: string;
};

export type TemplateAsset = {
  id: string;
  name: string;
  filename: string;
  width: number;
  height: number;
  created_at: string;
};

export type OcrText = {
  text: string;
  confidence: number;
  box: number[]; // [x, y, w, h] in screenshot pixels
};

export type ScreenshotResponse = {
  image: string;
  width: number;
  height: number;
  saved_path: string;
  scale: number;
  texts: OcrText[];
  front_app?: string | null;
};

export type AppInfo = {
  name: string;
  bundle_id: string;
  active: boolean;
  pid: number;
};

export type RunnerStatus = {
  running: boolean;
  active_profile_id?: string | null;
  active_step_id?: string | null;
  loop_index: number;
  stop_requested: boolean;
  message: string;
};

export type LogEntry = {
  seq: number;
  ts: string;
  level: "info" | "warn" | "error" | "success";
  message: string;
};

export type TestMatchResponse = {
  found: boolean;
  x?: number | null;
  y?: number | null;
  score?: number | null;
  scale?: number | null;
  message: string;
};

export type WebsiteTestRequest = {
  query: string;
  browser: string;
  click_result: boolean;
  click_x?: number | null;
  click_y?: number | null;
  wait_after_open: number;
  wait_after_search: number;
};

export type WebsiteTestResponse = {
  ok: boolean;
  message: string;
  actions: string[];
};

// ---- 站点流程（flows/ 客户层，经 /api/flows 跑）----
export type FlowParam = {
  name: string;
  label: string;
  type: "string" | "int" | "bool";
  required?: boolean;
  default?: string | number | boolean;
  placeholder?: string;
  min?: number;
  max?: number;
};

export type FlowDef = {
  id: string;
  site: string;
  verb: string;
  label: string;
  desc?: string;
  autonomy?: "safe" | "L1";
  prep?: string;
  params: FlowParam[];
  result?: { kind: string };
};

export type FlowProgress = { msg?: string; [k: string]: unknown };

export type FlowStatus = {
  running: boolean;
  flow_id?: string | null;
  run_id?: string | null;
  started_at?: number | null;
  last_progress?: FlowProgress | null;
  result?: Record<string, unknown> | null;
  error?: { msg?: string } | null;
  returncode?: number | null;
};

export type FlowLogEntry = {
  seq: number;
  ts: string;
  level: "info" | "warn" | "error" | "success";
  message: string;
  progress?: FlowProgress;
};

// ---- 图执行模型（节点图，/api/graphs）----
export type GraphNodeType = "start" | "action" | "block" | "if" | "end";

export type GraphNode = {
  id: string;
  type: GraphNodeType;
  position: { x: number; y: number };
  label: string;
  step?: Step | null;
  block_id?: string | null;
  params?: Record<string, string>;
  out?: string;
  cond_kind?: "text" | "not_text" | "web" | "var";
  cond?: string;
};

export type GraphEdge = {
  id: string;
  source: string;
  target: string;
  branch?: "true" | "false" | null;
  label?: string;
};

export type Graph = {
  id: string;
  name: string;
  notes?: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
  created_at?: string;
  updated_at?: string;
};
