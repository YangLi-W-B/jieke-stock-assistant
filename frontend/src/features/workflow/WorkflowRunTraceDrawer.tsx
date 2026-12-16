import React, { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { FileText, ListTree, X } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import { MarkdownRenderer } from "../../shared/ui/MarkdownRenderer";
import type { WorkflowReportRecord, WorkflowRunRecord } from "../../shared/types/domain";

interface Props {
  open: boolean;
  workflowId: string | null;
  activeRunId: string | null;
  onClose: () => void;
}

export const WorkflowRunTraceDrawer: React.FC<Props> = ({ open, workflowId, activeRunId, onClose }) => {
  const openStockDrawer = useUiStore((s) => s.openStockDrawer);
  const [tab, setTab] = useState<"reports" | "runs">("reports");
  const [expandedReportId, setExpandedReportId] = useState<string | null>(null);

  const reportsQuery = useQuery({
    queryKey: ["workflows", "reports"],
    queryFn: () => apiRequest<{ items: WorkflowReportRecord[] }>("/api/workflows/reports?limit=30"),
    enabled: open,
  });

  const runsQuery = useQuery({
    queryKey: ["workflows", "runs", workflowId],
    queryFn: () =>
      apiRequest<{ items: WorkflowRunRecord[] }>(
        workflowId ? `/api/workflows/runs?workflow_id=${encodeURIComponent(workflowId)}&limit=20` : "/api/workflows/runs?limit=20",
      ),
    enabled: open,
  });

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const reports = reportsQuery.data?.items ?? [];
  const runs = runsQuery.data?.items ?? [];
  const activeRun = runs.find((r) => r.run_id === activeRunId) ?? runs[0] ?? null;

  return (
    <div onClick={onClose} className="fixed inset-0 z-50 bg-black/50 flex justify-end">
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-2xl h-full flex flex-col t-card rounded-none rounded-l-xl overflow-hidden"
      >
        <div className="px-4 py-3 t-hl-b flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setTab("reports")}
              className="px-2.5 py-1 rounded text-xs font-medium inline-flex items-center gap-1"
              style={{
                background: tab === "reports" ? "var(--t-accent-soft)" : "transparent",
                color: tab === "reports" ? "var(--t-accent)" : "var(--t-muted)",
              }}
            >
              <FileText className="w-3.5 h-3.5" />
              已归档 AI 研报 ({reports.length})
            </button>
            <button
              type="button"
              onClick={() => setTab("runs")}
              className="px-2.5 py-1 rounded text-xs font-medium inline-flex items-center gap-1"
              style={{
                background: tab === "runs" ? "var(--t-accent-soft)" : "transparent",
                color: tab === "runs" ? "var(--t-accent)" : "var(--t-muted)",
              }}
            >
              <ListTree className="w-3.5 h-3.5" />
              节点执行轨迹 ({runs.length})
            </button>
          </div>
          <button
            type="button"
            aria-label="关闭运行记录与研报"
            onClick={onClose}
            className="p-1 t-muted hover:t-strong"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-3 text-xs">
          {tab === "reports" ? (
            reports.length === 0 ? (
              <div className="py-10 text-center t-muted">暂无已归档工作流研报，运行带「输出推送」节点的工作流即可沉淀。</div>
            ) : (
              reports.map((rep) => {
                const expanded = expandedReportId === rep.report_id;
                return (
                  <div key={rep.report_id} className="t-subtle p-3 space-y-2">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="font-semibold t-strong text-sm">{rep.title}</div>
                        <div className="text-[11px] t-muted mono mt-0.5">
                          {new Date(rep.created_at).toLocaleString("sv-SE", {
                            timeZone: "Asia/Shanghai",
                            hour12: false,
                          }).slice(0, 16)}{" "}
                          · {rep.category}
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => setExpandedReportId(expanded ? null : rep.report_id)}
                        className="t-btn-soft px-2 py-1 text-[11px] shrink-0"
                      >
                        {expanded ? "收起正文" : "查看全文"}
                      </button>
                    </div>

                    {rep.related_codes.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {rep.related_codes.map((code) => (
                          <button
                            key={code}
                            type="button"
                            onClick={() => openStockDrawer(code, "financial")}
                            className="t-badge-accent px-1.5 py-0.5 rounded mono text-[11px] hover:underline"
                          >
                            {code}
                          </button>
                        ))}
                      </div>
                    )}

                    <MarkdownRenderer content={expanded ? rep.content_markdown : rep.summary} />
                  </div>
                );
              })
            )
          ) : !activeRun ? (
            <div className="py-10 text-center t-muted">暂无工作流运行轨迹</div>
          ) : (
            <div className="space-y-3">
              <div className="t-subtle p-3 flex items-center justify-between">
                <div>
                  <div className="font-semibold t-strong">{activeRun.workflow_name}</div>
                  <div className="text-[11px] t-muted mono">
                    run={activeRun.run_id} · 触发源 {activeRun.trigger_source}
                  </div>
                </div>
                <span
                  className={`px-2 py-0.5 rounded text-[11px] font-medium ${
                    activeRun.status === "COMPLETED"
                      ? "t-badge-down"
                      : activeRun.status === "FAILED"
                        ? "t-badge-up"
                        : "t-badge-warn"
                  }`}
                >
                  {activeRun.status}
                </span>
              </div>

              {activeRun.error && <div className="t-badge-up p-2.5 rounded">{activeRun.error}</div>}

              <div className="space-y-2">
                {Object.values(activeRun.node_states).map((ns) => (
                  <div key={ns.node_id} className="t-subtle p-2.5 space-y-1">
                    <div className="flex items-center justify-between">
                      <span className="font-medium t-strong">
                        {ns.label} <span className="mono t-muted text-[11px]">({ns.node_id})</span>
                      </span>
                      <span className="mono text-[11px] t-muted">
                        {ns.status} {ns.duration_ms > 0 ? `· ${(ns.duration_ms / 1000).toFixed(2)}s` : ""}
                      </span>
                    </div>
                    {ns.error && <div className="t-up">{ns.error}</div>}
                    {ns.output_text && (
                      <pre
                        className="p-2 rounded text-[11px] whitespace-pre-wrap max-h-40 overflow-y-auto t-muted"
                        style={{ background: "var(--t-bg)" }}
                      >
                        {ns.output_text}
                      </pre>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
