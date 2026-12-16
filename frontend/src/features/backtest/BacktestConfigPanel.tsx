import React, { useState } from "react";
import { ChevronDown, ChevronUp, Loader2, Play, ShieldCheck, Square } from "lucide-react";
import type { BacktestConfig, StrategyRecord } from "../../shared/types/domain";

interface Props {
  strategies: StrategyRecord[];
  config: BacktestConfig;
  running: boolean;
  progressPct: number;
  progressMessage: string;
  onChange: (next: BacktestConfig) => void;
  onRun: () => void;
  onCancel: () => void;
}

const BENCHMARKS = [
  { code: "000300.SH", label: "沪深300 (000300.SH)" },
  { code: "000001.SH", label: "上证指数 (000001.SH)" },
  { code: "000905.SH", label: "中证500 (000905.SH)" },
  { code: "000852.SH", label: "中证1000 (000852.SH)" },
  { code: "399006.SZ", label: "创业板指 (399006.SZ)" },
];

export const BacktestConfigPanel: React.FC<Props> = ({
  strategies,
  config,
  running,
  progressPct,
  progressMessage,
  onChange,
  onRun,
  onCancel,
}) => {
  const [showFees, setShowFees] = useState(false);

  const selectedStrategy = strategies.find((s) => s.strategy_id === config.strategy_id);
  const patch = (p: Partial<BacktestConfig>) => onChange({ ...config, ...p });

  return (
    <div className="t-card p-3.5 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 t-hl-b pb-2.5">
        <div className="flex items-center gap-2">
          <ShieldCheck className="w-4 h-4" style={{ color: "var(--t-accent)" }} />
          <span className="text-sm font-semibold t-strong">A 股仿真回测配置</span>
          <span className="text-[11px] t-muted">严格 T+1 · 历史生效日涨跌停 · T+1 开盘百股撮合</span>
        </div>

        <div className="flex items-center gap-2">
          {running ? (
            <button
              type="button"
              onClick={onCancel}
              className="t-badge-up px-3 py-1.5 rounded-md text-xs font-medium inline-flex items-center gap-1.5"
            >
              <Square className="w-3.5 h-3.5" />
              立即中止
            </button>
          ) : (
            <button
              type="button"
              disabled={!config.strategy_id || Boolean(selectedStrategy?.live_only)}
              onClick={onRun}
              className="t-btn-primary px-3.5 py-1.5 text-xs inline-flex items-center gap-1.5 disabled:opacity-45"
            >
              <Play className="w-3.5 h-3.5" />
              启动仿真回测
            </button>
          )}
        </div>
      </div>

      {/* Primary parameters grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5 text-xs">
        <label className="space-y-1">
          <span className="t-muted block">绑定选股策略</span>
          <select
            value={config.strategy_id}
            onChange={(e) => patch({ strategy_id: e.target.value })}
            className="w-full rounded px-2 py-1.5 text-xs t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
          >
            {strategies.map((s) => (
              <option key={s.strategy_id} value={s.strategy_id} disabled={s.live_only}>
                {s.name} {s.live_only ? "（仅实盘，不可回测）" : ""}
              </option>
            ))}
          </select>
        </label>

        <label className="space-y-1">
          <span className="t-muted block">开始日期</span>
          <input
            type="date"
            value={config.start_date}
            onChange={(e) => patch({ start_date: e.target.value })}
            className="w-full rounded px-2 py-1.5 text-xs mono t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
          />
        </label>

        <label className="space-y-1">
          <span className="t-muted block">结束日期</span>
          <input
            type="date"
            value={config.end_date}
            onChange={(e) => patch({ end_date: e.target.value })}
            className="w-full rounded px-2 py-1.5 text-xs mono t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
          />
        </label>

        <label className="space-y-1">
          <span className="t-muted block">初始资金（元）</span>
          <input
            type="number"
            min={50000}
            step={50000}
            value={config.initial_cash}
            onChange={(e) => patch({ initial_cash: Math.max(10000, Number(e.target.value) || 1_000_000) })}
            className="w-full rounded px-2 py-1.5 text-xs mono t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
          />
        </label>

        <label className="space-y-1">
          <span className="t-muted block">调仓频率</span>
          <select
            value={config.rebalance_freq}
            onChange={(e) => patch({ rebalance_freq: e.target.value as BacktestConfig["rebalance_freq"] })}
            className="w-full rounded px-2 py-1.5 text-xs t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
          >
            <option value="EVERY_N_DAYS">持股 N 日轮换</option>
            <option value="WEEKLY">每周定期调仓</option>
            <option value="DAILY">每日滚动调仓</option>
          </select>
        </label>

        <label className="space-y-1">
          <span className="t-muted block">持股周期（交易日）</span>
          <input
            type="number"
            min={1}
            max={120}
            value={config.holding_days}
            onChange={(e) => patch({ holding_days: Math.max(1, Math.min(120, Number(e.target.value) || 5)) })}
            className="w-full rounded px-2 py-1.5 text-xs mono t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
          />
        </label>

        <label className="space-y-1">
          <span className="t-muted block">最大持股数 / 权重</span>
          <div className="flex gap-1.5">
            <input
              type="number"
              min={1}
              max={30}
              value={config.max_positions}
              onChange={(e) => patch({ max_positions: Math.max(1, Math.min(30, Number(e.target.value) || 5)) })}
              className="w-16 rounded px-2 py-1.5 text-xs mono t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            />
            <select
              value={config.position_sizing}
              onChange={(e) => patch({ position_sizing: e.target.value as BacktestConfig["position_sizing"] })}
              className="flex-1 rounded px-2 py-1.5 text-xs t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            >
              <option value="EQUAL">等权分配</option>
              <option value="SCORE_WEIGHTED">按评分加权</option>
            </select>
          </div>
        </label>

        <label className="space-y-1">
          <span className="t-muted block">对比基准</span>
          <select
            value={config.benchmark_code}
            onChange={(e) => patch({ benchmark_code: e.target.value })}
            className="w-full rounded px-2 py-1.5 text-xs t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
          >
            {BENCHMARKS.map((b) => (
              <option key={b.code} value={b.code}>
                {b.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      {/* Risk controls & Market timing bar */}
      <div className="t-subtle px-3 py-2 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
        <label className="inline-flex items-center gap-1.5 t-muted">
          止损 %
          <input
            type="number"
            min={0}
            max={50}
            step={1}
            value={config.stop_loss_pct != null ? Math.round(config.stop_loss_pct * 100) : ""}
            placeholder="不限"
            onChange={(e) =>
              patch({ stop_loss_pct: e.target.value === "" ? null : Math.max(0, Number(e.target.value)) / 100 })
            }
            className="w-14 rounded px-1.5 py-1 text-xs mono t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-surface)" }}
          />
        </label>

        <label className="inline-flex items-center gap-1.5 t-muted">
          止盈 %
          <input
            type="number"
            min={0}
            max={200}
            step={1}
            value={config.take_profit_pct != null ? Math.round(config.take_profit_pct * 100) : ""}
            placeholder="不限"
            onChange={(e) =>
              patch({ take_profit_pct: e.target.value === "" ? null : Math.max(0, Number(e.target.value)) / 100 })
            }
            className="w-14 rounded px-1.5 py-1 text-xs mono t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-surface)" }}
          />
        </label>

        <label className="inline-flex items-center gap-1.5 t-muted">
          移动止盈回撤 %
          <input
            type="number"
            min={0}
            max={50}
            step={1}
            value={config.trailing_stop_pct != null ? Math.round(config.trailing_stop_pct * 100) : ""}
            placeholder="关闭"
            onChange={(e) =>
              patch({ trailing_stop_pct: e.target.value === "" ? null : Math.max(0, Number(e.target.value)) / 100 })
            }
            className="w-14 rounded px-1.5 py-1 text-xs mono t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-surface)" }}
          />
        </label>

        <label className="inline-flex items-center gap-1.5 t-strong cursor-pointer">
          <input
            type="checkbox"
            checked={config.market_timing_enabled}
            onChange={(e) => patch({ market_timing_enabled: e.target.checked })}
          />
          大盘择时风控
        </label>

        {config.market_timing_enabled && (
          <div className="inline-flex items-center gap-1.5">
            <span className="t-muted">基准跌破</span>
            <select
              value={config.market_timing_ma}
              onChange={(e) => patch({ market_timing_ma: Number(e.target.value) as 20 | 60 })}
              className="rounded px-1.5 py-0.5 text-xs mono t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-surface)" }}
            >
              <option value={20}>MA20</option>
              <option value={60}>MA60</option>
            </select>
            <select
              value={config.market_timing_action}
              onChange={(e) => patch({ market_timing_action: e.target.value as "EMPTY" | "HALF" })}
              className="rounded px-1.5 py-0.5 text-xs t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-surface)" }}
            >
              <option value="EMPTY">自动空仓</option>
              <option value="HALF">降仓至 50%</option>
            </select>
          </div>
        )}

        <button
          type="button"
          onClick={() => setShowFees((v) => !v)}
          className="ml-auto text-[11px] t-muted hover:t-strong inline-flex items-center gap-1"
        >
          税费与滑点
          {showFees ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
        </button>
      </div>

      {showFees && (
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs pt-1">
          <label className="space-y-1">
            <span className="t-muted block">佣金率（默认 0.00025）</span>
            <input
              type="number"
              step="0.00005"
              value={config.commission_rate}
              onChange={(e) => patch({ commission_rate: Math.max(0, Number(e.target.value) || 0) })}
              className="w-full rounded px-2 py-1 text-xs mono t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            />
          </label>
          <label className="space-y-1">
            <span className="t-muted block">最低佣金（元）</span>
            <input
              type="number"
              step="1"
              value={config.min_commission}
              onChange={(e) => patch({ min_commission: Math.max(0, Number(e.target.value) || 0) })}
              className="w-full rounded px-2 py-1 text-xs mono t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            />
          </label>
          <label className="space-y-1">
            <span className="t-muted block">卖出印花税（默认 0.0005）</span>
            <input
              type="number"
              step="0.0001"
              value={config.stamp_duty_rate}
              onChange={(e) => patch({ stamp_duty_rate: Math.max(0, Number(e.target.value) || 0) })}
              className="w-full rounded px-2 py-1 text-xs mono t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            />
          </label>
          <label className="space-y-1">
            <span className="t-muted block">滑点（bps，5=0.05%）</span>
            <input
              type="number"
              step="1"
              value={config.slippage_bps}
              onChange={(e) => patch({ slippage_bps: Math.max(0, Number(e.target.value) || 0) })}
              className="w-full rounded px-2 py-1 text-xs mono t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            />
          </label>
        </div>
      )}

      {/* Live progress bar */}
      {running && (
        <div className="space-y-1.5 pt-1">
          <div className="flex items-center justify-between text-xs">
            <span className="inline-flex items-center gap-1.5 t-strong">
              <Loader2 className="w-3.5 h-3.5 animate-spin" style={{ color: "var(--t-accent)" }} />
              {progressMessage || "回测执行中..."}
            </span>
            <span className="mono t-muted">{progressPct.toFixed(0)}%</span>
          </div>
          <div className="w-full h-1.5 rounded-full overflow-hidden" style={{ background: "var(--t-elevated)" }}>
            <div
              className="h-full transition-all duration-300"
              style={{ width: `${Math.min(100, Math.max(4, progressPct))}%`, background: "var(--t-accent)" }}
            />
          </div>
        </div>
      )}
    </div>
  );
};
