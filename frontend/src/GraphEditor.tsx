import { useCallback, useEffect, useRef, useState } from "react";
import ReactFlow, {
  ReactFlowProvider,
  useNodesState,
  useEdgesState,
  addEdge,
  useReactFlow,
  Background,
  Controls,
  MiniMap,
  Handle,
  Position,
  MarkerType,
  Panel
} from "reactflow";
import type { Connection, Edge, Node, NodeProps } from "reactflow";
import "reactflow/dist/style.css";
import { Save, Play, Square, Maximize2, GitBranch, CircleDot, CircleStop, X, Trash2 } from "lucide-react";
import { api } from "./api";
import { ATOMIC_BY_ACTION } from "./nodeCatalog";
import type { ActionType, Graph, GraphNode, GraphNodeType, Step } from "./types";

/* ====================== 自定义方块节点 ====================== */
type NodeData = {
  kind: GraphNodeType;
  label: string;
  sub?: string;
  blockId?: string;
  params?: Record<string, string>;
  out?: string;
  condKind?: "text" | "not_text" | "web" | "var";
  cond?: string;
  step?: Step | null;
  // action 节点（原子动作 / 对话节点）：动作类型 + 文字参数
  action?: ActionType;
  value?: string;
  extra?: string;
};

const KIND_META: Record<GraphNodeType, { color: string; glyph: string }> = {
  start: { color: "var(--node-start)", glyph: "▶" },
  action: { color: "var(--node-action)", glyph: "⬚" },
  block: { color: "var(--node-block)", glyph: "🧩" },
  if: { color: "var(--node-if)", glyph: "❓" },
  end: { color: "var(--node-end)", glyph: "■" }
};

function SquareNode({ data, selected }: NodeProps<NodeData>) {
  const meta = KIND_META[data.kind] ?? KIND_META.action;
  return (
    <div
      className={`gnode gnode-${data.kind} ${selected ? "sel" : ""}`}
      style={{ borderLeftColor: meta.color }}
    >
      {data.kind !== "start" && <Handle type="target" position={Position.Top} />}
      <div className="gnode-title">
        <span style={{ color: meta.color }}>{meta.glyph}</span>
        <span className="gnode-name">{data.label}</span>
      </div>
      {data.sub && <div className="gnode-sub">{data.sub}</div>}
      {data.out && <div className="gnode-out">→ {`{{${data.out}}}`}</div>}
      {data.kind === "if" ? (
        <>
          <Handle type="source" position={Position.Bottom} id="true" style={{ left: "28%" }} />
          <Handle type="source" position={Position.Bottom} id="false" style={{ left: "72%" }} />
          <span className="gnode-branch t">是</span>
          <span className="gnode-branch f">否</span>
        </>
      ) : data.kind !== "end" ? (
        <Handle type="source" position={Position.Bottom} />
      ) : null}
    </div>
  );
}

const nodeTypes = { square: SquareNode };
const defaultEdgeOptions = {
  type: "smoothstep",
  markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 }
};

/* ====================== 图 <-> React Flow 互转 ====================== */
function subOf(n: GraphNode): string {
  if (n.type === "block") {
    const ps = Object.entries(n.params ?? {})
      .filter(([, v]) => v)
      .map(([k, v]) => `${k}=${v}`)
      .join(" ");
    return ps;
  }
  if (n.type === "if") return `${n.cond_kind ?? "text"}：${n.cond ?? ""}`;
  if (n.type === "action") return n.step?.value || n.step?.action || "";
  return "";
}

function graphToFlow(g: Graph): { nodes: Node<NodeData>[]; edges: Edge[] } {
  const nodes: Node<NodeData>[] = (g.nodes ?? []).map((n) => ({
    id: n.id,
    type: "square",
    position: n.position ?? { x: 0, y: 0 },
    data: {
      kind: n.type,
      label: n.label || n.type,
      sub: subOf(n),
      blockId: n.block_id ?? undefined,
      params: n.params,
      out: n.out,
      condKind: n.cond_kind ?? undefined,
      cond: n.cond ?? undefined,
      step: n.step ?? undefined,
      action: n.step?.action,
      value: n.step?.value,
      extra: n.step?.extra
    }
  }));
  const edges: Edge[] = (g.edges ?? []).map((e) => ({
    id: e.id,
    source: e.source,
    target: e.target,
    sourceHandle: e.branch ?? undefined,
    label: e.branch === "true" ? "是" : e.branch === "false" ? "否" : undefined,
    ...defaultEdgeOptions
  }));
  return { nodes, edges };
}

function flowToGraph(meta: { id: string; name: string }, nodes: Node<NodeData>[], edges: Edge[]): Partial<Graph> {
  return {
    id: meta.id,
    name: meta.name,
    nodes: nodes.map((n) => ({
      id: n.id,
      type: n.data.kind,
      position: { x: Math.round(n.position.x), y: Math.round(n.position.y) },
      label: n.data.label,
      block_id: n.data.blockId ?? null,
      params: n.data.params ?? {},
      out: n.data.out ?? "",
      cond_kind: n.data.condKind,
      cond: n.data.cond,
      step:
        n.data.kind === "action" && n.data.action
          ? ({ action: n.data.action, value: n.data.value ?? "", extra: n.data.extra ?? "", name: n.data.label } as Step)
          : n.data.step ?? null
    })),
    edges: edges.map((e) => ({
      id: e.id,
      source: e.source,
      target: e.target,
      branch: (e.sourceHandle as "true" | "false" | undefined) ?? null
    }))
  };
}

let _seq = 1;
const nid = () => `n${Date.now().toString(36)}_${_seq++}`;

/* ====================== 编辑器 ====================== */
function GraphEditorInner({ graphId, onGraphSaved }: { graphId?: string; onGraphSaved?: () => void }) {
  const [nodes, setNodes, onNodesChange] = useNodesState<NodeData>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState([]);
  const [name, setName] = useState("新建图");
  const [gid, setGid] = useState(graphId ?? "");
  const [running, setRunning] = useState(false);
  const [msg, setMsg] = useState("");
  const [selNode, setSelNode] = useState<string>("");
  const wrapper = useRef<HTMLDivElement | null>(null);
  const rf = useReactFlow();

  useEffect(() => {
    if (!graphId) return;
    void (async () => {
      try {
        const g = await api.graphGet(graphId);
        const { nodes: ns, edges: es } = graphToFlow(g);
        setNodes(ns);
        setEdges(es);
        setName(g.name);
        setGid(g.id);
      } catch (e) {
        setMsg(String(e));
      }
    })();
  }, [graphId, setNodes, setEdges]);

  const onConnect = useCallback(
    (c: Connection) => setEdges((eds) => addEdge({ ...c, ...defaultEdgeOptions, label: c.sourceHandle === "true" ? "是" : c.sourceHandle === "false" ? "否" : undefined }, eds)),
    [setEdges]
  );

  function addNode(data: NodeData, position: { x: number; y: number }) {
    const id = nid();
    setNodes((ns) => ns.concat({ id, type: "square", position, data }));
    setSelNode(id);
  }

  function patchNode(id: string, patch: Partial<NodeData>) {
    setNodes((ns) =>
      ns.map((n) => {
        if (n.id !== id) return n;
        const data = { ...n.data, ...patch };
        // 块节点：参数变了同步更新副标题
        if (data.kind === "block") {
          data.sub = Object.entries(data.params ?? {}).filter(([, v]) => v).map(([k, v]) => `${k}=${v}`).join(" ");
        } else if (data.kind === "if") {
          data.sub = `${data.condKind ?? "text"}：${data.cond ?? ""}`;
        } else if (data.kind === "action") {
          data.sub = data.value || data.action || "";
        }
        return { ...n, data };
      })
    );
  }

  function delNode(id: string) {
    setNodes((ns) => ns.filter((n) => n.id !== id));
    setEdges((es) => es.filter((e) => e.source !== id && e.target !== id));
    setSelNode("");
  }

  const onDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      const raw = e.dataTransfer.getData("application/maestro-block");
      if (!raw || !wrapper.current) return;
      let item: { kind: GraphNodeType; label: string; blockId?: string; sub?: string; params?: Record<string, string>; action?: ActionType };
      try {
        item = JSON.parse(raw);
      } catch {
        return;
      }
      const b = wrapper.current.getBoundingClientRect();
      const position = rf.project({ x: e.clientX - b.left, y: e.clientY - b.top });
      if (item.kind === "action") {
        addNode({ kind: "action", label: item.label, action: item.action, value: "", extra: "" }, position);
      } else {
        addNode(
          { kind: item.kind, label: item.label, blockId: item.blockId, sub: item.sub, params: item.params ?? {} },
          position
        );
      }
    },
    [rf]
  );

  function addControl(kind: GraphNodeType) {
    const center = wrapper.current
      ? rf.project({ x: wrapper.current.clientWidth / 2 - 90, y: 120 })
      : { x: 80, y: 80 };
    if (kind === "if") {
      const cond = window.prompt("条件文字（屏幕上出现该文字走「是」分支）", "立即沟通");
      addNode({ kind: "if", label: "如果出现", condKind: "text", cond: cond ?? "" }, center);
    } else if (kind === "start") {
      addNode({ kind: "start", label: "开始" }, center);
    } else if (kind === "end") {
      addNode({ kind: "end", label: "结束" }, center);
    }
  }

  async function save(): Promise<string | null> {
    try {
      const g = flowToGraph({ id: gid, name }, nodes, edges);
      const saved = await api.graphsSave(g);
      setGid(saved.id);
      setMsg("已保存");
      onGraphSaved?.();
      return saved.id;
    } catch (e) {
      setMsg(String(e));
      return null;
    }
  }

  async function run() {
    const id = await save();
    if (!id) return;
    try {
      await api.graphRun(id);
      setRunning(true);
      setMsg("运行中…");
    } catch (e) {
      setMsg(String(e));
    }
  }

  async function stop() {
    try {
      await api.stop();
    } catch {
      /* ignore */
    }
  }

  // 运行时轮询：高亮当前节点
  useEffect(() => {
    if (!running) return;
    const t = window.setInterval(() => {
      void (async () => {
        try {
          const st = await api.status();
          const active = (st as { active_node_id?: string }).active_node_id ?? null;
          setNodes((ns) => ns.map((n) => ({ ...n, className: n.id === active ? "running" : undefined })));
          if (!st.running) {
            setRunning(false);
            setNodes((ns) => ns.map((n) => ({ ...n, className: undefined })));
            setMsg("运行结束");
          }
        } catch {
          /* ignore */
        }
      })();
    }, 700);
    return () => window.clearInterval(t);
  }, [running, setNodes]);

  return (
    <div className="graph-editor" ref={wrapper} onDrop={onDrop} onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = "move"; }}>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        defaultEdgeOptions={defaultEdgeOptions}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onConnect={onConnect}
        onNodeClick={(_e, n) => setSelNode(n.id)}
        onPaneClick={() => setSelNode("")}
        fitView
        proOptions={{ hideAttribution: true }}
        deleteKeyCode={["Backspace", "Delete"]}
      >
        <Background gap={18} color="#e6e5e1" />
        <Controls />
        <MiniMap pannable zoomable style={{ background: "#f7f6f3" }} maskColor="rgba(55,53,47,0.08)" />
        <Panel position="top-left" className="ge-toolbar">
          <input className="ge-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="图名称" />
          <button className="btn sm" onClick={() => addControl("start")} title="开始节点"><CircleDot size={13} /> 开始</button>
          <button className="btn sm" onClick={() => addControl("if")} title="条件分支"><GitBranch size={13} /> 条件</button>
          <button className="btn sm" onClick={() => addControl("end")} title="结束节点"><CircleStop size={13} /> 结束</button>
          <button className="btn sm" onClick={() => rf.fitView({ duration: 300 })} title="适应"><Maximize2 size={13} /></button>
          <span className="ge-spacer" />
          <button className="btn sm" onClick={() => void save()}><Save size={13} /> 保存</button>
          {running ? (
            <button className="btn danger sm" onClick={() => void stop()}><Square size={12} /> 停止</button>
          ) : (
            <button className="btn primary sm" onClick={() => void run()}><Play size={13} /> 运行</button>
          )}
          {msg && <span className="ge-msg">{msg}</span>}
        </Panel>
        {(() => {
          const sel = nodes.find((n) => n.id === selNode);
          if (!sel) return null;
          const d = sel.data;
          return (
            <Panel position="top-right" className="node-inspector">
              <div className="ni-head">
                <span>{KIND_META[d.kind]?.glyph} 节点检查器</span>
                <button className="icon-btn" onClick={() => setSelNode("")}><X size={14} /></button>
              </div>
              <label className="field"><span>名称</span>
                <input value={d.label} onChange={(e) => patchNode(sel.id, { label: e.target.value })} /></label>
              {d.kind === "block" && Object.keys(d.params ?? {}).length > 0 && (
                <div className="ni-params">
                  <div className="ni-label">参数</div>
                  {Object.entries(d.params ?? {}).map(([k, v]) => (
                    <label className="field" key={k}><span>{k}</span>
                      <input value={v} onChange={(e) => patchNode(sel.id, { params: { ...d.params, [k]: e.target.value } })} /></label>
                  ))}
                </div>
              )}
              {d.kind === "action" && d.action &&
                (ATOMIC_BY_ACTION[d.action]?.fields ?? []).map((f) => (
                  <label className="field" key={f.key}>
                    <span>{f.label}</span>
                    <input
                      value={(f.key === "value" ? d.value : d.extra) ?? ""}
                      placeholder={f.ph}
                      onChange={(e) => patchNode(sel.id, f.key === "value" ? { value: e.target.value } : { extra: e.target.value })}
                    />
                  </label>
                ))}
              {d.kind === "block" && (
                <label className="field"><span>结果存入变量（可空）</span>
                  <input value={d.out ?? ""} placeholder="如 rows，后续节点用 {{rows}}" onChange={(e) => patchNode(sel.id, { out: e.target.value })} /></label>
              )}
              {d.kind === "if" && (
                <>
                  <label className="field"><span>判断类型</span>
                    <select value={d.condKind ?? "text"} onChange={(e) => patchNode(sel.id, { condKind: e.target.value as NodeData["condKind"] })}>
                      <option value="text">屏幕出现文字 → 是</option>
                      <option value="not_text">屏幕不出现文字 → 是</option>
                      <option value="var">变量表达式</option>
                    </select></label>
                  <label className="field"><span>条件</span>
                    <input value={d.cond ?? ""} placeholder="如 立即沟通 / {{n}}>=3" onChange={(e) => patchNode(sel.id, { cond: e.target.value })} /></label>
                </>
              )}
              <button className="btn danger sm" style={{ marginTop: 10, width: "100%" }} onClick={() => delNode(sel.id)}>
                <Trash2 size={13} /> 删除节点
              </button>
            </Panel>
          );
        })()}
        {!nodes.length && (
          <Panel position="top-center" className="ge-empty">
            从右侧「块」拖一个进来当节点，或点上方「开始 / 条件」<br />
            连线 = 执行顺序；条件节点有「是 / 否」两个出口
          </Panel>
        )}
      </ReactFlow>
    </div>
  );
}

export function GraphEditor(props: { graphId?: string; onGraphSaved?: () => void }) {
  return (
    <ReactFlowProvider>
      <GraphEditorInner {...props} />
    </ReactFlowProvider>
  );
}
