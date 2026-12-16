import React, { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Clock, GitCompare, LineChart, Trash2 } from "lucide-react";
import { apiRequest, formatPct } from "../../shared/api/client";
import { wsClient } from "../../shared/api/wsClient";
import { useUiStore } from "../../shared/store/useUiStore";
import type { BacktestConfig, BacktestRunRecord, StrategyRecord } from "../../shared/types/domain";
import { BacktestCharts } from "./BacktestCharts";
import { BacktestComparePanel } from "./BacktestComparePanel";
import { BacktestConfigPanel } from "./BacktestConfigPanel";
import { BacktestMetricsGrid } from "./BacktestMetricsGrid";
import { BacktestTradesTable } from "./BacktestTradesTable";

const DEFAULT_CONFIG: BacktestConfig = {
  strategy_id: "",
  start_date: "2025-01-02",
  end_date: "2026-01-30",
  initial_cash: 1_000_000,
  rebalance_freq: "EVERY_N_DAYS",
  holding_days: 5,
  max_positions: 5,
  position_sizing: "EQUAL",
  stop_loss_pct: 0.08,
  take_profit_pct: 0.2,
  trailing_stop_pct: null,
  market_timing_enabled: false,
  market_timing_ma: 20,
  market_timing_action: "EMPTY",
  benchmark_code: "000300.SH",
  commission_rate: 0.00025,
  min_commission: 5.0,
  stamp_duty_rate: 0.0005,
  transfer_fee_rate: 0.00001,
  slippage_bps: 5.0,
};

export const BacktestPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const showToast = useUiStore((s) => s.showToast);

  const [config, setConfig] = useState<BacktestConfig>(DEFAULT_CONFIG);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [compareIds, setCompareIds] = useState<string[]>([]);
  const [compareOpen, setCompareOpen] = useState(false);
  const [runningJobId, setRunningJobId] = useState<string | null>(null);
  const [progressPct, setProgressPct] = useState(0);
  const [progressMessage, setProgressMessage] = useState("");
  const runningJobRef = useRef<string | null>(null);
  const unsubRef = useRef<(() => void) | null>(null);
  const appliedQueryIdRef = useRef<string | null>(null);

  const strategiesQuery = useQuery({
    queryKey: ["screener", "strategies"],
    queryFn: () => apiRequest<{ items: StrategyRecord[] }>("/api/screener/strategies"),
  });

  const fieldsQuery = useQuery({
    queryKey: ["screener", "fields"],
    queryFn: () =>
      apiRequest<{
        fields: unknown[];
        coverage?: { daily_bars?: { min_date?: string | null; max_date?: string | null } };
      }>("/api/screener/fields"),
  });

  const runsQuery = useQuery({
    queryKey: ["backtest", "runs"],
    queryFn: () => apiRequest<{ items: BacktestRunRecord[] }>("/api/backtest/runs?limit=30"),
    refetchInterval: runningJobId ? 2000 : false,
  });

  const strategies = strategiesQuery.data?.items ?? [];
  const runs = runsQuery.data?.items ?? [];

  // Initialize strategy selection once per ?strategy_id= query param without locking manual changes
  const requestedQueryId = searchParams.get("strategy_id");
  useEffect(() => {
    if (strategies.length === 0) return;
    if (requestedQueryId && appliedQueryIdRef.current !== requestedQueryId) {
      const target = strategies.find((s) => s.strategy_id === requestedQueryId && !s.live_only);
      appliedQueryIdRef.current = requestedQueryId;
      if (target) {
        setConfig((prev) => ({ ...prev, strategy_id: target.strategy_id }));
        return;
      }
    }
    setConfig((prev) => {
      if (prev.strategy_id) return prev;
      const firstOk = strategies.find((s) => !s.live_only);
      return firstOk ? { ...prev, strategy_id: firstOk.strategy_id } : prev;
    });
  }, [strategies, requestedQueryId]);

  // Reconcile runningJobId via polling fallback in case a fast WS terminal frame was missed
  useEffect(() => {
    if (!runningJobId) return;
    const polled = runs.find((r) => r.run_id === runningJobId);
    if (!polled) return;
    if (polled.status === "COMPLETED" || polled.status === "FAILED" || polled.status === "CANCELLED") {
      unsubRef.current?.();
      unsubRef.current = null;
      runningJobRef.current = null;
      setRunningJobId(null);
      setProgressPct(polled.status === "COMPLETED" ? 100 : 0);
      setActiveRunId(polled.run_id);
    } else if (polled.progress_pct > progressPct) {
      setProgressPct(polled.progress_pct);
      if (polled.progress_message) setProgressMessage(polled.progress_message);
    }
  }, [runs, runningJobId, progressPct]);

  // Seed default date range from DuckDB coverage once loaded
  useEffect(() => {
    const cov = fieldsQuery.data?.coverage?.daily_bars;
    if (cov?.min_date && cov?.max_date) {
      setConfig((prev) =>
        prev.start_date === DEFAULT_CONFIG.start_date && prev.end_date === DEFAULT_CONFIG.end_date
          ? { ...prev, start_date: cov.min_date!, end_date: cov.max_date! }
          : prev,
      );
    }
  }, [fieldsQuery.data]);

  // Auto-select latest run if none selected
  useEffect(() => {
    if (!activeRunId && runs.length > 0) {
      setActiveRunId(runs[0].run_id);
    }
  }, [activeRunId, runs]);

  useEffect(() => {
    return () => {
      unsubRef.current?.();
      unsubRef.current = null;
    };
  }, []);

  const activeRun = runs.find((r) => r.run_id === activeRunId) ?? runs[0] ?? null;

  const handleRun = async () => {
    if (runningJobId || !config.strategy_id) return;
    const clientRunId = `bt_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
    runningJobRef.current = clientRunId;
    setRunningJobId(clientRunId);
    setProgressPct(4);
    setProgressMessage("正在提交回测任务...");

    unsubRef.current?.();
    unsubRef.current = wsClient.subscribe("backtest.progress", (msg) => {
      const payload = (msg.payload ?? {}) as Record<string, unknown>;
      if (payload.run_id !== runningJobRef.current) return;
      if (msg.type === "progress") {
        setProgressPct(Number(payload.progress_pct ?? 10));
        setProgressMessage(String(payload.message ?? "回测计算中..."));
      } else if (msg.type === "completed" || msg.type === "failed" || msg.type === "cancelled") {
        unsubRef.current?.();
        unsubRef.current = null;
        runningJobRef.current = null;
        setRunningJobId(null);
        setProgressPct(msg.type === "completed" ? 100 : 0);
        setActiveRunId(clientRunId);
        queryClient.invalidateQueries({ queryKey: ["backtest", "runs"] });
        if (msg.type === "completed") showToast("历史回测已完成");
        if (msg.type === "failed") showToast(`回测失败：${String(payload.error ?? "未知错误")}`);
        if (msg.type === "cancelled") showToast("回测已中止");
      }
    });

    try {
      const rec = await apiRequest<BacktestRunRecord>("/api/backtest/runs", {
        method: "POST",
        body: JSON.stringify({ ...config, run_id: clientRunId }),
      });
      setActiveRunId(rec.run_id);
      queryClient.invalidateQueries({ queryKey: ["backtest", "runs"] });
    } catch (err) {
      unsubRef.current?.();
      unsubRef.current = null;
      runningJobRef.current = null;
      setRunningJobId(null);
      showToast(err instanceof Error ? err.message : "提交回测失败");
    }
  };

  const handleCancel = async () => {
    const rid = runningJobRef.current;
    if (!rid) return;
    wsClient.cancel("backtest", { run_id: rid });
    try {
      await apiRequest(`/api/backtest/runs/${encodeURIComponent(rid)}/cancel`, { method: "POST" });
    } catch {
      // WS cancel already dispatched
    }
  };

  const handleDelete = async (runId: string) => {
    try {
      await apiRequest(`/api/backtest/runs/${encodeURIComponent(runId)}`, { method: "DELETE" });
      if (activeRunId === runId) setActiveRunId(null);
      setCompareIds((prev) => prev.filter((id) => id !== runId));
      queryClient.invalidateQueries({ queryKey: ["backtest", "runs"] });
      showToast("已删除回测记录");
    } catch {
      showToast("删除回测记录失败");
    }
  };

  const toggleCompare = (runId: string) => {
    setCompareIds((prev) => {
      if (prev.includes(runId)) return prev.filter((id) => id !== runId);
      if (prev.length >= 4) {
        showToast("最多同时对比 4 条回测记录");
        return prev;
      }
      return [...prev, runId];
    });
  };

  const compareRuns = runs.filter((r) => compareIds.includes(r.run_id) && r.status === "COMPLETED");

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
      {/* Left sidebar: historical runs */}
      <aside className="lg:col-span-3 t-card p-3 space-y-2.5 self-start">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 text-sm font-semibold t-strong">
            <Clock className="w-4 h-4" style={{ color: "var(--t-accent)" }} />
            <span>历史回测记录</span>
          </div>
          {compareRuns.length >= 2 && (
            <button
              type="button"
              onClick={() => setCompareOpen((v) => !v)}
              className="t-btn-primary px-2 py-1 text-[11px] inline-flex items-center gap-1"
            >
              <GitCompare className="w-3 h-3" />
              对比已选 ({compareRuns.length})
            </button>
          )}
        </div>

        <div className="space-y-1.5 max-h-[72vh] overflow-y-auto pr-0.5">
          {runs.length === 0 && <div className="text-xs t-muted py-6 text-center">暂无历史回测记录</div>}
          {runs.map((r) => {
            const active = activeRun?.run_id === r.run_id;
            const ret = r.metrics?.total_return_pct ?? 0;
            const checked = compareIds.includes(r.run_id);
            return (
              <div
                key={r.run_id}
                onClick={() => {
                  setActiveRunId(r.run_id);
                  setCompareOpen(false);
                }}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    setActiveRunId(r.run_id);
                    setCompareOpen(false);
                  }
                }}
                className="p-2.5 rounded-lg cursor-pointer transition-colors space-y-1"
                style={{
                  background: active ? "var(--t-accent-soft)" : "var(--t-elevated)",
                  border: active ? "1px solid var(--t-accent-border)" : "1px solid var(--t-border)",
                }}
              >
                <div className="flex items-center justify-between gap-1">
                  <div className="flex items-center gap-1.5 min-w-0">
                    {r.status === "COMPLETED" && (
                      <input
                        type="checkbox"
                        aria-label={`选择对比 ${r.strategy_name || r.strategy_id}`}
                        checked={checked}
                        onClick={(e) => e.stopPropagation()}
                        onChange={() => toggleCompare(r.run_id)}
                      />
                    )}
                    <span className="text-xs font-medium t-strong truncate">{r.strategy_name || r.strategy_id}</span>
                  </div>
                  <button
                    type="button"
                    aria-label="删除回测"
                    onClick={(e) => {
                      e.stopPropagation();
                      void handleDelete(r.run_id);
                    }}
                    className="p-0.5 t-muted hover:t-up"
                  >
                    <Trash2 className="w-3 h-3" />
                  </button>
                </div>
                <div className="flex items-center justify-between text-[11px] mono">
                  <span className="t-muted">
                    {r.config.start_date} ~ {r.config.end_date}
                  </span>
                  {r.status === "COMPLETED" ? (
                    <span className={ret > 0 ? "t-up font-medium" : ret < 0 ? "t-down font-medium" : "t-muted"}>
                      {formatPct(ret)}
                    </span>
                  ) : (
                    <span className="t-badge-warn px-1 rounded text-[10px]">{r.status}</span>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </aside>

      {/* Main area: config + KPIs + charts + trades */}
      <section className="lg:col-span-9 space-y-3 min-w-0">
        <BacktestConfigPanel
          strategies={strategies}
          config={config}
          running={Boolean(runningJobId)}
          progressPct={progressPct}
          progressMessage={progressMessage}
          onChange={setConfig}
          onRun={() => void handleRun()}
          onCancel={() => void handleCancel()}
        />

        {compareOpen && compareRuns.length >= 2 ? (
          <BacktestComparePanel runs={compareRuns} onClose={() => setCompareOpen(false)} />
        ) : activeRun ? (
          activeRun.status === "FAILED" ? (
            <div className="t-card p-5 text-xs t-up">回测失败：{activeRun.error || "未知错误"}</div>
          ) : activeRun.status === "CANCELLED" ? (
            <div className="t-card p-5 text-xs t-muted">本次回测已由用户中止。</div>
          ) : (
            <>
              <BacktestMetricsGrid run={activeRun} />
              <BacktestCharts run={activeRun} />
              <BacktestTradesTable trades={activeRun.trades} />
            </>
          )
        ) : (
          <div className="t-card p-8 text-center text-xs t-muted space-y-2">
            <LineChart className="w-6 h-6 mx-auto opacity-50" />
            <div>选择非 live_only 的选股策略并点击「启动仿真回测」，即可在隔离进程中验证真实 A 股历史表现。</div>
          </div>
        )}
      </section>
    </div>
  );
};
