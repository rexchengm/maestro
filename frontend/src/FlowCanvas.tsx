import type { ReactElement } from "react";
import { ArrowDown, ArrowUp, Trash2, Plus, Repeat, GitBranch, Boxes } from "lucide-react";
import type { Step } from "./types";

type CNode =
  | { type: "leaf"; step: Step; index: number }
  | { type: "loop"; step: Step; index: number; children: CNode[] }
  | { type: "if"; step: Step; index: number; thenC: CNode[]; elseC: CNode[] | null };

function buildTree(steps: Step[]): CNode[] {
  const root: CNode[] = [];
  const stack: { kind: "loop" | "if"; node: CNode & { children?: CNode[]; thenC?: CNode[]; elseC?: CNode[] | null }; inElse?: boolean }[] = [];
  const push = (node: CNode) => {
    if (!stack.length) {
      root.push(node);
      return;
    }
    const top = stack[stack.length - 1];
    if (top.kind === "loop") (top.node as { children: CNode[] }).children.push(node);
    else {
      const ifn = top.node as { thenC: CNode[]; elseC: CNode[] | null };
      (top.inElse ? (ifn.elseC as CNode[]) : ifn.thenC).push(node);
    }
  };
  steps.forEach((step, index) => {
    if (step.action === "loop_start") {
      const node: CNode = { type: "loop", step, index, children: [] };
      push(node);
      stack.push({ kind: "loop", node });
    } else if (step.action === "loop_end") {
      if (stack.length && stack[stack.length - 1].kind === "loop") stack.pop();
    } else if (step.action === "if_start") {
      const node: CNode = { type: "if", step, index, thenC: [], elseC: null };
      push(node);
      stack.push({ kind: "if", node, inElse: false });
    } else if (step.action === "if_else") {
      const top = stack[stack.length - 1];
      if (top && top.kind === "if") {
        (top.node as { elseC: CNode[] | null }).elseC = [];
        top.inElse = true;
      }
    } else if (step.action === "if_end") {
      if (stack.length && stack[stack.length - 1].kind === "if") stack.pop();
    } else {
      push({ type: "leaf", step, index });
    }
  });
  return root;
}

export function FlowCanvas({
  steps,
  selectedStepId,
  activeStepId,
  summary,
  onSelect,
  onMove,
  onDelete,
  onAddBlock
}: {
  steps: Step[];
  selectedStepId: string;
  activeStepId?: string | null;
  summary: (s: Step) => string;
  onSelect: (id: string) => void;
  onMove: (from: number, to: number) => void;
  onDelete: (id: string) => void;
  onAddBlock: () => void;
}) {
  const tree = buildTree(steps);

  function card(step: Step, index: number) {
    const isBlock = step.action === "block";
    const cls = [
      "fc-node",
      isBlock ? "fc-block" : "",
      step.id === selectedStepId ? "sel" : "",
      step.id === activeStepId ? "running" : "",
      step.enabled ? "" : "disabled"
    ]
      .filter(Boolean)
      .join(" ");
    return (
      <div key={step.id} className={cls} onClick={() => onSelect(step.id)}>
        <div className="fc-node-main">
          <div className="fc-node-title">
            {isBlock ? "🧩 " : ""}
            {step.name}
          </div>
          <div className="fc-node-sub">{summary(step)}</div>
        </div>
        <div className="fc-node-ops" onClick={(e) => e.stopPropagation()}>
          <button title="上移" onClick={() => onMove(index, index - 1)}>
            <ArrowUp size={13} />
          </button>
          <button title="下移" onClick={() => onMove(index, index + 1)}>
            <ArrowDown size={13} />
          </button>
          <button title="删除" onClick={() => onDelete(step.id)}>
            <Trash2 size={13} />
          </button>
        </div>
      </div>
    );
  }

  function render(nodes: CNode[]): ReactElement[] {
    return nodes.map((n) => {
      if (n.type === "leaf") return card(n.step, n.index);
      if (n.type === "loop") {
        return (
          <div key={n.step.id} className="fc-container fc-loop">
            <div className={`fc-container-head ${n.step.id === selectedStepId ? "sel" : ""}`} onClick={() => onSelect(n.step.id)}>
              <Repeat size={13} /> 循环 <span className="fc-cap">{summary(n.step) || "循环"}</span>
            </div>
            <div className="fc-container-body">
              {n.children.length ? render(n.children) : <div className="fc-empty-slot">把块拖/插到这里 → 被循环</div>}
            </div>
          </div>
        );
      }
      return (
        <div key={n.step.id} className="fc-container fc-if">
          <div className={`fc-container-head ${n.step.id === selectedStepId ? "sel" : ""}`} onClick={() => onSelect(n.step.id)}>
            <GitBranch size={13} /> 如果 <span className="fc-cap">{summary(n.step)}</span>
          </div>
          <div className="fc-container-body">{render(n.thenC)}</div>
          {n.elseC && (
            <>
              <div className="fc-else">否则</div>
              <div className="fc-container-body">{render(n.elseC)}</div>
            </>
          )}
        </div>
      );
    });
  }

  return (
    <div className="flow-canvas">
      <div className="fc-toolbar">
        <span className="fc-count">{steps.length} 个节点</span>
        <button className="btn primary sm" onClick={onAddBlock}>
          <Boxes size={13} /> 从「块」面板插入
        </button>
      </div>
      <div className="fc-tree">
        {steps.length ? (
          render(tree)
        ) : (
          <div className="stage-empty">
            <h3>空流程画布</h3>
            <p style={{ color: "var(--muted)", fontSize: 12.5 }}>
              点上方「从『块』面板插入」选一个块当节点；或在右侧「步骤」里加原子动作。
              <br />
              循环/条件会渲染成可嵌套容器，把块放进去 = 被循环。
            </p>
            <button className="btn primary" onClick={onAddBlock}>
              <Plus size={14} /> 插入第一个块
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
