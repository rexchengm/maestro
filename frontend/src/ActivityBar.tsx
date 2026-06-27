import { Workflow, Boxes, Play, Sparkles, Settings, Disc3, Camera } from "lucide-react";

export type Workspace = "build" | "record" | "capture" | "blocks" | "run" | "ai" | "reply" | "settings";

const ITEMS: { key: Workspace; label: string; icon: typeof Boxes }[] = [
  { key: "build", label: "构建", icon: Workflow },
  { key: "record", label: "录制", icon: Disc3 },
  { key: "capture", label: "截图", icon: Camera },
  { key: "blocks", label: "块库", icon: Boxes },
  { key: "run", label: "运行", icon: Play },
  { key: "ai", label: "AI", icon: Sparkles },
  { key: "settings", label: "设置", icon: Settings }
];

export function ActivityBar({
  active,
  onChange,
  running
}: {
  active: Workspace;
  onChange: (w: Workspace) => void;
  running?: boolean;
}) {
  return (
    <nav className="activity-bar">
      <div className="ab-brand" title="Maestro">
        <Workflow size={20} />
      </div>
      {ITEMS.map((it) => {
        const Icon = it.icon;
        return (
          <button
            key={it.key}
            className={it.key === active ? "ab-item active" : "ab-item"}
            onClick={() => onChange(it.key)}
            title={it.label}
          >
            <Icon size={20} />
            <span>{it.label}</span>
            {it.key === "run" && running && <span className="ab-dot" />}
          </button>
        );
      })}
    </nav>
  );
}
