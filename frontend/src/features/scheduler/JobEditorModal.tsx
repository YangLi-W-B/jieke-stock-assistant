import React, { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import type {
  CalendarMode,
  ScheduledJobRecord,
  ScheduledJobType,
  StrategyRecord,
  WorkflowRecord,
} from "../../shared/types/domain";

interface Props {
  open: boolean;
  editingJob: ScheduledJobRecord | null;
  workflows: WorkflowRecord[];
  strategies: StrategyRecord[];
  onClose: () => void;
  onSave: (payload: Record<string, unknown>, existingJobId?: string) => Promise<void>;
}

const CRON_PRESETS = [
  { label: "08:50 盘前", cron: "50 8 * * 1-5", mode: "TRADING_DAY_ONLY" as CalendarMode },
  { label: "15:15 收盘", cron: "15 15 * * 1-5", mode: "TRADING_DAY_ONLY" as CalendarMode },
  { label: "15:40 复盘", cron: "40 15 * * 1-5", mode: "TRADING_DAY_ONLY" as CalendarMode },
  { label: "18:45 龙虎榜", cron: "45 18 * * 1-5", mode: "TRADING_DAY_ONLY" as CalendarMode },
  { label: "周六 10:00", cron: "0 10 * * 6", mode: "WEEKLY_REVIEW" as CalendarMode },
];

export const JobEditorModal: React.FC<Props> = ({
  open,
  editingJob,
  workflows,
  strategies,
  onClose,
  onSave,
}) => {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [jobType, setJobType] = useState<ScheduledJobType>("WORKFLOW_RUN");
  const [cronExpr, setCronExpr] = useState("40 15 * * 1-5");
  const [calendarMode, setCalendarMode] = useState<CalendarMode>("TRADING_DAY_ONLY");
  const [maxRetries, setMaxRetries] = useState(1);
  const [enabled, setEnabled] = useState(true);
  const [syncAction, setSyncAction] = useState("daily_close_sync");
  const [strategyId, setStrategyId] = useState("preset_vol_breakout_20d");
  const [workflowId, setWorkflowId] = useState("tpl_post_market_review");
  const [saving, setSaving] = useState(false);

  const strategiesRef = useRef(strategies);
  const workflowsRef = useRef(workflows);
  strategiesRef.current = strategies;
  workflowsRef.current = workflows;

  useEffect(() => {
    if (!open) return;
    if (editingJob) {
      setName(editingJob.name);
      setDescription(editingJob.description);
      setJobType(editingJob.job_type);
      setCronExpr(editingJob.cron_expr);
      setCalendarMode(editingJob.calendar_mode);
      setMaxRetries(editingJob.max_retries);
      setEnabled(editingJob.enabled);
      setSyncAction(String(editingJob.config?.sync_action ?? "daily_close_sync"));
      setStrategyId(String(editingJob.config?.strategy_id ?? strategiesRef.current[0]?.strategy_id ?? "preset_vol_breakout_20d"));
      setWorkflowId(String(editingJob.config?.workflow_id ?? workflowsRef.current[0]?.workflow_id ?? "tpl_post_market_review"));
    } else {
      setName("");
      setDescription("");
      setJobType("WORKFLOW_RUN");
      setCronExpr("40 15 * * 1-5");
      setCalendarMode("TRADING_DAY_ONLY");
      setMaxRetries(1);
      setEnabled(true);
      setSyncAction("daily_close_sync");
      setStrategyId(strategiesRef.current[0]?.strategy_id ?? "preset_vol_breakout_20d");
      setWorkflowId(workflowsRef.current[0]?.workflow_id ?? "tpl_post_market_review");
    }
  }, [open, editingJob]);

  if (!open) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !cronExpr.trim() || saving) return;
    setSaving(true);
    try {
      const config =
        jobType === "DATA_SYNC"
          ? { sync_action: syncAction }
          : jobType === "SCREENER_SCAN"
            ? { strategy_id: strategyId }
            : { workflow_id: workflowId };
      await onSave(
        {
          name: name.trim(),
          description: description.trim(),
          job_type: jobType,
          cron_expr: cronExpr.trim(),
          calendar_mode: calendarMode,
          config,
          enabled,
          max_retries: maxRetries,
        },
        editingJob?.job_id,
      );
      onClose();
    } finally {
      setSaving(false);
    }
  };

  return (
    <div onClick={onClose} className="fixed inset-0 z-50 bg-black/55 flex items-center justify-center p-4">
      <form
        onClick={(e) => e.stopPropagation()}
        onSubmit={handleSubmit}
        className="w-full max-w-lg t-card p-4 space-y-3 text-xs"
      >
        <div className="flex items-center justify-between t-hl-b pb-2">
          <div className="text-sm font-semibold t-strong">{editingJob ? "编辑定时任务" : "新建定时任务"}</div>
          <button type="button" onClick={onClose} className="p-1 t-muted hover:t-strong">
            <X className="w-4 h-4" />
          </button>
        </div>

        <label className="block space-y-1">
          <span className="t-muted block">任务名称</span>
          <input
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="如：盘后热点选股巡检"
            className="w-full rounded px-2.5 py-1.5 t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
          />
        </label>

        <div className="grid grid-cols-2 gap-2.5">
          <label className="block space-y-1">
            <span className="t-muted block">作业类型</span>
            <select
              value={jobType}
              onChange={(e) => setJobType(e.target.value as ScheduledJobType)}
              className="w-full rounded px-2 py-1.5 t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            >
              <option value="WORKFLOW_RUN">AI 工作流作业</option>
              <option value="SCREENER_SCAN">策略选股巡检</option>
              <option value="DATA_SYNC">数据同步作业</option>
            </select>
          </label>

          <label className="block space-y-1">
            <span className="t-muted block">A 股交易日历过滤</span>
            <select
              value={calendarMode}
              onChange={(e) => setCalendarMode(e.target.value as CalendarMode)}
              className="w-full rounded px-2 py-1.5 t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            >
              <option value="TRADING_DAY_ONLY">仅交易日执行（自动跳过周末与节假日）</option>
              <option value="WEEKLY_REVIEW">每周复盘执行</option>
              <option value="CALENDAR_DAY">自然日执行</option>
            </select>
          </label>
        </div>

        {jobType === "DATA_SYNC" && (
          <label className="block space-y-1">
            <span className="t-muted block">同步内容</span>
            <select
              value={syncAction}
              onChange={(e) => setSyncAction(e.target.value)}
              className="w-full rounded px-2 py-1.5 t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            >
              <option value="stock_basic">证券基础列表与交易日历</option>
              <option value="daily_close_sync">收盘全量日线/估值/资金落库</option>
              <option value="lhb_and_limit_up">龙虎榜与连板梯队补抓</option>
            </select>
          </label>
        )}

        {jobType === "SCREENER_SCAN" && (
          <label className="block space-y-1">
            <span className="t-muted block">巡检选股策略</span>
            <select
              value={strategyId}
              onChange={(e) => setStrategyId(e.target.value)}
              className="w-full rounded px-2 py-1.5 t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            >
              {strategies.map((s) => (
                <option key={s.strategy_id} value={s.strategy_id}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
        )}

        {jobType === "WORKFLOW_RUN" && (
          <label className="block space-y-1">
            <span className="t-muted block">目标 DAG 工作流</span>
            <select
              value={workflowId}
              onChange={(e) => setWorkflowId(e.target.value)}
              className="w-full rounded px-2 py-1.5 t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            >
              {workflows.map((w) => (
                <option key={w.workflow_id} value={w.workflow_id}>
                  {w.name}
                </option>
              ))}
            </select>
          </label>
        )}

        <div className="space-y-1.5">
          <div className="flex items-center justify-between">
            <span className="t-muted">Cron 表达式（Asia/Shanghai：分 时 日 月 周）</span>
            <div className="flex flex-wrap gap-1">
              {CRON_PRESETS.map((p) => (
                <button
                  key={p.label}
                  type="button"
                  onClick={() => {
                    setCronExpr(p.cron);
                    setCalendarMode(p.mode);
                  }}
                  className="t-btn-soft px-1.5 py-0.5 text-[10px]"
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>
          <input
            required
            value={cronExpr}
            onChange={(e) => setCronExpr(e.target.value)}
            placeholder="40 15 * * 1-5"
            className="w-full rounded px-2.5 py-1.5 mono t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
          />
        </div>

        <div className="grid grid-cols-2 gap-2.5 items-center">
          <label className="block space-y-1">
            <span className="t-muted block">失败自动重试次数</span>
            <input
              type="number"
              min={0}
              max={5}
              value={maxRetries}
              onChange={(e) => setMaxRetries(Math.max(0, Math.min(5, Number(e.target.value) || 0)))}
              className="w-24 rounded px-2 py-1 mono t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            />
          </label>
          <label className="flex items-center gap-2 cursor-pointer t-strong mt-4">
            <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
            保存后立即启用调度
          </label>
        </div>

        <div className="flex justify-end gap-2 pt-2 t-hl-t">
          <button type="button" onClick={onClose} className="t-btn-soft px-3 py-1.5">
            取消
          </button>
          <button type="submit" disabled={saving} className="t-btn-primary px-3.5 py-1.5 disabled:opacity-50">
            {saving ? "保存中..." : "保存任务"}
          </button>
        </div>
      </form>
    </div>
  );
};
