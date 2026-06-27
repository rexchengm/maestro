import type {
  AppInfo,
  Block,
  FlowDef,
  FlowLogEntry,
  FlowStatus,
  Graph,
  LogEntry,
  Profile,
  Region,
  RunnerStatus,
  ScreenshotResponse,
  Step,
  TemplateAsset,
  Target,
  TestMatchResponse,
  VisionOptions,
  WebsiteTestRequest,
  WebsiteTestResponse
} from "./types";

const BASE = "";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {})
    }
  });
  if (!response.ok) {
    const body = await response.text();
    throw new Error(body || response.statusText);
  }
  return (await response.json()) as T;
}

export const api = {
  health: () =>
    request<{ ok: boolean; screen_recording: boolean; accessibility: boolean; mac_notes: string[] }>("/api/health"),
  apps: () => request<AppInfo[]>("/api/apps"),
  profiles: () => request<Profile[]>("/api/profiles"),
  saveProfile: (profile: Profile) =>
    request<Profile>(`/api/profiles/${profile.id}`, {
      method: "PUT",
      body: JSON.stringify(profile)
    }),
  createProfile: (profile: Profile) =>
    request<Profile>("/api/profiles", {
      method: "POST",
      body: JSON.stringify(profile)
    }),
  deleteProfile: (id: string) => request<{ deleted: boolean }>(`/api/profiles/${id}`, { method: "DELETE" }),
  templates: () => request<TemplateAsset[]>("/api/templates"),
  screenshot: (region?: Region | null, ocr = true, delay = 0) =>
    request<ScreenshotResponse>("/api/screenshot", {
      method: "POST",
      body: JSON.stringify({ region: region ?? null, ocr, delay })
    }),
  recordAdvance: (steps: Step[], settings: unknown, captureDelay = 0.8) =>
    request<{ statuses: string[]; screenshot: ScreenshotResponse }>("/api/record/advance", {
      method: "POST",
      body: JSON.stringify({ steps, settings, capture_delay: captureDelay })
    }),
  webTabs: () => request<{ ok: boolean; error?: string; tabs: { title: string; url: string }[] }>("/api/web/tabs"),
  recordPending: (since: number) =>
    request<{ seq: number; screenshot: ScreenshotResponse | null }>(`/api/record/pending?since=${since}`),
  visionElements: (delay: number, regionNorm: number[] | null) =>
    request<{
      count: number;
      elements: { mark: number; kind: string; text: string; box: number[] }[];
      image: string;
      width: number;
      height: number;
      scale: number;
      front_app?: string | null;
    }>("/api/vision/elements", {
      method: "POST",
      body: JSON.stringify({ delay, region_norm: regionNorm })
    }),
  visionBadges: (delay: number, regionNorm: number[] | null) =>
    request<{
      count: number;
      badges: number[][];
      image: string;
      width: number;
      height: number;
      scale: number;
      front_app?: string | null;
    }>("/api/vision/badges", {
      method: "POST",
      body: JSON.stringify({ delay, region_norm: regionNorm })
    }),
  visionCollect: (delay: number, regionNorm: number[] | null, exclude: string) =>
    request<{
      count: number;
      items: { text: string; box: number[] }[];
      image: string;
      width: number;
      height: number;
      scale: number;
    }>("/api/vision/collect", {
      method: "POST",
      body: JSON.stringify({ delay, region_norm: regionNorm, exclude })
    }),
  floatbarStatus: () => request<{ running: boolean }>("/api/floatbar"),
  floatbarStart: () => request<{ running: boolean }>("/api/floatbar/start", { method: "POST" }),
  floatbarStop: () => request<{ running: boolean }>("/api/floatbar/stop", { method: "POST" }),
  browserStatus: () =>
    request<{ running: boolean; cdp_ready: boolean; port: number; tabs: { title: string; url: string }[] }>("/api/browser/status"),
  browserLaunch: (url = "") =>
    request<{ running: boolean; cdp_ready: boolean; tabs: { title: string; url: string }[] }>("/api/browser/launch", {
      method: "POST",
      body: JSON.stringify({ url })
    }),
  browserStop: () => request<{ running: boolean }>("/api/browser/stop", { method: "POST" }),
  aiConfig: () => request<{ configured: boolean; key_hint: string; model: string; vision: boolean }>("/api/ai/config"),
  aiSetConfig: (apiKey: string | null, model: string | null, vision: boolean | null) =>
    request<{ configured: boolean; key_hint: string; model: string; vision: boolean }>("/api/ai/config", {
      method: "POST",
      body: JSON.stringify({ api_key: apiKey, model, vision })
    }),
  aiPlan: (task: string, delay: number) =>
    request<{ steps: Step[] }>("/api/ai/plan", {
      method: "POST",
      body: JSON.stringify({ task, delay })
    }),
  aiRun: (goal: string, settings: unknown, maxSteps = 25, mode: "auto" | "skills" | "react" = "auto") =>
    request<{ status: string }>("/api/ai/run", {
      method: "POST",
      body: JSON.stringify({ goal, settings, max_steps: maxSteps, mode })
    }),
  aiSkills: () =>
    request<{ skills: { id: string; name: string; params: string[]; step_count: number }[] }>("/api/ai/skills"),
  aiStop: () => request<{ status: string }>("/api/ai/stop", { method: "POST" }),
  aiStatus: () => request<{ running: boolean }>("/api/ai/status"),
  captureTemplate: (name: string, region: Region, sourcePath?: string) =>
    request<TemplateAsset>("/api/templates/capture", {
      method: "POST",
      body: JSON.stringify({ name, region, source_path: sourcePath ?? null })
    }),
  testMatch: (target: Target, vision: VisionOptions, delay = 0) =>
    request<TestMatchResponse>("/api/vision/test", {
      method: "POST",
      body: JSON.stringify({ target, vision, delay })
    }),
  run: (profileId: string, variables?: Record<string, string>) =>
    request<{ status: string }>("/api/run", {
      method: "POST",
      body: JSON.stringify({ profile_id: profileId, variables: variables ?? {} })
    }),
  stop: () => request<{ status: string }>("/api/stop", { method: "POST" }),
  status: () => request<RunnerStatus>("/api/status"),
  logs: (since: number) => request<LogEntry[]>(`/api/logs?since=${since}`),
  startRecorder: () => request<{ status: string }>("/api/recorder/start", { method: "POST" }),
  stopRecorder: () => request<{ status: string; steps: Step[]; events?: number }>("/api/recorder/stop", { method: "POST" }),
  googleSearchDemo: (payload: WebsiteTestRequest) =>
    request<WebsiteTestResponse>("/api/demos/google-search", {
      method: "POST",
      body: JSON.stringify(payload)
    }),
  // ---- 站点流程（flows/）----
  flowsList: () => request<{ flows: FlowDef[] }>("/api/flows"),
  flowsRun: (flowId: string, params: Record<string, unknown>) =>
    request<{ status: string; run_id: string }>("/api/flows/run", {
      method: "POST",
      body: JSON.stringify({ flow_id: flowId, params })
    }),
  flowsStop: () => request<{ status: string }>("/api/flows/stop", { method: "POST" }),
  flowsStatus: () => request<FlowStatus>("/api/flows/status"),
  flowsLogs: (since: number) => request<FlowLogEntry[]>(`/api/flows/logs?since=${since}`),
  // ---- 封装块（blocks）----
  blocksList: () => request<{ blocks: Block[] }>("/api/blocks"),
  blocksUpsert: (block: Record<string, unknown>) =>
    request<Block>("/api/blocks", { method: "POST", body: JSON.stringify(block) }),
  blocksDelete: (id: string) =>
    request<{ deleted: boolean }>(`/api/blocks/${id}`, { method: "DELETE" }),
  blocksTest: (blockId: string, params: Record<string, unknown>) =>
    request<{ status: string; result: unknown }>("/api/blocks/test", {
      method: "POST",
      body: JSON.stringify({ block_id: blockId, params })
    }),
  blockSource: (id: string) =>
    request<{ kind: string; lang: string; source: string; verb?: string; file?: string }>(
      `/api/blocks/${id}/source`
    ),
  // ---- 图（graphs）----
  graphsList: async (): Promise<Graph[]> => {
    const r = await request<Graph[] | { graphs: Graph[] }>("/api/graphs");
    return Array.isArray(r) ? r : r.graphs;
  },
  graphGet: (id: string) => request<Graph>(`/api/graphs/${id}`),
  graphsSave: (graph: Partial<Graph>) =>
    request<Graph>("/api/graphs", { method: "POST", body: JSON.stringify(graph) }),
  graphsDelete: (id: string) =>
    request<{ deleted: boolean }>(`/api/graphs/${id}`, { method: "DELETE" }),
  graphRun: (id: string) =>
    request<{ status: string }>(`/api/graphs/${id}/run`, { method: "POST" })
};
