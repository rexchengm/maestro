import { useEffect, useMemo, useState } from "react";
import { Play, Plus, Trash2, FileSearch, Boxes, Cpu, GitBranch, Code2, X } from "lucide-react";
import { api } from "./api";
import type { Block } from "./types";

const KIND_META: Record<string, { label: string; icon: typeof Boxes; color: string }> = {
  python: { label: "站点流程", icon: Cpu, color: "var(--node-block)" },
  flow: { label: "子流程", icon: GitBranch, color: "var(--node-start)" },
  extract: { label: "提取规则", icon: FileSearch, color: "var(--node-if)" },
  steps: { label: "步骤组", icon: Boxes, color: "var(--node-action)" }
};
const KIND_ORDER = ["python", "flow", "extract", "steps"];

function initParams(b: Block): Record<string, string> {
  const v: Record<string, string> = {};
  for (const p of b.params ?? []) v[p.name] = String(p.default ?? "");
  return v;
}

export function BlocksPanel({ onInsert, hasFlow }: {
  onInsert: (block: Block, params: Record<string, string>, out: string) => void;
  hasFlow: boolean;
}) {
  const [blocks, setBlocks] = useState<Block[]>([]);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<Block | null>(null);
  const [creating, setCreating] = useState(false);
  const [cname, setCname] = useState("");
  const [cpattern, setCpattern] = useState("");
  const [error, setError] = useState("");

  async function refresh() {
    try {
      const r = await api.blocksList();
      setBlocks(r.blocks);
    } catch (e) {
      setError(String(e));
    }
  }
  useEffect(() => {
    void refresh();
  }, []);

  const groups = useMemo(() => {
    const f = q.trim();
    const filtered = blocks.filter((b) => !f || b.name.includes(f) || (b.desc ?? "").includes(f));
    return KIND_ORDER.map((k) => ({ kind: k, items: filtered.filter((b) => b.kind === k) })).filter((g) => g.items.length);
  }, [blocks, q]);

  async function createExtract() {
    if (!cname.trim() || !cpattern.trim()) {
      setError("名字和正则都要填");
      return;
    }
    try {
      await api.blocksUpsert({
        name: cname.trim(),
        kind: "extract",
        desc: "提取规则",
        impl: { rule: { type: "regex", pattern: cpattern.trim() } }
      });
      setCname("");
      setCpattern("");
      setCreating(false);
      await refresh();
    } catch (e) {
      setError(String(e));
    }
  }

  return (
    <div className="store">
      <div className="store-head">
        <div>
          <h2>块库 · 应用商店</h2>
          <p>封装好的能力，一块一个 app。拖到「构建」画布当节点，或点开看实现。</p>
        </div>
        <div className="store-actions">
          <input className="store-search" placeholder="搜块…" value={q} onChange={(e) => setQ(e.target.value)} />
          <button className="btn primary sm" onClick={() => setCreating(true)}>
            <Plus size={14} /> 新建
          </button>
        </div>
      </div>
      {error && <div className="flow-error" style={{ margin: "0 0 10px" }}>{error}</div>}

      {groups.map((g) => {
        const Meta = KIND_META[g.kind] ?? KIND_META.steps;
        const Icon = Meta.icon;
        return (
          <section className="store-section" key={g.kind}>
            <div className="store-section-title">
              <Icon size={14} style={{ color: Meta.color }} /> {Meta.label}
              <span className="badge">{g.items.length}</span>
            </div>
            <div className="store-grid">
              {g.items.map((b) => (
                <button className="store-card" key={b.id} onClick={() => setOpen(b)}>
                  <div className="store-card-icon" style={{ background: Meta.color + "22", color: Meta.color }}>
                    <Icon size={20} />
                  </div>
                  <div className="store-card-body">
                    <div className="store-card-name">
                      {b.name}
                      {b.autonomy === "L1" && <span className="flow-badge l1">L1</span>}
                    </div>
                    <div className="store-card-desc">{b.desc || Meta.label}</div>
                  </div>
                </button>
              ))}
            </div>
          </section>
        );
      })}
      {!blocks.length && <div className="empty">块库为空。点「新建」，或让 Claude 用 MCP create_block 造。</div>}

      {open && <BlockDetail block={open} hasFlow={hasFlow} onInsert={onInsert} onClose={() => setOpen(null)} onDeleted={() => { setOpen(null); void refresh(); }} />}

      {creating && (
        <div className="modal-mask" onClick={() => setCreating(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()} style={{ width: 460 }}>
            <h3>新建提取块<button className="icon-btn" onClick={() => setCreating(false)}><X size={16} /></button></h3>
            <label className="field"><span>块名</span>
              <input value={cname} onChange={(e) => setCname(e.target.value)} placeholder="如 读阅读赞" /></label>
            <label className="field"><span>提取正则（命名组 ?P&lt;名&gt;）</span>
              <input value={cpattern} onChange={(e) => setCpattern(e.target.value)} placeholder="阅读\s*(?P<read>[\d.]+).*赞\s*(?P<like>\d+)" /></label>
            <div className="block-hint">更复杂的块（python / 步骤组）让 Claude 用 MCP 的 create_block 造。</div>
            <div className="flow-actions" style={{ marginTop: 10 }}>
              <button className="btn primary" onClick={createExtract}>创建</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function BlockDetail({ block, hasFlow, onInsert, onClose, onDeleted }: {
  block: Block;
  hasFlow: boolean;
  onInsert: (block: Block, params: Record<string, string>, out: string) => void;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const Meta = KIND_META[block.kind] ?? KIND_META.steps;
  const Icon = Meta.icon;
  const [params, setParams] = useState<Record<string, string>>(initParams(block));
  const [out, setOut] = useState("");
  const [src, setSrc] = useState<{ source: string; lang: string; file?: string } | null>(null);
  const [showCode, setShowCode] = useState(false);
  const [test, setTest] = useState("");
  const [err, setErr] = useState("");

  async function viewCode() {
    setShowCode(true);
    if (src) return;
    try {
      setSrc(await api.blockSource(block.id));
    } catch (e) {
      setErr(String(e));
    }
  }

  async function runTest() {
    setErr("");
    try {
      const r = await api.blocksTest(block.id, params);
      const res = r.result == null ? "" : JSON.stringify(r.result).slice(0, 300);
      setTest(`${r.status} · ${res}`);
    } catch (e) {
      setErr(String(e));
    }
  }

  async function del() {
    if (!window.confirm(`删除块「${block.name}」？`)) return;
    try {
      await api.blocksDelete(block.id);
      onDeleted();
    } catch (e) {
      setErr(String(e));
    }
  }

  return (
    <div className="modal-mask" onClick={onClose}>
      <div className="modal block-detail" onClick={(e) => e.stopPropagation()}>
        <h3>
          <span className="bd-title">
            <span className="store-card-icon sm" style={{ background: Meta.color + "22", color: Meta.color }}>
              <Icon size={16} />
            </span>
            {block.name}
            <span className="bd-kind">{Meta.label}</span>
          </span>
          <button className="icon-btn" onClick={onClose}><X size={16} /></button>
        </h3>
        {block.desc && <div className="flow-desc">{block.desc}</div>}

        {(block.params ?? []).map((p) => (
          <label className="field" key={p.name}>
            <span>{p.label}{p.required ? " *" : ""}</span>
            <input value={params[p.name] ?? ""} placeholder={p.placeholder}
              onChange={(e) => setParams((m) => ({ ...m, [p.name]: e.target.value }))} />
          </label>
        ))}
        <label className="field"><span>结果存入变量（可空）</span>
          <input value={out} placeholder="如 rows" onChange={(e) => setOut(e.target.value)} /></label>

        <div className="flow-actions" style={{ marginTop: 10 }}>
          <button className="btn primary sm" disabled={!hasFlow} onClick={() => onInsert(block, params, out)}>
            <Plus size={13} /> 插入流程
          </button>
          <button className="btn sm" onClick={runTest}><Play size={13} /> 测试</button>
          <button className="btn sm" onClick={viewCode}><Code2 size={13} /> 看实现</button>
          {block.source === "authored" && (
            <button className="btn danger sm" onClick={del}><Trash2 size={13} /></button>
          )}
        </div>
        {test && <div className="block-test-result" style={{ marginTop: 8 }}>{test}</div>}
        {err && <div className="flow-error" style={{ marginTop: 8 }}>{err}</div>}
        {showCode && (
          <div className="bd-code">
            {src?.file && <div className="bd-code-file">{src.file}{src.lang === "python" ? "" : ` · ${src.lang}`}</div>}
            <pre>{src ? src.source : "加载中…"}</pre>
          </div>
        )}
      </div>
    </div>
  );
}
