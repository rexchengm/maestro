import { useEffect, useMemo, useRef, useState } from "react";
import { Play, Square, Workflow, AlertTriangle, CheckCircle2, FileSpreadsheet } from "lucide-react";
import { api } from "./api";
import type { FlowDef, FlowLogEntry, FlowStatus } from "./types";

type Values = Record<string, string | number | boolean>;

function initValues(flow: FlowDef): Values {
  const v: Values = {};
  for (const p of flow.params) {
    v[p.name] = p.default ?? (p.type === "bool" ? false : p.type === "int" ? 0 : "");
  }
  return v;
}

function progressText(p?: Record<string, unknown> | null): string {
  if (!p) return "";
  const msg = String(p.msg ?? "");
  const rest = Object.entries(p)
    .filter(([k]) => k !== "msg")
    .map(([k, val]) => `${k}=${typeof val === "object" ? JSON.stringify(val) : val}`)
    .join("  ");
  return [msg, rest].filter(Boolean).join("  ·  ");
}

export function FlowsPanel() {
  const [flows, setFlows] = useState<FlowDef[]>([]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [valuesById, setValuesById] = useState<Record<string, Values>>({});
  const [status, setStatus] = useState<FlowStatus | null>(null);
  const [logs, setLogs] = useState<FlowLogEntry[]>([]);
  const [error, setError] = useState<string>("");
  const logsEndRef = useRef<HTMLDivElement | null>(null);

  const selected = useMemo(() => flows.find((f) => f.id === selectedId) ?? null, [flows, selectedId]);
  const running = status?.running ?? false;

  // 初次加载：拉 manifest + 当前运行态 + 已有日志
  useEffect(() => {
    void (async () => {
      try {
        const { flows: list } = await api.flowsList();
        setFlows(list);
        const init: Record<string, Values> = {};
        for (const f of list) init[f.id] = initValues(f);
        setValuesById(init);
        const st = await api.flowsStatus();
        setStatus(st);
        if (st.flow_id) setSelectedId(st.flow_id);
        else if (list.length) setSelectedId(list[0].id);
        setLogs(await api.flowsLogs(0));
      } catch (err) {
        setError(String(err));
      }
    })();
  }, []);

  // 运行中轮询 status + 增量 logs
  useEffect(() => {
    if (!running) return;
    const id = window.setInterval(() => {
      void (async () => {
        try {
          setStatus(await api.flowsStatus());
          const since = logs[logs.length - 1]?.seq ?? 0;
          const next = await api.flowsLogs(since);
          if (next.length) setLogs((cur) => [...cur, ...next].slice(-500));
        } catch {
          /* 后端重启容忍 */
        }
      })();
    }, 800);
    return () => window.clearInterval(id);
  }, [running, logs]);

  useEffect(() => {
    logsEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [logs]);

  function setValue(name: string, val: string | number | boolean) {
    setValuesById((m) => ({ ...m, [selectedId]: { ...(m[selectedId] ?? {}), [name]: val } }));
  }

  async function runFlow() {
    if (!selected) return;
    setError("");
    if (selected.autonomy === "L1") {
      if (!window.confirm(`「${selected.label}」会有外发动作（L1）。运行中请勿碰鼠标键盘。确认开始？`)) return;
    }
    try {
      setLogs([]);
      await api.flowsRun(selected.id, valuesById[selected.id] ?? {});
      setStatus(await api.flowsStatus());
    } catch (err) {
      setError(String(err));
    }
  }

  async function stopFlow() {
    try {
      await api.flowsStop();
      setStatus(await api.flowsStatus());
    } catch (err) {
      setError(String(err));
    }
  }

  const values = valuesById[selectedId] ?? {};
  const result = status?.result ?? null;
  const showResult = !running && result && status?.flow_id === selectedId;

  return (
    <div className="flows-panel">
      <div className="flows-list">
        {flows.map((f) => (
          <button
            key={f.id}
            className={f.id === selectedId ? "flow-item active" : "flow-item"}
            onClick={() => setSelectedId(f.id)}
            disabled={running}
            title={f.desc}
          >
            <span className="flow-item-label">{f.label}</span>
            {f.autonomy === "L1" && <span className="flow-badge l1">L1</span>}
          </button>
        ))}
        {!flows.length && <div className="empty">没有可用流程（manifest 为空）。</div>}
      </div>

      {selected && (
        <div className="flow-detail">
          <div className="flow-desc">{selected.desc}</div>
          {selected.prep && (
            <div className="flow-prep">
              <AlertTriangle size={12} /> 跑前先：{selected.prep}
            </div>
          )}

          <div className="flow-form">
            {selected.params.map((p) => (
              <label className="field" key={p.name}>
                <span>
                  {p.label}
                  {p.required ? " *" : ""}
                </span>
                {p.type === "bool" ? (
                  <input
                    type="checkbox"
                    checked={Boolean(values[p.name])}
                    disabled={running}
                    onChange={(e) => setValue(p.name, e.target.checked)}
                  />
                ) : p.type === "int" ? (
                  <input
                    type="number"
                    value={Number(values[p.name] ?? 0)}
                    min={p.min}
                    max={p.max}
                    disabled={running}
                    onChange={(e) => setValue(p.name, Number(e.target.value))}
                  />
                ) : (
                  <input
                    type="text"
                    value={String(values[p.name] ?? "")}
                    placeholder={p.placeholder}
                    disabled={running}
                    onChange={(e) => setValue(p.name, e.target.value)}
                  />
                )}
              </label>
            ))}
          </div>

          <div className="flow-actions">
            {running ? (
              <button className="btn danger" onClick={stopFlow}>
                <Square size={14} /> 停止
              </button>
            ) : (
              <button className="btn primary" onClick={runFlow}>
                <Play size={14} /> 运行
              </button>
            )}
          </div>

          {running && (
            <div className="flow-running">
              <Workflow size={12} className="spin" /> 运行中 · 请勿碰鼠标键盘
            </div>
          )}
          {status?.last_progress && (
            <div className="flow-progress">{progressText(status.last_progress)}</div>
          )}
          {error && (
            <div className="flow-error">
              <AlertTriangle size={12} /> {error}
            </div>
          )}
          {showResult && (
            <div className="flow-result">
              <CheckCircle2 size={13} />
              {typeof (result as any).csv === "string" ? (
                <span>
                  <FileSpreadsheet size={12} /> 产出 {(result as any).rows} 条 →{" "}
                  <code>{(result as any).csv}</code>
                </span>
              ) : (
                <code>{JSON.stringify(result)}</code>
              )}
            </div>
          )}
        </div>
      )}

      <div className="log-list flows-log">
        {logs.map((entry) => (
          <div key={entry.seq} className={`log-line ${entry.level}`}>
            <time>{entry.ts.split("T").pop()}</time>
            <span>{entry.message}</span>
          </div>
        ))}
        {!logs.length && <div className="empty">还没有运行日志。选个流程点「运行」。</div>}
        <div ref={logsEndRef} />
      </div>
    </div>
  );
}
