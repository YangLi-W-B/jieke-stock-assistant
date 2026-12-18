import React, { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, Play, Plus, Save, Square, Trash2, Workflow } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { wsClient } from "../../shared/api/wsClient";
import { useUiStore } from "../../shared/store/useUiStore";
import type {
  AgentProfile,
  NodeExecStatus,
  NodeExecutionState,
  StrategyRecord,
  WorkflowGraph,
  WorkflowNodeData,
  WorkflowRecord,
  WorkflowRunRecord,
} from "../../shared/types/domain";
import { NodeConfigInspector } from "./NodeConfigInspector";
import { WorkflowCanvas } from "./WorkflowCanvas";
import { WorkflowRunTraceDrawer } from "./WorkflowRunTraceDrawer";

const EMPTY_GRAPH: WorkflowGraph = {
  nodes: [
    { id: "trigger_1", type: "trigger", label: "手动触发", position: { x: 60, y: 120 }, config: { trigger_mode: "manual" } },
    { id: "fetch_1", type: "data_fetch", label: "拉取大盘快照", position: { x: 300, y: 120 }, config: { datasets: ["market_overview"] } },
    { id: "out_1", type: "output_notify", label: "归档研报", position: { x: 560, y: 120 }, config: { title_template: "自定义工作流研报", archive_report: true } },
  ],
  edges: [
    { id: "e1", source: "trigger_1", target: "fetch_1" },
    { id: "e2", source: "fetch_1", target: "out_1" },
  ],
};

export const WorkflowPage: React.FC = () => {
  const queryClient = useQueryClient();
  const showToast = useUiStore((s) => s.showToast);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [name, setName] = useState("新投研工作流");
  const [description, setDescription] = useState("");
  const [graph, setGraph] = useState<WorkflowGraph>(EMPTY_GRAPH);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [triggerCode, setTriggerCode] = useState("");
  const [nodeStates, setNodeStates] = useState<Record<string, NodeExecutionState>>({});
  const [runningRunId, setRunningRunId] = useState<string | null>(null);
  const [lastRunId, setLastRunId] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [isDirty, setIsDirty] = useState(false);
  const [traceOpen, setTraceOpen] = useState(false);

  const selectedIdRef = useRef<string | null>(null);
  const runningRunRef = useRef<string | null>(null);
  const runningWorkflowIdRef = useRef<string | null>(null);
  const unsubRef = useRef<(() => void) | null>(null);

  const workflowsQuery = useQuery({
    queryKey: ["workflows", "list"],
    queryFn: () => apiRequest<{ items: WorkflowRecord[] }>("/api/workflows"),
  });

  const agentsQuery = useQuery({
    queryKey: ["agents", "list"],
    queryFn: () => apiRequest<{ items: AgentProfile[] }>("/api/agents"),
  });

  const strategiesQuery = useQuery({
    queryKey: ["screener", "strategies"],
    queryFn: () => apiRequest<{ items: StrategyRecord[] }>("/api/screener/strategies"),
  });

  // Polling fallback while a run is active so a missed WS terminal frame never leaves a stuck spinner
  const activeRunPoll = useQuery({
    queryKey: ["workflows", "run", runningRunId],
    queryFn: () => apiRequest<WorkflowRunRecord>(`/api/workflows/runs/${encodeURIComponent(runningRunId!)}`),
    enabled: Boolean(runningRunId),
    refetchInterval: runningRunId ? 2000 : false,
  });

  const workflows = workflowsQuery.data?.items ?? [];
  const agents = agentsQuery.data?.items ?? [];
  const strategies = strategiesQuery.data?.items ?? [];

  const loadWorkflow = (wf: WorkflowRecord) => {
    selectedIdRef.current = wf.workflow_id;
    setSelectedId(wf.workflow_id);
    setName(wf.name);
    setDescription(wf.description);
    setGraph(wf.graph);
    setSelectedNodeId(null);
    setIsDirty(false);
    setNodeStates({});
  };

  useEffect(() => {
    if (!selectedId && workflows.length > 0) {
      loadWorkflow(workflows[0]);
    }
  }, [selectedId, workflows]);

  useEffect(() => {
    const polled = activeRunPoll.data;
    if (!polled || !runningRunId || polled.run_id !== runningRunId) return;
    if (polled.node_states && selectedIdRef.current === runningWorkflowIdRef.current) {
      setNodeStates(polled.node_states);
    }
    if (polled.status === "COMPLETED" || polled.status === "FAILED" || polled.status === "CANCELLED") {
      unsubRef.current?.();
      unsubRef.current = null;
      runningRunRef.current = null;
      runningWorkflowIdRef.current = null;
      setRunningRunId(null);
      setLastRunId(polled.run_id);
      queryClient.invalidateQueries({ queryKey: ["workflows", "runs"] });
      queryClient.invalidateQueries({ queryKey: ["workflows", "reports"] });
    }
  }, [activeRunPoll.data, runningRunId, queryClient]);

  useEffect(() => {
    return () => {
      unsubRef.current?.();
      unsubRef.current = null;
    };
  }, []);

  const selectedNode = graph.nodes.find((n) => n.id === selectedNodeId) ?? null;

  const handleGraphEdit = (next: WorkflowGraph) => {
    setGraph(next);
    setIsDirty(true);
  };

  const handleUpdateNode = (updated: WorkflowNodeData) => {
    setGraph((prev) => ({
      ...prev,
      nodes: prev.nodes.map((n) => (n.id === updated.id ? updated : n)),
    }));
    setIsDirty(true);
  };

  const handleDeleteNode = (nodeId: string) => {
    setGraph((prev) => ({
      nodes: prev.nodes.filter((n) => n.id !== nodeId),
      edges: prev.edges.filter((e) => e.source !== nodeId && e.target !== nodeId),
    }));
    setIsDirty(true);
    if (selectedNodeId === nodeId) setSelectedNodeId(null);
  };

  const handleNewCanvas = () => {
    selectedIdRef.current = null;
    setSelectedId(null);
    setName("自定义投研流");
    setDescription("");
    setGraph(EMPTY_GRAPH);
    setSelectedNodeId(null);
    setIsDirty(true);
    setNodeStates({});
  };

  const handleSave = async (): Promise<string | null> => {
    if (saving || !name.trim()) return null;
    setSaving(true);
    try {
      const res = await apiRequest<{ workflow: WorkflowRecord }>("/api/workflows", {
        method: "POST",
        body: JSON.stringify({
          workflow_id: selectedId,
          name: name.trim(),
          description,
          graph,
        }),
      });
      selectedIdRef.current = res.workflow.workflow_id;
      setSelectedId(res.workflow.workflow_id);
      setIsDirty(false);
      queryClient.invalidateQueries({ queryKey: ["workflows", "list"] });
      showToast(`工作流「${res.workflow.name}」已保存（v${res.workflow.version}）`);
      return res.workflow.workflow_id;
    } catch (err) {
      showToast(err instanceof Error ? err.message : "保存工作流失败（请检查是否存在环路）");
      return null;
    } finally {
      setSaving(false);
    }
  };

  const handleDeleteWorkflow = async (wid: string) => {
    try {
      await apiRequest(`/api/workflows/${encodeURIComponent(wid)}`, { method: "DELETE" });
      if (selectedId === wid) setSelectedId(null);
      queryClient.invalidateQueries({ queryKey: ["workflows", "list"] });
      showToast("已删除工作流");
    } catch {
      showToast("内置工作流模板不可删除");
    }
  };

  const handleRun = async () => {
    if (runningRunId) return;
    const wid = !selectedId || isDirty ? await handleSave() : selectedId;
    if (!wid) return;

    const clientRunId = `wfr_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
    runningRunRef.current = clientRunId;
    runningWorkflowIdRef.current = wid;
    setRunningRunId(clientRunId);
    setLastRunId(clientRunId);
    setNodeStates({});

    unsubRef.current?.();
    unsubRef.current = wsClient.subscribe("workflow.progress", (msg) => {
      const p = (msg.payload ?? {}) as Record<string, unknown>;
      if (p.run_id !== runningRunRef.current) return;
      if (msg.type === "node_update" && typeof p.node_id === "string") {
        if (selectedIdRef.current !== runningWorkflowIdRef.current) return;
        const nid = p.node_id;
        setNodeStates((prev) => ({
          ...prev,
          [nid]: {
            ...(prev[nid] ?? {
              node_id: nid,
              node_type: "transform",
              label: String(p.label ?? nid),
              duration_ms: 0,
              input_summary: "",
              output_text: "",
              output_data: {},
              error: "",
            }),
            status: String(p.status ?? "RUNNING") as NodeExecStatus,
            duration_ms: Number(p.duration_ms ?? prev[nid]?.duration_ms ?? 0),
            output_text: typeof p.output_preview === "string" ? p.output_preview : prev[nid]?.output_text ?? "",
            error: typeof p.error === "string" ? p.error : prev[nid]?.error ?? "",
          },
        }));
      } else if (msg.type === "completed" || msg.type === "failed" || msg.type === "cancelled") {
        unsubRef.current?.();
        unsubRef.current = null;
        runningRunRef.current = null;
        runningWorkflowIdRef.current = null;
        setRunningRunId(null);
        queryClient.invalidateQueries({ queryKey: ["workflows", "runs"] });
        queryClient.invalidateQueries({ queryKey: ["workflows", "reports"] });
        if (msg.type === "completed") showToast("工作流执行完成，可点击「运行记录与研报」查看产出");
        if (msg.type === "failed") showToast(`工作流执行失败：${String(p.error ?? "未知错误")}`);
        if (msg.type === "cancelled") showToast("工作流已中止");
      }
    });

    try {
      const rec = await apiRequest<WorkflowRunRecord>(`/api/workflows/${encodeURIComponent(wid)}/run`, {
        method: "POST",
        body: JSON.stringify({
          run_id: clientRunId,
          trigger_source: "manual",
          trigger_input: triggerCode.trim() ? { ts_code: triggerCode.trim() } : {},
        }),
      });
      setLastRunId(rec.run_id);
      if (rec.status === "COMPLETED" || rec.status === "FAILED" || rec.status === "CANCELLED") {
        setRunningRunId(null);
        runningRunRef.current = null;
        runningWorkflowIdRef.current = null;
        if (selectedIdRef.current === wid) {
          setNodeStates(rec.node_states ?? {});
        }
      }
    } catch (err) {
      unsubRef.current?.();
      unsubRef.current = null;
      runningRunRef.current = null;
      runningWorkflowIdRef.current = null;
      setRunningRunId(null);
      showToast(err instanceof Error ? err.message : "启动工作流失败");
    }
  };

  const handleCancel = async () => {
    const rid = runningRunRef.current;
    if (!rid) return;
    wsClient.cancel("workflow", { run_id: rid });
    try {
      await apiRequest(`/api/workflows/runs/${encodeURIComponent(rid)}/cancel`, { method: "POST" });
    } catch {
      // WS cancel already sent
    }
  };

  return (
    <div className="grid grid-cols-1 md:grid-cols-12 gap-3">
      {/* Left column: built-in templates & saved workflows */}
      <aside className="md:col-span-3 lg:col-span-2 t-card p-3 space-y-2.5 self-start">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-sm font-semibold t-strong">
            <Workflow className="w-4 h-4" style={{ color: "var(--t-accent)" }} />
            <span>工作流库</span>
          </div>
          <button type="button" onClick={handleNewCanvas} className="t-btn-soft px-2 py-1 text-xs inline-flex items-center gap-0.5">
            <Plus className="w-3 h-3" />
            新建
          </button>
        </div>

        <div className="space-y-1.5 max-h-[68vh] overflow-y-auto pr-0.5">
          {workflows.map((wf) => {
            const active = wf.workflow_id === selectedId;
            return (
              <div
                key={wf.workflow_id}
                onClick={() => loadWorkflow(wf)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => e.key === "Enter" && loadWorkflow(wf)}
                className="p-2.5 rounded-lg cursor-pointer transition-colors space-y-1"
                style={{
                  background: active ? "var(--t-accent-soft)" : "var(--t-elevated)",
                  border: active ? "1px solid var(--t-accent-border)" : "1px solid var(--t-border)",
                }}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="text-xs font-medium t-strong truncate">{wf.name}</span>
                  {!wf.is_template && (
                    <button
                      type="button"
                      aria-label="删除工作流"
                      onClick={(e) => {
                        e.stopPropagation();
                        void handleDeleteWorkflow(wf.workflow_id);
                      }}
                      className="p-0.5 t-muted hover:t-up"
                    >
                      <Trash2 className="w-3 h-3" />
                    </button>
                  )}
                </div>
                <div className="flex items-center gap-1.5 text-[10px]">
                  <span className={wf.is_template ? "t-badge-accent px-1.5 py-0.5 rounded" : "t-subtle px-1.5 py-0.5 rounded t-muted"}>
                    {wf.is_template ? "内置模板" : "自定义"}
                  </span>
                  <span className="t-muted mono">{wf.graph.nodes.length} 节点</span>
                </div>
              </div>
            );
          })}
        </div>
      </aside>

      {/* Center + Right: toolbar, React Flow DAG canvas & node inspector */}
      <section className="md:col-span-9 lg:col-span-10 space-y-3 min-w-0">
        <div className="t-card p-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 flex-1 min-w-[200px]">
            <input
              value={name}
              onChange={(e) => {
                setName(e.target.value);
                setIsDirty(true);
              }}
              placeholder="工作流名称"
              className="rounded px-2.5 py-1 text-sm font-semibold t-strong min-w-[180px]"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            />
            <input
              value={triggerCode}
              onChange={(e) => setTriggerCode(e.target.value)}
              placeholder="触发标的（可选，如 300308.SZ）"
              className="w-56 rounded px-2.5 py-1 text-xs mono t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            />
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={() => setTraceOpen(true)}
              className="t-btn-soft px-2.5 py-1.5 text-xs inline-flex items-center gap-1"
            >
              <FileText className="w-3.5 h-3.5" />
              运行记录与研报
            </button>
            <button
              type="button"
              onClick={() => void handleSave()}
              disabled={saving}
              className="t-btn-soft px-2.5 py-1.5 text-xs inline-flex items-center gap-1 disabled:opacity-50"
            >
              <Save className="w-3.5 h-3.5" />
              保存工作流
            </button>
            {runningRunId ? (
              <button
                type="button"
                onClick={() => void handleCancel()}
                className="t-badge-up px-3 py-1.5 rounded-md text-xs font-medium inline-flex items-center gap-1"
              >
                <Square className="w-3.5 h-3.5" />
                中止运行
              </button>
            ) : (
              <button
                type="button"
                onClick={() => void handleRun()}
                className="t-btn-primary px-3 py-1.5 text-xs inline-flex items-center gap-1"
              >
                <Play className="w-3.5 h-3.5" />
                运行工作流
              </button>
            )}
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
          <div className="lg:col-span-8 min-w-0">
            <WorkflowCanvas
              graph={graph}
              selectedNodeId={selectedNodeId}
              nodeStates={nodeStates}
              onSelectNode={setSelectedNodeId}
              onGraphChange={handleGraphEdit}
            />
          </div>
          <div className="lg:col-span-4 min-w-0">
            <NodeConfigInspector
              node={selectedNode}
              agents={agents}
              strategies={strategies}
              onChange={handleUpdateNode}
              onDelete={handleDeleteNode}
            />
          </div>
        </div>
      </section>

      <WorkflowRunTraceDrawer
        open={traceOpen}
        workflowId={selectedId}
        activeRunId={lastRunId}
        onClose={() => setTraceOpen(false)}
      />
    </div>
  );
};
