import React, { useMemo } from "react";
import type { EChartsCoreOption } from "echarts";
import { GitCompare, X } from "lucide-react";
import { formatPct } from "../../shared/api/client";
import { EChartBox } from "../../shared/ui/EChartBox";
import type { BacktestRunRecord } from "../../shared/types/domain";

interface Props {
  runs: BacktestRunRecord[];
  onClose: () => void;
}

const PALETTE = ["#df5a66", "#6c93f4", "#34b588", "#d99b43"];

export const BacktestComparePanel: React.FC<Props> = ({ runs, onClose }) => {
  const chartOption = useMemo<EChartsCoreOption>(() => {
    const dateSet = new Set<string>();
    runs.forEach((r) => r.equity_curve.forEach((pt) => dateSet.add(pt.trade_date)));
    const dates = Array.from(dateSet).sort();

    const series = runs.map((r, idx) => {
      const lookup = new Map(r.equity_curve.map((pt) => [pt.trade_date, Number(((pt.equity - 1) * 100).toFixed(2))]));
      return {
        name: `${r.strategy_name} (${r.config.start_date.slice(2)})`,
        type: "line",
        showSymbol: false,
        connectNulls: true,
        lineStyle: { width: 2, color: PALETTE[idx % PALETTE.length] },
        itemStyle: { color: PALETTE[idx % PALETTE.length] },
        data: dates.map((d) => (lookup.has(d) ? lookup.get(d)! : null)),
      };
    });

    return {
      tooltip: { trigger: "axis" },
      legend: { top: 4, textStyle: { color: "#9aa3b2", fontSize: 11 } },
      grid: { left: 48, right: 20, top: 36, bottom: 26 },
      xAxis: { type: "category", data: dates, boundaryGap: false, axisLabel: { color: "#838b9c", fontSize: 10 } },
      yAxis: {
        type: "value",
        axisLabel: { color: "#838b9c", fontSize: 10, formatter: "{value}%" },
        splitLine: { lineStyle: { color: "rgba(148,163,184,0.12)" } },
      },
      series,
    };
  }, [runs]);

  return (
    <div className="space-y-3">
      <div className="t-card p-3.5 space-y-3">
        <div className="flex items-center justify-between t-hl-b pb-2">
          <div className="flex items-center gap-1.5 text-sm font-semibold t-strong">
            <GitCompare className="w-4 h-4" style={{ color: "var(--t-accent)" }} />
            <span>多回测绩效并排对比</span>
            <span className="text-xs t-muted font-normal">（已选 {runs.length} 条记录）</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="t-btn-soft px-2.5 py-1 text-xs inline-flex items-center gap-1"
          >
            <X className="w-3.5 h-3.5" />
            返回单条详情
          </button>
        </div>

        <EChartBox option={chartOption} height={280} />

        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="t-hl-b t-muted text-left">
                <th className="py-2 px-2">策略名称</th>
                <th className="py-2 px-2">区间</th>
                <th className="py-2 px-2 text-right">总收益</th>
                <th className="py-2 px-2 text-right">年化收益</th>
                <th className="py-2 px-2 text-right">超额 Alpha</th>
                <th className="py-2 px-2 text-right">最大回撤</th>
                <th className="py-2 px-2 text-right">夏普</th>
                <th className="py-2 px-2 text-right">胜率</th>
                <th className="py-2 px-2 text-right">换手率</th>
                <th className="py-2 px-2 text-right">成交笔数</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r, idx) => (
                <tr key={r.run_id} className="t-hl-b">
                  <td className="py-2 px-2 font-medium t-strong">
                    <span
                      className="inline-block w-2 h-2 rounded-full mr-1.5"
                      style={{ background: PALETTE[idx % PALETTE.length] }}
                    />
                    {r.strategy_name}
                  </td>
                  <td className="py-2 px-2 mono t-muted text-[11px]">
                    {r.config.start_date} ~ {r.config.end_date}
                  </td>
                  <td
                    className={`py-2 px-2 text-right mono font-medium ${
                      r.metrics.total_return_pct >= 0 ? "t-up" : "t-down"
                    }`}
                  >
                    {formatPct(r.metrics.total_return_pct)}
                  </td>
                  <td className="py-2 px-2 text-right mono t-strong">{formatPct(r.metrics.annual_return_pct)}</td>
                  <td
                    className={`py-2 px-2 text-right mono ${
                      r.metrics.excess_alpha_pct >= 0 ? "t-up" : "t-down"
                    }`}
                  >
                    {formatPct(r.metrics.excess_alpha_pct)}
                  </td>
                  <td className="py-2 px-2 text-right mono t-down">{r.metrics.max_drawdown_pct.toFixed(2)}%</td>
                  <td className="py-2 px-2 text-right mono t-strong">{r.metrics.sharpe_ratio.toFixed(2)}</td>
                  <td className="py-2 px-2 text-right mono t-muted">{r.metrics.win_rate_pct.toFixed(1)}%</td>
                  <td className="py-2 px-2 text-right mono t-muted">{r.metrics.turnover_rate_pct.toFixed(0)}%</td>
                  <td className="py-2 px-2 text-right mono t-muted">{r.metrics.total_trades}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
