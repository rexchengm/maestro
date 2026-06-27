import { useEffect, useMemo, useState } from "react";
import { FileSearch, Boxes, Cpu, GitBranch, MessageSquare, MousePointer2 } from "lucide-react";
import { api } from "./api";
import { ATOMIC_NODES, ATOMIC_CATS, type AtomicDef } from "./nodeCatalog";
import type { Block } from "./types";

const CAT_ICON: Record<string, typeof Boxes> = { "对话自动化": MessageSquare, "原子动作": MousePointer2 };

const KIND_META: Record<string, { label: string; icon: typeof Boxes }> = {
  extract: { label: "提取规则", icon: FileSearch },
  steps: { label: "步骤组", icon: Boxes },
  python: { label: "站点流程", icon: Cpu },
  flow: { label: "子流程", icon: GitBranch }
};
const KIND_ORDER = ["python", "flow", "extract", "steps"];

/** 构建区右侧：可拖到无限画布当节点的块（应用商店式卡片）。 */
export function NodePalette() {
  const [blocks, setBlocks] = useState<Block[]>([]);
  const [q, setQ] = useState("");

  useEffect(() => {
    void api
      .blocksList()
      .then((r) => setBlocks(r.blocks))
      .catch(() => {});
  }, []);

  const groups = useMemo(() => {
    const f = q.trim();
    const filtered = blocks.filter((b) => !f || b.name.includes(f) || (b.desc ?? "").includes(f));
    return KIND_ORDER.map((k) => ({ kind: k, items: filtered.filter((b) => b.kind === k) })).filter(
      (g) => g.items.length
    );
  }, [blocks, q]);

  function onDragStart(e: React.DragEvent, b: Block) {
    const payload = {
      kind: "block",
      label: b.name,
      blockId: b.id,
      sub: b.desc ?? "",
      params: (b.params ?? []).reduce<Record<string, string>>((acc, p) => {
        acc[p.name] = String(p.default ?? "");
        return acc;
      }, {})
    };
    e.dataTransfer.setData("application/maestro-block", JSON.stringify(payload));
    e.dataTransfer.effectAllowed = "move";
  }

  function onDragAtomic(e: React.DragEvent, def: AtomicDef) {
    e.dataTransfer.setData(
      "application/maestro-block",
      JSON.stringify({ kind: "action", action: def.action, label: def.label })
    );
    e.dataTransfer.effectAllowed = "move";
  }

  const f = q.trim();
  const atomicGroups = ATOMIC_CATS.map((cat) => ({
    cat,
    items: ATOMIC_NODES.filter((n) => n.cat === cat && (!f || n.label.includes(f)))
  })).filter((g) => g.items.length);

  return (
    <aside className="node-palette">
      <div className="np-head">
        <span>块 · 拖到画布</span>
      </div>
      <input className="np-search" placeholder="搜块…" value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="np-scroll">
        {atomicGroups.map((g) => {
          const Icon = CAT_ICON[g.cat] ?? Boxes;
          return (
            <div className="np-group" key={g.cat}>
              <div className="np-group-title">
                <Icon size={12} /> {g.cat} <span className="badge">{g.items.length}</span>
              </div>
              {g.items.map((def) => (
                <div
                  className="np-card np-atomic"
                  key={def.action}
                  draggable
                  onDragStart={(e) => onDragAtomic(e, def)}
                  title={def.label}
                >
                  <span className="np-card-name">{def.label}</span>
                </div>
              ))}
            </div>
          );
        })}
        {groups.map((g) => {
          const Meta = KIND_META[g.kind] ?? KIND_META.steps;
          const Icon = Meta.icon;
          return (
            <div className="np-group" key={g.kind}>
              <div className="np-group-title">
                <Icon size={12} /> {Meta.label} <span className="badge">{g.items.length}</span>
              </div>
              {g.items.map((b) => (
                <div
                  key={b.id}
                  className="np-card"
                  draggable
                  onDragStart={(e) => onDragStart(e, b)}
                  title={b.desc}
                >
                  <span className="np-card-name">{b.name}</span>
                  {b.autonomy === "L1" && <span className="flow-badge l1">L1</span>}
                </div>
              ))}
            </div>
          );
        })}
        {!blocks.length && <div className="empty">块库为空。去「块库」造块，或让 Claude 用 MCP create_block。</div>}
      </div>
    </aside>
  );
}
