import React from "react";
import { Handle, Position, type NodeProps } from "@xyflow/react";
import {
  Bell,
  Bot,
  CheckCircle2,
  Database,
  Filter,
  GitBranch,
  Loader2,
  Play,
  SkipForward,
  Sliders,
  XCircle,
} from "lucide-react";
import type { NodeExecStatus, WorkflowNodeType } from "../../shared/types/domain";

export interface CustomFlowNodeData extends Record<string, unknown> {
  nodeType: WorkflowNodeType;
  label: string;
  config: Record<string, unknown>;
  execStatus?: NodeExecStatus;
  durationMs?: number;
}

const NODE_META: Record<WorkflowNodeType, { title: string; color: string; Icon: React.FC<{ className?: string }> }> = {
  trigger: { title: "触发器", color: "#6c93f4", Icon: Play },
  data_fetch: { title: "数据获取", color: "#38bdf8", Icon: Database },
  screener: { title: "策略选股", color: "#a78bfa", Icon: Filter },
  agent: { title: "智能体", color: "#df5a66", Icon: Bot },
  condition: { title: "条件分支", color: "#d99b43", Icon: GitBranch },
  transform: { title: "数据变换", color: "#94a3b8", Icon: Sliders },
  output_notify: { title: "输出推送", color: "#34b588", Icon: Bell },
};

export const WorkflowNodeCard: React.FC<NodeProps> = ({ data, selected }) => {
  const d = data as CustomFlowNodeData;
  const meta = NODE_META[d.nodeType] ?? NODE_META.transform;
  const Icon = meta.Icon;
  const status = d.execStatus ?? "IDLE";
  const debateRounds = d.nodeType === "agent" ? Number(d.config?.debate_rounds ?? 0) : 0;

  const borderColor =
    status === "RUNNING"
      ? "var(--t-accent)"
      : status === "FAILED"
        ? "var(--t-up)"
        : status === "COMPLETED"
          ? "var(--t-down)"
          : selected
            ? "var(--t-accent)"
            : "var(--t-border-strong)";

  return (
    <div
      className="rounded-lg px-3 py-2 min-w-[175px] max-w-[225px] text-xs transition-all"
      style={{
        background: "var(--t-surface)",
        borderTop: `1.5px solid ${borderColor}`,
        borderRight: `1.5px solid ${borderColor}`,
        borderBottom: `1.5px solid ${borderColor}`,
        borderLeft: `4px solid ${meta.color}`,
        boxShadow: selected || status === "RUNNING" ? "0 0 0 2px var(--t-accent-soft)" : "var(--t-shadow)",
        opacity: status === "SKIPPED" ? 0.55 : 1,
      }}
    >
      {d.nodeType !== "trigger" && (
        <Handle
          type="target"
          position={Position.Left}
          style={{ width: 9, height: 9, background: meta.color, border: "2px solid var(--t-surface)" }}
        />
      )}

      <div className="flex items-center justify-between gap-1.5">
        <div className="flex items-center gap-1.5 min-w-0">
          <Icon className="w-3.5 h-3.5 shrink-0" />
          <span className="text-[10px] t-muted truncate">{meta.title}</span>
        </div>
        {status === "RUNNING" && <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" style={{ color: "var(--t-accent)" }} />}
        {status === "COMPLETED" && <CheckCircle2 className="w-3.5 h-3.5 t-down shrink-0" />}
        {status === "SKIPPED" && <SkipForward className="w-3.5 h-3.5 t-muted shrink-0" />}
        {status === "FAILED" && <XCircle className="w-3.5 h-3.5 t-up shrink-0" />}
      </div>

      <div className="font-semibold t-strong truncate mt-1">{d.label}</div>

      <div className="mt-1 flex flex-wrap items-center gap-1 text-[10px]">
        {debateRounds > 0 && (
          <span className="t-badge-warn px-1.5 py-0.5 rounded">多空辩论 {debateRounds} 轮</span>
        )}
        {status === "SKIPPED" && <span className="t-subtle px-1 py-0.5 rounded t-muted">已跳过</span>}
        {status === "COMPLETED" && typeof d.durationMs === "number" && d.durationMs > 0 && (
          <span className="t-muted mono">{(d.durationMs / 1000).toFixed(1)}s</span>
        )}
      </div>

      {d.nodeType === "condition" ? (
        <>
          <Handle
            type="source"
            id="true"
            position={Position.Right}
            style={{ top: "34%", width: 9, height: 9, background: "#34b588", border: "2px solid var(--t-surface)" }}
          />
          <Handle
            type="source"
            id="false"
            position={Position.Right}
            style={{ top: "70%", width: 9, height: 9, background: "#df5a66", border: "2px solid var(--t-surface)" }}
          />
        </>
      ) : (
        d.nodeType !== "output_notify" && (
          <Handle
            type="source"
            position={Position.Right}
            style={{ width: 9, height: 9, background: meta.color, border: "2px solid var(--t-surface)" }}
          />
        )
      )}
    </div>
  );
};
