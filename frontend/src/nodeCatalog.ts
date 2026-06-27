import type { ActionType } from "./types";

/** 可拖进图画布的「原子节点」目录。被 NodePalette(拖源)和节点检查器(编辑字段)共用。
 * 聚焦**文字可配**的动作(对话自动化 + 简单动作）——点击类要视觉目标，在「录制/截图」台建后当流程块拉进来。 */
export type NodeField = { key: "value" | "extra"; label: string; ph?: string };
export type AtomicDef = { action: ActionType; label: string; cat: string; fields?: NodeField[] };

export const ATOMIC_NODES: AtomicDef[] = [
  // —— 对话自动化（自动回复就是把这几个连起来）——
  { action: "triage_unread", label: "分诊未读", cat: "对话自动化", fields: [{ key: "extra", label: "白名单（逗号分隔，可空）", ph: "空=用自动回复配置；命中后设 {{联系人}}" }] },
  { action: "read_chat", label: "读会话入记忆", cat: "对话自动化", fields: [{ key: "value", label: "联系人（可空）", ph: "空=用 {{联系人}}；设 {{对方消息}}" }] },
  { action: "ai_reply", label: "AI 生成回复", cat: "对话自动化", fields: [{ key: "value", label: "人设/语气（可空）", ph: "结果存入 {{回复内容}}" }] },
  { action: "focus_input", label: "点聊天输入框", cat: "对话自动化", fields: [{ key: "value", label: "应用名（可空）", ph: "空=当前前台" }] },
  { action: "log_chat", label: "记入对话库", cat: "对话自动化", fields: [{ key: "value", label: "消息内容", ph: "如 {{回复内容}}" }] },
  // —— 原子动作（文字可配）——
  { action: "app", label: "切换应用", cat: "原子动作", fields: [{ key: "value", label: "应用名", ph: "Google Chrome / Notes" }] },
  { action: "input", label: "输入文字", cat: "原子动作", fields: [{ key: "value", label: "内容", ph: "支持 {{变量}}" }] },
  { action: "hotkey", label: "快捷键", cat: "原子动作", fields: [{ key: "value", label: "组合键", ph: "cmd+s / enter" }] },
  { action: "wait", label: "等待", cat: "原子动作", fields: [{ key: "value", label: "秒数", ph: "1.5" }] },
  { action: "scroll", label: "滚动", cat: "原子动作", fields: [{ key: "value", label: "行数", ph: "正数向上，负数向下" }] },
  { action: "alert", label: "系统提醒", cat: "原子动作", fields: [{ key: "value", label: "内容" }] },
  { action: "stop", label: "停止流程", cat: "原子动作" }
];

export const ATOMIC_BY_ACTION: Record<string, AtomicDef> = Object.fromEntries(
  ATOMIC_NODES.map((n) => [n.action, n])
);

export const ATOMIC_CATS = ["对话自动化", "原子动作"];
