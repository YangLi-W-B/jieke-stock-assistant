import React, { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarCheck2, Clock, Edit3, Loader2, Play, Plus, Trash2 } from "lucide-react";
import { apiRequest, formatPct } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import type {
  CalendarStatus,
  ScheduledJobRecord,
  ScheduledJobType,
  SchedulerRunRecord,
  ScreenerSnapshotRecord,
  StrategyRecord,
  WorkflowRecord,
} from "../../shared/types/domain";
import { JobEditorModal } from "./JobEditorModal";

const JOB_TYPE_LABEL: Record<ScheduledJobType, string> = {
  DATA_SYNC: "数据同步",
  SCREENER_SCAN: "选股巡检",
  WORKFLOW_RUN: "AI 工作流",
};

const CALENDAR_MODE_LABEL: Record<ScheduledJobRecord["calendar_mode"], string> = {
  TRADING_DAY_ONLY: "仅交易日",
  CALENDAR_DAY: "自然日",
  WEEKLY_REVIEW: "每周复盘",
};

const MARKET_SESSION_LABEL: Record<string, string> = {
  PRE: "盘前",
  AUCTION: "竞价",
  INTRADAY: "盘中",
  NOON_BREAK: "午休",
  POST: "盘后",
  CLOSED: "休市",
};

export const SchedulerPage: React.FC = () => {
  const queryClient = useQueryClient();
  const showToast = useUiStore((s) => s.showToast);
  const openStockDrawer = useUiStore((s) => s.openStockDrawer);

  const [typeFilter, setTypeFilter] = useState<"ALL" | ScheduledJobType>("ALL");
  const [bottomTab, setBottomTab] = useState<"runs" | "snapshots">("runs");
  const [runningJobId, setRunningJobId] = useState<string | null>(null);
  const [modalOpen, setModalOpen] = useState(false);
  const [editingJob, setEditingJob] = useState<ScheduledJobRecord | null>(null);

  const calQuery = useQuery({
    queryKey: ["scheduler", "calendar"],
    queryFn: () => apiRequest<CalendarStatus>("/api/scheduler/calendar-status"),
  });
  const jobsQuery = useQuery({
    queryKey: ["scheduler", "jobs"],
    queryFn: () => apiRequest<{ items: ScheduledJobRecord[] }>("/api/scheduler/jobs"),
  });
  const runsQuery = useQuery({
    queryKey: ["scheduler", "runs"],
    queryFn: () => apiRequest<{ items: SchedulerRunRecord[] }>("/api/scheduler/runs?limit=40"),
  });
  const snapsQuery = useQuery({
    queryKey: ["scheduler", "snapshots"],
    queryFn: () => apiRequest<{ items: ScreenerSnapshotRecord[] }>("/api/scheduler/screener-snapshots?limit=30"),
  });
  const workflowsQuery = useQuery({
    queryKey: ["workflows", "list"],
    queryFn: () => apiRequest<{ items: WorkflowRecord[] }>("/api/workflows"),
  });
  const strategiesQuery = useQuery({
    queryKey: ["screener", "strategies"],
    queryFn: () => apiRequest<{ items: StrategyRecord[] }>("/api/screener/strategies"),
  });

  const cal = calQuery.data;
  const jobs = (jobsQuery.data?.items ?? []).filter((j) => typeFilter === "ALL" || j.job_type === typeFilter);
  const runs = runsQuery.data?.items ?? [];
  const snapshots = snapsQuery.data?.items ?? [];

  const handleToggle = async (job: ScheduledJobRecord) => {
    try {
      await apiRequest(`/api/scheduler/jobs/${encodeURIComponent(job.job_id)}`, {
        method: "PUT",
        body: JSON.stringify({
          name: job.name,
          description: job.description,
          job_type: job.job_type,
          cron_expr: job.cron_expr,
          calendar_mode: job.calendar_mode,
          config: job.config,
          enabled: !job.enabled,
          max_retries: job.max_retries,
        }),
      });
      queryClient.invalidateQueries({ queryKey: ["scheduler", "jobs"] });
    } catch {
      showToast("切换任务状态失败");
    }
  };

  const handleRunNow = async (job: ScheduledJobRecord) => {
    setRunningJobId(job.job_id);
    try {
      const res = await apiRequest<SchedulerRunRecord>(`/api/scheduler/jobs/${encodeURIComponent(job.job_id)}/run`, {
        method: "POST",
      });
      queryClient.invalidateQueries({ queryKey: ["scheduler"] });
      showToast(res.status === "COMPLETED" ? `执行成功：${res.summary}` : `执行失败：${res.error}`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "立即触发失败");
    } finally {
      setRunningJobId(null);
    }
  };

  const handleSaveJob = async (payload: Record<string, unknown>, existingJobId?: string) => {
    try {
      if (existingJobId) {
        await apiRequest(`/api/scheduler/jobs/${encodeURIComponent(existingJobId)}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
      } else {
        await apiRequest("/api/scheduler/jobs", {
          method: "POST",
          body: JSON.stringify(payload),
        });
      }
      queryClient.invalidateQueries({ queryKey: ["scheduler", "jobs"] });
      showToast("定时任务已保存");
    } catch (err) {
      showToast(err instanceof Error ? err.message : "保存失败（请检查 Cron 表达式）");
      throw err;
    }
  };

  const handleDelete = async (jobId: string) => {
    try {
      await apiRequest(`/api/scheduler/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" });
      queryClient.invalidateQueries({ queryKey: ["scheduler", "jobs"] });
      showToast("已删除定时任务");
    } catch {
      showToast("内置预置任务不可删除，可点击关闭停用");
    }
  };

  return (
    <div className="space-y-3">
      {/* Top trading-calendar status header */}
      <div className="t-card p-3.5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3 text-xs">
          <div className="flex items-center gap-1.5 text-sm font-semibold t-strong">
            <CalendarCheck2 className="w-4 h-4" style={{ color: "var(--t-accent)" }} />
            <span>A 股交易日历调度中心</span>
          </div>
          {cal && (
            <>
              <span className={cal.is_trading_day ? "t-badge-down px-2 py-0.5 rounded font-medium" : "t-badge-warn px-2 py-0.5 rounded font-medium"}>
                {cal.today} · {cal.is_trading_day ? "交易日" : "休市日（自动跳过交易日任务）"}
              </span>
              <span className="t-muted mono">
                盘期 {MARKET_SESSION_LABEL[cal.market_session] ?? cal.market_session} · 下个交易日 {cal.next_trading_day}
              </span>
            </>
          )}
        </div>

        <button
          type="button"
          onClick={() => {
            setEditingJob(null);
            setModalOpen(true);
          }}
          className="t-btn-primary px-3 py-1.5 text-xs inline-flex items-center gap-1"
        >
          <Plus className="w-3.5 h-3.5" />
          新建定时任务
        </button>
      </div>

      {/* Job filter & cards */}
      <div className="t-card p-3.5 space-y-3">
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          {(["ALL", "DATA_SYNC", "SCREENER_SCAN", "WORKFLOW_RUN"] as const).map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => setTypeFilter(t)}
              className="px-2.5 py-1 rounded text-xs font-medium"
              style={{
                background: typeFilter === t ? "var(--t-accent-soft)" : "var(--t-elevated)",
                color: typeFilter === t ? "var(--t-accent)" : "var(--t-muted)",
              }}
            >
              {t === "ALL" ? "全部作业" : JOB_TYPE_LABEL[t]}
            </button>
          ))}
        </div>

        <div className="grid grid-cols-1 xl:grid-cols-2 gap-2.5">
          {jobs.map((job) => (
            <div key={job.job_id} className="t-subtle p-3 space-y-2 text-xs">
              <div className="flex items-start justify-between gap-2">
                <div className="space-y-0.5 min-w-0">
                  <div className="flex items-center gap-1.5 flex-wrap">
                    <span className="font-semibold t-strong">{job.name}</span>
                    <span className="t-badge-accent px-1.5 py-0.5 rounded text-[10px]">{JOB_TYPE_LABEL[job.job_type]}</span>
                    <span className="t-badge-warn px-1.5 py-0.5 rounded text-[10px]">{CALENDAR_MODE_LABEL[job.calendar_mode]}</span>
                  </div>
                  {job.description && <div className="text-[11px] t-muted">{job.description}</div>}
                </div>

                <div className="flex items-center gap-1 shrink-0">
                  <button
                    type="button"
                    disabled={runningJobId === job.job_id}
                    onClick={() => void handleRunNow(job)}
                    className="t-btn-soft px-2 py-1 text-[11px] inline-flex items-center gap-1 disabled:opacity-50"
                  >
                    {runningJobId === job.job_id ? <Loader2 className="w-3 h-3 animate-spin" /> : <Play className="w-3 h-3" />}
                    立即执行
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setEditingJob(job);
                      setModalOpen(true);
                    }}
                    className="t-btn-soft p-1"
                    title="编辑"
                  >
                    <Edit3 className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleToggle(job)}
                    className={`px-2 py-1 rounded text-[11px] ${job.enabled ? "t-btn-primary" : "t-btn-soft t-muted"}`}
                  >
                    {job.enabled ? "已启用" : "已停用"}
                  </button>
                  {!job.is_preset && (
                    <button
                      type="button"
                      onClick={() => void handleDelete(job.job_id)}
                      className="t-btn-soft p-1 hover:t-up"
                      title="删除"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] mono t-muted pt-1 t-hl-t">
                <span>Cron: {job.cron_expr}</span>
                <span className="inline-flex items-center gap-1">
                  <Clock className="w-3 h-3" />
                  下次运行：{job.next_run_at ? job.next_run_at.slice(0, 16).replace("T", " ") : "已暂停"}
                </span>
              </div>

              {job.last_summary && (
                <div className={`text-[11px] truncate ${job.last_status === "FAILED" ? "t-up" : "t-muted"}`}>
                  最近结果（{job.last_status}）：{job.last_summary}
                </div>
              )}
            </div>
          ))}
        </div>
      </div>

      {/* Bottom tabs: Execution logs & Daily Screener Snapshots */}
      <div className="t-card overflow-hidden">
        <div className="px-3.5 py-2 t-hl-b flex items-center gap-2 text-xs">
          <button
            type="button"
            onClick={() => setBottomTab("runs")}
            className="px-2.5 py-1 rounded font-medium"
            style={{
              background: bottomTab === "runs" ? "var(--t-accent-soft)" : "transparent",
              color: bottomTab === "runs" ? "var(--t-accent)" : "var(--t-muted)",
            }}
          >
            执行日志 ({runs.length})
          </button>
          <button
            type="button"
            onClick={() => setBottomTab("snapshots")}
            className="px-2.5 py-1 rounded font-medium"
            style={{
              background: bottomTab === "snapshots" ? "var(--t-accent-soft)" : "transparent",
              color: bottomTab === "snapshots" ? "var(--t-accent)" : "var(--t-muted)",
            }}
          >
            每日选股巡检快照 ({snapshots.length})
          </button>
        </div>

        {bottomTab === "runs" ? (
          runs.length === 0 ? (
            <div className="p-6 text-center text-xs t-muted">暂无定时任务执行日志</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="t-hl-b t-muted text-left">
                    <th className="py-2 pl-3 pr-2">时间</th>
                    <th className="py-2 px-2">任务名称</th>
                    <th className="py-2 px-2">方式</th>
                    <th className="py-2 px-2">状态</th>
                    <th className="py-2 px-2 text-right">耗时</th>
                    <th className="py-2 pl-2 pr-3">执行摘要</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.map((r) => (
                    <tr key={r.run_id} className="t-hl-b">
                      <td className="py-1.5 pl-3 pr-2 mono t-muted">
                        {new Date(r.started_at).toLocaleString("sv-SE", {
                          timeZone: "Asia/Shanghai",
                          hour12: false,
                        })}
                      </td>
                      <td className="py-1.5 px-2 font-medium t-strong">{r.job_name}</td>
                      <td className="py-1.5 px-2 t-muted">{r.trigger_mode === "manual" ? "手动" : "定时"}</td>
                      <td className="py-1.5 px-2">
                        <span className={r.status === "COMPLETED" ? "t-badge-down px-1.5 py-0.5 rounded text-[10px]" : "t-badge-up px-1.5 py-0.5 rounded text-[10px]"}>
                          {r.status}
                        </span>
                      </td>
                      <td className="py-1.5 px-2 text-right mono t-muted">{(r.duration_ms / 1000).toFixed(2)}s</td>
                      <td className={`py-1.5 pl-2 pr-3 ${r.error ? "t-up" : "t-muted"}`}>{r.error || r.summary}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        ) : snapshots.length === 0 ? (
          <div className="p-6 text-center text-xs t-muted">暂无每日选股巡检快照，运行「收盘策略选股巡检」即可沉淀。</div>
        ) : (
          <div className="p-3 space-y-2.5 text-xs">
            {snapshots.map((snap) => (
              <div key={snap.snapshot_id} className="t-subtle p-3 space-y-2">
                <div className="flex items-center justify-between">
                  <div className="font-semibold t-strong">
                    {snap.strategy_name} <span className="mono t-muted font-normal ml-1">({snap.trade_date})</span>
                  </div>
                  <span className="t-badge-accent px-1.5 py-0.5 rounded mono">{snap.candidate_count} 只命中</span>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {snap.candidates.slice(0, 12).map((c) => (
                    <button
                      key={c.ts_code}
                      type="button"
                      onClick={() => openStockDrawer(c.ts_code, "financial", c.name)}
                      className="t-card px-2 py-1 text-[11px] hover:opacity-90 inline-flex items-center gap-1"
                    >
                      <span className="font-medium t-strong">{c.name}</span>
                      <span className="mono t-muted">{c.ts_code}</span>
                      <span className={`mono ${c.change_pct >= 0 ? "t-up" : "t-down"}`}>{formatPct(c.change_pct)}</span>
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <JobEditorModal
        open={modalOpen}
        editingJob={editingJob}
        workflows={workflowsQuery.data?.items ?? []}
        strategies={strategiesQuery.data?.items ?? []}
        onClose={() => setModalOpen(false)}
        onSave={handleSaveJob}
      />
    </div>
  );
};
