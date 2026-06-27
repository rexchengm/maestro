import { useMemo } from "react";
import ReactFlow, { Background, Controls, MiniMap } from "reactflow";
import type { Node, Edge } from "reactflow";
import "reactflow/dist/style.css";
import type { Step } from "./types";

/**
 * 无限画布(可行性验证 spike)：把流程的步骤渲染成 React Flow 节点图。
 * 方块节点 + 连线 + 平移缩放 + 小地图。本 spike 用顺序连线(线性布局)证明可行；
 * 真·自由连线图执行(选项 B)在此之上扩展。
 */
export function GraphCanvas({
  steps,
  summary,
  onSelect
}: {
  steps: Step[];
  summary: (s: Step) => string;
  onSelect?: (id: string) => void;
}) {
  const { nodes, edges } = useMemo(() => {
    const ns: Node[] = steps.map((s, i) => ({
      id: s.id,
      position: { x: 60, y: i * 96 },
      data: { label: (s.action === "block" ? "🧩 " : "") + s.name },
      style: {
        width: 200,
        borderRadius: 10,
        border: s.action === "block" ? "1px solid #34d399" : "1px solid #2a3340",
        background: "#1a202a",
        color: "#e9ecf1",
        fontSize: 12,
        padding: 8
      }
    }));
    const es: Edge[] = [];
    for (let i = 0; i < steps.length - 1; i++) {
      es.push({ id: `e${i}`, source: steps[i].id, target: steps[i + 1].id, animated: false });
    }
    return { nodes: ns, edges: es };
  }, [steps, summary]);

  return (
    <div style={{ width: "100%", height: "100%", minHeight: 360 }}>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        fitView
        onNodeClick={(_e, n) => onSelect?.(n.id)}
        proOptions={{ hideAttribution: true }}
      >
        <Background gap={18} color="#222a33" />
        <Controls />
        <MiniMap pannable zoomable style={{ background: "#14181f" }} />
      </ReactFlow>
    </div>
  );
}
