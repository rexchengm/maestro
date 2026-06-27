import { useEffect, useState } from "react";
import { ShieldCheck, ShieldAlert, RefreshCw, Sparkles, ExternalLink } from "lucide-react";
import { api } from "./api";

type Health = { ok: boolean; screen_recording: boolean; accessibility: boolean; mac_notes: string[] };
type AiCfg = { configured: boolean; key_hint: string; model: string; vision: boolean };

function PermCard({ ok, label, pane, steps }: { ok: boolean; label: string; pane: string; steps: string }) {
  return (
    <div className={ok ? "perm-card ok" : "perm-card bad"}>
      <div className="perm-card-top">
        {ok ? <ShieldCheck size={18} /> : <ShieldAlert size={18} />}
        <span className="perm-card-name">{label}</span>
        <span className="perm-card-status">{ok ? "已授予" : "未授予"}</span>
      </div>
      {!ok && (
        <div className="perm-card-guide">
          系统设置 → 隐私与安全性 → <b>{pane}</b> → {steps} → <b>重启后端</b>
        </div>
      )}
    </div>
  );
}

export function SettingsWorkspace() {
  const [health, setHealth] = useState<Health | null>(null);
  const [ai, setAi] = useState<AiCfg | null>(null);
  const [aiKey, setAiKey] = useState("");
  const [aiModel, setAiModel] = useState("");
  const [aiVision, setAiVision] = useState(false);
  const [msg, setMsg] = useState("");

  async function loadHealth() {
    try {
      setHealth(await api.health());
    } catch {
      /* ignore */
    }
  }
  async function loadAi() {
    try {
      const c = await api.aiConfig();
      setAi(c);
      setAiModel(c.model);
      setAiVision(c.vision);
    } catch {
      /* ignore */
    }
  }
  useEffect(() => {
    void loadHealth();
    void loadAi();
  }, []);

  async function saveAi() {
    try {
      await api.aiSetConfig(aiKey || null, aiModel || null, aiVision);
      setAiKey("");
      setMsg("AI 配置已保存");
      await loadAi();
    } catch (e) {
      setMsg(String(e));
    }
  }

  return (
    <div className="settings-ws">
      <div className="store-head">
        <div>
          <h2>设置</h2>
          <p>权限、AI、运行环境。权限是纯视觉自动化的命脉——没授予就驱动不了屏幕。</p>
        </div>
      </div>

      <section className="settings-section">
        <h3>权限</h3>
        <div className="perm-cards">
          <PermCard ok={!!health?.screen_recording} label="屏幕录制" pane="屏幕录制" steps="勾选启动后端的终端" />
          <PermCard ok={!!health?.accessibility} label="辅助功能" pane="辅助功能" steps="勾选启动后端的终端" />
        </div>
        {health?.mac_notes?.map((n, i) => (
          <div key={i} className="settings-note">{n}</div>
        ))}
        <div className="flow-actions" style={{ marginTop: 10 }}>
          <button className="btn sm" onClick={() => void loadHealth()}>
            <RefreshCw size={13} /> 重新检测
          </button>
        </div>
      </section>

      <section className="settings-section">
        <h3>
          <Sparkles size={15} style={{ verticalAlign: "-2px", marginRight: 5, color: "var(--accent)" }} />
          AI（通义千问）
        </h3>
        <p className="settings-sub">
          当前：{ai?.configured ? <>模型 <b>{ai.model}</b> · 密钥 {ai.key_hint} · {ai.vision ? "视觉模型" : "非视觉"}</> : "未配置"}
        </p>
        <div className="field-row">
          <label className="field"><span>API Key（DashScope，sk- 开头；留空=不改）</span>
            <input type="password" value={aiKey} placeholder="sk-..." onChange={(e) => setAiKey(e.target.value)} /></label>
          <label className="field"><span>模型名</span>
            <input value={aiModel} placeholder="qwen3.7-plus / qwen-vl-max-latest" onChange={(e) => setAiModel(e.target.value)} /></label>
        </div>
        <label className="switch-line" style={{ marginTop: 8 }}>
          <input type="checkbox" checked={aiVision} onChange={(e) => setAiVision(e.target.checked)} />
          这是视觉（看图）模型 —— 给 AI 发带编号截图、点输入框需要它
        </label>
        <div className="flow-actions" style={{ marginTop: 10 }}>
          <button className="btn primary sm" onClick={() => void saveAi()}>保存 AI 配置</button>
          {msg && <span className="ge-msg">{msg}</span>}
        </div>
      </section>

      <section className="settings-section">
        <h3>关于</h3>
        <p className="settings-sub">
          Maestro · 纯视觉屏幕自动化 + 节点图执行。后端 <code>127.0.0.1:8000</code> / 前端 <code>5173</code>。
          急停：鼠标甩屏幕右上角或按 ESC。
        </p>
        <a className="settings-link" href="http://127.0.0.1:8000/docs" target="_blank" rel="noreferrer">
          后端 API 文档 <ExternalLink size={12} />
        </a>
      </section>
    </div>
  );
}
