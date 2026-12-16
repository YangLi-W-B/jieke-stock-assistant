import React, { useCallback, useMemo, useState } from "react";
import {
  Background,
  Controls,
  MiniMap,
  ReactFlow,
  addEdge,
  type Connection,
  type Edge,
  type Node,
  type NodeTypes,
  type OnEdgesChange,
  type OnNodesChange,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useUiStore } from "../../shared/store/useUiStore";
import type {
  NodeExecutionState,
  WorkflowEdgeData,
  WorkflowGraph,
  WorkflowNodeData,
  WorkflowNodeType,
} from "../../shared/types/domain";
import { WorkflowNodeCard, type CustomFlowNodeData } from "./WorkflowNodeCard";

interface Props {
  graph: WorkflowGraph;
  selectedNodeId: string | null;
  nodeStates: Record<string, NodeExecutionState>;
  onSelectNode: (nodeId: string | null) => void;
  onGraphChange: (next: WorkflowGraph) => void;
}

const PALETTE: Array<{ type: WorkflowNodeType; label: string; defaultConfig: Record<string, unknown> }> = [
  { type: "trigger", label: "触发器", defaultConfig: { trigger_mode: "manual" } },
  { type: "data_fetch", label: "数据获取", defaultConfig: { datasets: ["market_overview"] } },
  { type: "screener", label: "策略选股", defaultConfig: { strategy_id: "preset_vol_breakout_20d" } },
  {
    type: "agent",
    label: "智能体",
    defaultConfig: { agent_id: "chief_editor", debate_rounds: 0, prompt_template: "请结合上游事实快照完成分析并标注证伪线。", use_shared_snapshot: true },
  },
  { type: "condition", label: "条件分支", defaultConfig: { expression: "True" } },
  { type: "transform", label: "数据变换", defaultConfig: { mode: "template", template: "" } },
  { type: "output_notify", label: "输出推送", defaultConfig: { title_template: "AI 投研报告", archive_report: true, notify_external: false } },
];

const nodeTypes: NodeTypes = {
  researchNode: WorkflowNodeCard,
};

export const WorkflowCanvas: React.FC<Props> = ({
  graph,
  selectedNodeId,
  nodeStates,
  onSelectNode,
  onGraphChange,
}) => {
  const theme = useUiStore((s) => s.theme);
  const [selectedEdgeIds, setSelectedEdgeIds] = useState<Set<string>>(() => new Set());

  const rfNodes = useMemo<Node<CustomFlowNodeData>[]>(
    () =>
      graph.nodes.map((n) => ({
        id: n.id,
        type: "researchNode",
        position: { x: n.position?.x ?? 0, y: n.position?.y ?? 0 },
        selected: n.id === selectedNodeId,
        data: {
          nodeType: n.type,
          label: n.label,
          config: n.config ?? {},
          execStatus: nodeStates[n.id]?.status ?? "IDLE",
          durationMs: nodeStates[n.id]?.duration_ms,
        },
      })),
    [graph.nodes, selectedNodeId, nodeStates],
  );

  const rfEdges = useMemo<Edge[]>(
    () =>
      graph.edges.map((e) => ({
        id: e.id,
        source: e.source,
        target: e.target,
        sourceHandle: e.source_handle ?? undefined,
        selected: selectedEdgeIds.has(e.id),
        label: e.label || (e.source_handle === "true" ? "满足" : e.source_handle === "false" ? "不满足" : undefined),
        animated: nodeStates[e.source]?.status === "RUNNING",
        style: {
          stroke: e.source_handle === "true" ? "#34b588" : e.source_handle === "false" ? "#df5a66" : "#6c93f4",
          strokeWidth: selectedEdgeIds.has(e.id) ? 2.6 : 1.8,
        },
      })),
    [graph.edges, nodeStates, selectedEdgeIds],
  );

  const handleNodesChange: OnNodesChange<Node<CustomFlowNodeData>> = useCallback(
    (changes) => {
      const list = changes.toArray();
      const hasMutation = list.some(
        (c) => c.type === "position" || c.type === "remove" || c.type === "add" || c.type === "replace",
      );
      if (!hasMutation) return;
      const nextRf = changes.applyTo(rfNodes);
      const posMap = new Map<string, { x: number; y: number }>(
        nextRf.map((n) => [n.id, { x: n.position.x, y: n.position.y }]),
      );
      const keptIds = new Set(nextRf.map((n) => n.id));
      const nextNodes: WorkflowNodeData[] = graph.nodes
        .filter((n) => keptIds.has(n.id))
        .map((n) => ({
          ...n,
          position: posMap.get(n.id) ?? n.position,
        }));
      const nextEdges = graph.edges.filter((e) => keptIds.has(e.source) && keptIds.has(e.target));
      onGraphChange({ nodes: nextNodes, edges: nextEdges });
    },
    [rfNodes, graph, onGraphChange],
  );

  const handleEdgesChange: OnEdgesChange<Edge> = useCallback(
    (changes) => {
      const list = changes.toArray();
      const selectChanges = list.filter((c) => c.type === "select");
      if (selectChanges.length > 0) {
        setSelectedEdgeIds((prev) => {
          const next = new Set(prev);
          for (const sc of selectChanges) {
            if (sc.type === "select") {
              if (sc.selected) next.add(sc.id);
              else next.delete(sc.id);
            }
          }
          return next;
        });
      }
      const hasMutation = list.some((c) => c.type === "remove" || c.type === "add" || c.type === "replace");
      if (!hasMutation) return;
      const nextRf = changes.applyTo(rfEdges);
      const keptEdgeIds = new Set(nextRf.map((e) => e.id));
      setSelectedEdgeIds((prev) => new Set([...prev].filter((id) => keptEdgeIds.has(id))));
      const nextEdges: WorkflowEdgeData[] = nextRf.map((e) => ({
        id: e.id,
        source: e.source,
        target: e.target,
        source_handle: e.sourceHandle ?? null,
        label: typeof e.label === "string" ? e.label : "",
      }));
      onGraphChange({ ...graph, edges: nextEdges });
    },
    [rfEdges, graph, onGraphChange],
  );

  const handleConnect = useCallback(
    (conn: Connection) => {
      if (!conn.source || !conn.target) return;
      const nextRf = addEdge(
        { ...conn, id: `e_${conn.source}_${conn.target}_${Date.now().toString(36)}` },
        rfEdges,
      );
      const nextEdges: WorkflowEdgeData[] = nextRf.map((e) => ({
        id: e.id,
        source: e.source,
        target: e.target,
        source_handle: e.sourceHandle ?? null,
        label: typeof e.label === "string" ? e.label : "",
      }));
      onGraphChange({ ...graph, edges: nextEdges });
    },
    [rfEdges, graph, onGraphChange],
  );

  const handleAddNode = (item: (typeof PALETTE)[number]) => {
    const idx = graph.nodes.length;
    const id = `${item.type}_${Date.now().toString(36).slice(-4)}`;
    const newNode: WorkflowNodeData = {
      id,
      type: item.type,
      label: item.label,
      position: { x: 80 + (idx % 4) * 230, y: 70 + Math.floor(idx / 4) * 140 },
      config: { ...item.defaultConfig },
    };
    onGraphChange({ ...graph, nodes: [...graph.nodes, newNode] });
    onSelectNode(id);
  };

  return (
    <div className="t-card overflow-hidden flex flex-col">
      <div className="px-3 py-2 t-hl-b flex flex-wrap items-center gap-1.5 text-xs">
        <span className="t-muted mr-1">节点工具箱：</span>
        {PALETTE.map((item) => (
          <button
            key={item.type}
            type="button"
            onClick={() => handleAddNode(item)}
            className="t-btn-soft px-2 py-1 text-[11px]"
          >
            + {item.label}
          </button>
        ))}
      </div>

      <div className="w-full h-[500px]" style={{ background: "var(--t-bg)" }}>
        <ReactFlow
          nodes={rfNodes}
          edges={rfEdges}
          nodeTypes={nodeTypes}
          forceColorMode={theme === "paper" ? "light" : "dark"}
          onNodesChange={handleNodesChange}
          onEdgesChange={handleEdgesChange}
          onConnect={handleConnect}
          onNodeClick={(_e, n) => onSelectNode(n.id)}
          onPaneClick={() => {
            onSelectNode(null);
            setSelectedEdgeIds(new Set());
          }}
          fitView
        >
          <Background gap={18} size={1} color="rgba(148,163,184,0.18)" />
          <Controls />
          <MiniMap pannable zoomable style={{ background: "var(--t-surface)" }} />
        </ReactFlow>
      </div>
    </div>
  );
};
