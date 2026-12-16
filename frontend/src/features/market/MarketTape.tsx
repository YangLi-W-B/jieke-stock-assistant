import React from "react";
import { formatPct, formatYuan } from "../../shared/api/client";
import type { LayoutMode, MarketDataStatus, MarketOverview } from "../../shared/types/domain";
import { Sparkline } from "../../shared/ui/Sparkline";
import { marketDataLabel } from "./marketDataStatus";

interface Props {
  overview: MarketOverview | null;
  layout?: LayoutMode;
  loading?: boolean;
}

const SESSION_LABELS: Record<string, string> = {
  PRE: "盘前准备",
  AUCTION: "集合竞价",
  INTRADAY: "盘中交易",
  NOON_BREAK: "午间休市",
  POST: "盘后复盘",
  CLOSED: "休市",
};

function displayCount(value?: number | null, status?: MarketDataStatus | null): string {
  if (value == null || status?.state === "missing") return "—";
  if (status?.state === "estimated") return `约 ${value}`;
  if (status?.state === "partial") return `已见 ${value}`;
  return String(value);
}

export const MarketTape: React.FC<Props> = ({ overview, layout = "compact", loading = false }) => {
  if (loading && !overview) {
    return (
      <div className="t-card px-4 py-3 text-xs t-muted animate-pulse">
        正在载入大盘指数与盘面脉搏...
      </div>
    );
  }

  if (!overview) {
    return (
      <div className="t-card px-4 py-3 text-xs t-muted">
        暂无大盘快照数据，请稍候或在系统设置中检查行情数据源。
      </div>
    );
  }

  const totalBreadth = Math.max(1, overview.up_count + overview.down_count + overview.flat_count);
  const upWidth = Math.round((overview.up_count / totalBreadth) * 100);
  const breadth = overview.breadth_status;
  const hasBreadth = breadth?.state !== "missing";
  const amount = overview.amount_status?.state === "missing" ? null : overview.total_amount;
  const amountLabel = overview.amount_status?.state === "estimated" ? "样本成交额" : "两市成交额";
  const pool = overview.pool_status;
  const statusRow = (
    <div className="w-full flex flex-wrap gap-x-4 gap-y-1 text-[11px] t-muted">
      {overview.index_status && <span>指数 {marketDataLabel(overview.index_status)}</span>}
      {breadth && <span>市场广度 {marketDataLabel(breadth)}</span>}
      {overview.amount_status && <span>{amountLabel} {marketDataLabel(overview.amount_status)}</span>}
      {pool && Object.entries(pool).map(([key, status]) => (
        <span key={key}>{({ SEALED: "涨停", BROKEN: "炸板", LIMIT_DOWN: "跌停" })[key as keyof typeof pool]} {marketDataLabel(status)}</span>
      ))}
    </div>
  );
  const scoreBadgeClass =
    overview.sentiment_score >= 65
      ? "t-badge-up"
      : overview.sentiment_score <= 35
      ? "t-badge-down"
      : "t-badge-accent";

  if (layout === "compact") {
    return (
      <section className="t-card px-3 py-2 flex flex-wrap items-center gap-x-4 gap-y-2">
        {/* Core 6 A-share indices */}
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 flex-1 min-w-0">
          {overview.indices.length === 0 ? (
            <span className="text-xs t-muted">指数等待刷新</span>
          ) : (
            overview.indices.map((idx) => {
              const isUp = idx.change_pct >= 0;
              return (
                <div key={idx.code} className="flex items-center gap-2 pr-3 t-hl-r last:border-r-0">
                  <div className="leading-tight">
                    <div className="text-[11px] t-muted">{idx.name}</div>
                    <div className="flex items-baseline gap-1.5">
                      <span className="mono text-[13px] font-semibold t-strong">
                        {idx.price.toFixed(2)}
                      </span>
                      <span className={`mono text-[11px] font-medium ${isUp ? "t-up" : "t-down"}`}>
                        {formatPct(idx.change_pct)}
                      </span>
                    </div>
                  </div>
                  <Sparkline points={idx.sparkline ?? []} isUp={isUp} width={36} height={15} />
                </div>
              );
            })
          )}
        </div>

        {/* Market pulse summary chips */}
        <div className="flex flex-wrap items-center gap-3 text-[11px] shrink-0">
          <div className="flex items-center gap-1">
            <span className="t-muted">{amountLabel}</span>
            <span className="mono font-semibold t-strong">{formatYuan(amount)}</span>
          </div>
          <div className="flex items-center gap-1">
            <span className="t-muted">涨跌</span>
            <span className="mono font-medium t-up">{displayCount(overview.up_count, breadth)}</span>
            <span className="t-muted">/</span>
            <span className="mono font-medium t-down">{displayCount(overview.down_count, breadth)}</span>
          </div>
          <div className="flex items-center gap-1">
            <span className="t-muted">涨跌停</span>
            <span className="mono font-medium t-up">{displayCount(overview.limit_up_count, pool?.SEALED)}</span>
            <span className="t-muted">/</span>
            <span className="mono font-medium t-down">{displayCount(overview.limit_down_count, pool?.LIMIT_DOWN)}</span>
          </div>
          <span className={`px-2 py-0.5 rounded-full font-medium mono ${scoreBadgeClass}`}>
            {hasBreadth ? `情绪 ${overview.sentiment_score} · ${overview.sentiment_label}` : "情绪暂无数据"}
          </span>
          <span className="px-2 py-0.5 rounded text-[10px] t-subtle t-muted">
            {SESSION_LABELS[overview.session] ?? overview.session}
          </span>
        </div>
        {statusRow}
      </section>
    );
  }

  // Editorial layout: airy index cards + market breadth summary
  return (
    <section className="space-y-3">
      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-2.5">
        {overview.indices.map((idx) => {
          const isUp = idx.change_pct >= 0;
          return (
            <div key={idx.code} className="t-card p-3 flex flex-col justify-between gap-2">
              <div className="flex items-center justify-between">
                <span className="text-xs t-muted font-medium">{idx.name}</span>
                <span className={`mono text-xs font-semibold ${isUp ? "t-up" : "t-down"}`}>
                  {formatPct(idx.change_pct)}
                </span>
              </div>
              <div className="flex items-end justify-between gap-2">
                <div>
                  <div className="mono text-lg font-semibold t-strong leading-none">
                    {idx.price.toFixed(2)}
                  </div>
                  <div className="text-[11px] t-muted mt-1 mono">额 {formatYuan(idx.amount)}</div>
                </div>
                <Sparkline points={idx.sparkline ?? []} isUp={isUp} width={48} height={20} />
              </div>
            </div>
          );
        })}
      </div>

      <div className="t-card px-4 py-3 flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-wrap items-center gap-6">
          <div>
            <div className="text-[11px] t-muted">{amountLabel}</div>
            <div className="mono text-base font-semibold t-strong">{formatYuan(amount)}</div>
          </div>
          <div>
            <div className="text-[11px] t-muted">上涨 / 下跌 / 平盘</div>
            <div className="mono text-sm font-medium flex items-center gap-1.5">
              <span className="t-up">{displayCount(overview.up_count, breadth)}</span>
              <span className="t-muted">/</span>
              <span className="t-down">{displayCount(overview.down_count, breadth)}</span>
              <span className="t-muted">/</span>
              <span className="t-muted">{displayCount(overview.flat_count, breadth)}</span>
            </div>
          </div>
          <div>
            <div className="text-[11px] t-muted">涨停 / 跌停 / 炸板</div>
            <div className="mono text-sm font-medium flex items-center gap-1.5">
              <span className="t-up">{displayCount(overview.limit_up_count, pool?.SEALED)}</span>
              <span className="t-muted">/</span>
              <span className="t-down">{displayCount(overview.limit_down_count, pool?.LIMIT_DOWN)}</span>
              <span className="t-muted">/</span>
              <span className="t-muted">{displayCount(overview.broken_board_count, pool?.BROKEN)}</span>
            </div>
          </div>
          <div>
            <div className="text-[11px] t-muted">最高连板</div>
            <div className="mono text-sm font-semibold t-up">
              {overview.max_consecutive_boards == null ? "未知" : `${overview.max_consecutive_boards} 板`}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-3 min-w-[220px]">
          <div className="flex-1">
            <div className="flex items-center justify-between text-[11px] mb-1">
              <span className="t-muted">市场广度</span>
              <span className="mono t-up">{hasBreadth ? `${upWidth}% 上涨` : "暂无数据"}</span>
            </div>
            {hasBreadth && <div className="h-1.5 rounded-full overflow-hidden flex" style={{ background: "var(--t-elevated)" }}>
              <div style={{ width: `${upWidth}%`, background: "var(--t-up)" }} />
              <div style={{ width: `${100 - upWidth}%`, background: "var(--t-down)" }} />
            </div>}
          </div>
          <span className={`px-2.5 py-1 rounded-full text-xs font-medium mono ${scoreBadgeClass}`}>
            {hasBreadth ? `${overview.sentiment_score} · ${overview.sentiment_label}` : "情绪暂无数据"}
          </span>
        </div>
        {statusRow}
      </div>
    </section>
  );
};
