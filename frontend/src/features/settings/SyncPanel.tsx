import React, { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Database, Download, Square } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { wsClient } from "../../shared/api/wsClient";
import { useUiStore } from "../../shared/store/useUiStore";

interface SyncStatusResponse {
  running: boolean;
  last_sync: Record<string, unknown>;
  coverage: {
    stocks_count: number;
    daily_bars: {
      rows: number;
      min_date: string | null;
      max_date: string | null;
      covered_stocks?: number;
      full_market_max_date?: string | null;
      full_market_stock_count?: number;
      latest_date_stock_count?: number;
      lagging_stocks?: number;
    };
    sector_quotes: { rows: number; min_date: string | null; max_date: string | null };
    news_count: number;
  };
}

const SYNC_STATUS_LABELS: Record<string, string> = {
  running: "同步中",
  completed: "已完成",
  partial: "部分完成",
  cancelled: "已中止",
  failed: "执行失败",
  idle: "空闲",
};

export const SyncPanel: React.FC = () => {
  const showToast = useUiStore((s) => s.showToast);
  const [years, setYears] = useState(3);
  const [limitCodes, setLimitCodes] = useState(50);
  const [liveProgress, setLiveProgress] = useState<Record<string, unknown> | null>(null);

  const query = useQuery({
    queryKey: ["sync", "status"],
    queryFn: () => apiRequest<SyncStatusResponse>("/api/sync/status"),
    refetchInterval: 10_000,
  });

  useEffect(() => {
    const unsub = wsClient.subscribe("sync.progress", (msg) => {
      setLiveProgress(msg.payload);
      if (msg.payload?.status === "completed" || msg.payload?.status === "cancelled") {
        query.refetch();
      }
    });
    return () => unsub();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const progress = liveProgress ?? query.data?.last_sync ?? {};
  const isRunning = Boolean(query.data?.running || liveProgress?.status === "running");
  const percent = typeof progress?.percent === "number" ? progress.percent : 0;
  const cov = query.data?.coverage;

  const triggerSync = async (mode: "stock_basic" | "backfill" | "fundamentals" | "sector_history") => {
    try {
      await apiRequest("/api/sync/trigger", {
        method: "POST",
        body: JSON.stringify({ mode, years, limit_codes: limitCodes }),
      });
      showToast(mode === "stock_basic" ? "已启动全 A 基础列表同步" : "已启动历史日线断点续传回填");
      query.refetch();
    } catch {
      showToast("启动同步任务失败");
    }
  };

  const cancelSync = async () => {
    try {
      wsClient.cancel("sync");
      await apiRequest("/api/sync/cancel", { method: "POST" });
      showToast("已发送停止同步指令");
      query.refetch();
    } catch {
      showToast("取消同步失败");
    }
  };

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="t-card p-3.5">
          <div className="text-[11px] t-muted">已收录股票</div>
          <div className="mono text-xl font-semibold t-strong mt-1">
            {cov?.stocks_count ?? 0}
          </div>
          <div className="text-[11px] t-muted mt-0.5">只 A 股标的</div>
        </div>
        <div className="t-card p-3.5">
          <div className="text-[11px] t-muted">本地日线行情</div>
          <div className="mono text-xl font-semibold t-strong mt-1">
            {(cov?.daily_bars.rows ?? 0).toLocaleString("zh-CN")}
          </div>
          <div className="text-[11px] t-muted mt-0.5 mono">
            {cov?.daily_bars.min_date && (cov?.daily_bars.full_market_max_date || cov?.daily_bars.max_date)
              ? `${cov.daily_bars.min_date} ~ ${cov.daily_bars.full_market_max_date || cov.daily_bars.max_date}`
              : "尚无回填记录"}
          </div>
          {cov?.daily_bars.max_date &&
            cov?.daily_bars.full_market_max_date &&
            cov.daily_bars.max_date !== cov.daily_bars.full_market_max_date && (
              <div className="text-[10px] mt-0.5 mono" style={{ color: "var(--t-warn)" }}>
                全市场对齐至 {cov.daily_bars.full_market_max_date} · 约{" "}
                {(cov.daily_bars.lagging_stocks ?? 0).toLocaleString("zh-CN")} 只待补至 {cov.daily_bars.max_date}
              </div>
            )}
        </div>
        <div className="t-card p-3.5">
          <div className="text-[11px] t-muted">板块轮动快照</div>
          <div className="mono text-xl font-semibold t-strong mt-1">
            {cov?.sector_quotes.rows ?? 0}
          </div>
          <div className="text-[11px] t-muted mt-0.5 mono">
            {cov?.sector_quotes.max_date ? `最新 ${cov.sector_quotes.max_date}` : "盘中自动累计"}
          </div>
        </div>
        <div className="t-card p-3.5">
          <div className="text-[11px] t-muted">已归档资讯</div>
          <div className="mono text-xl font-semibold t-strong mt-1">
            {cov?.news_count ?? 0}
          </div>
          <div className="text-[11px] t-muted mt-0.5">条快讯 / 公告</div>
        </div>
      </div>

      <div className="t-card p-4 space-y-4">
        <div>
          <h2 className="text-sm font-semibold t-strong">本地行情库同步与历史回填</h2>
          <p className="text-xs t-muted mt-0.5">
            支持断点续传的历史日线回填，供 K 线复盘、策略选股与回测本地高速读取
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <button
            onClick={() => triggerSync("stock_basic")}
            disabled={Boolean(isRunning)}
            className="t-btn-soft px-3 py-1.5 text-xs flex items-center gap-1.5 disabled:opacity-50"
          >
            <Database className="w-3.5 h-3.5" />
            <span>同步全 A 股票列表</span>
          </button>

          <div className="flex items-center gap-2 text-xs">
            <span className="t-muted">回填区间</span>
            <select
              value={years}
              onChange={(e) => setYears(Number(e.target.value))}
              className="t-subtle px-2 py-1 text-xs"
            >
              <option value={1}>近 1 年</option>
              <option value={3}>近 3 年</option>
              <option value={5}>近 5 年</option>
            </select>
            <span className="t-muted">单批标的数</span>
            <select
              value={limitCodes}
              onChange={(e) => setLimitCodes(Number(e.target.value))}
              className="t-subtle px-2 py-1 text-xs"
            >
              <option value={20}>20 只（快速体验）</option>
              <option value={50}>50 只</option>
              <option value={200}>200 只</option>
              <option value={0}>全部待同步（限速）</option>
            </select>
          </div>

          <button
            onClick={() => triggerSync("backfill")}
            disabled={Boolean(isRunning)}
            className="t-btn-primary px-3.5 py-1.5 text-xs flex items-center gap-1.5 disabled:opacity-50"
          >
            <Download className="w-3.5 h-3.5" />
            <span>开始历史日线回填</span>
          </button>
          <button
            onClick={() => triggerSync("fundamentals")}
            disabled={Boolean(isRunning)}
            className="t-btn-soft px-3.5 py-1.5 text-xs disabled:opacity-50"
          >
            回填财报与历史估值
          </button>
          <button
            onClick={() => triggerSync("sector_history")}
            disabled={Boolean(isRunning)}
            className="t-btn-soft px-3.5 py-1.5 text-xs disabled:opacity-50"
          >
            回填板块轮动样本
          </button>

          {isRunning && (
            <button
              onClick={cancelSync}
              className="t-badge-up px-3 py-1.5 rounded-lg text-xs flex items-center gap-1"
            >
              <Square className="w-3 h-3" />
              <span>停止任务</span>
            </button>
          )}
        </div>

        {progress && Object.keys(progress).length > 0 && (
          <div className="t-subtle p-3 space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="t-strong font-medium">
                任务状态：{SYNC_STATUS_LABELS[String(progress.status ?? "idle")] ?? String(progress.status ?? "空闲")}
                {progress.current_code ? ` · 正在处理 ${String(progress.current_code)}` : ""}
                {typeof progress.remaining === "number" ? ` · 待补 ${progress.remaining} 只` : ""}
              </span>
              <span className="mono t-muted">
                {typeof progress.done === "number" && typeof progress.total === "number"
                  ? `${progress.done} / ${progress.total} (${percent}%)`
                  : typeof progress.count === "number"
                  ? `已同步 ${progress.count} 条`
                  : ""}
              </span>
            </div>
            {isRunning && (
              <div className="h-1.5 rounded-full overflow-hidden" style={{ background: "var(--t-surface)" }}>
                <div
                  className="h-full transition-all duration-300"
                  style={{ width: `${Math.min(100, Math.max(4, percent))}%`, background: "var(--t-accent)" }}
                />
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
