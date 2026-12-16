import React, { useMemo } from "react";
import type { EChartsCoreOption } from "echarts";
import { EChartBox } from "../../shared/ui/EChartBox";
import type { BacktestRunRecord } from "../../shared/types/domain";

interface Props {
  run: BacktestRunRecord;
}

const MONTHS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12];

export const BacktestCharts: React.FC<Props> = ({ run }) => {
  const equityOption = useMemo<EChartsCoreOption>(() => {
    const dates = run.equity_curve.map((p) => p.trade_date);
    const strat = run.equity_curve.map((p) => Number(((p.equity - 1) * 100).toFixed(2)));
    const bench = run.equity_curve.map((p) => Number(((p.benchmark - 1) * 100).toFixed(2)));
    const dd = run.equity_curve.map((p) => p.drawdown_pct);

    return {
      tooltip: { trigger: "axis" },
      legend: { top: 4, textStyle: { color: "#9aa3b2", fontSize: 11 } },
      grid: [
        { left: 48, right: 20, top: 32, height: "54%" },
        { left: 48, right: 20, top: "72%", height: "20%" },
      ],
      xAxis: [
        { type: "category", data: dates, axisLabel: { show: false }, boundaryGap: false },
        { type: "category", gridIndex: 1, data: dates, axisLabel: { color: "#838b9c", fontSize: 10 }, boundaryGap: false },
      ],
      yAxis: [
        {
          type: "value",
          axisLabel: { color: "#838b9c", fontSize: 10, formatter: "{value}%" },
          splitLine: { lineStyle: { color: "rgba(148,163,184,0.12)" } },
        },
        {
          type: "value",
          gridIndex: 1,
          axisLabel: { color: "#838b9c", fontSize: 10, formatter: "{value}%" },
          splitLine: { lineStyle: { color: "rgba(148,163,184,0.10)" } },
        },
      ],
      series: [
        {
          name: "策略累计收益",
          type: "line",
          showSymbol: false,
          smooth: false,
          lineStyle: { width: 2, color: "#df5a66" },
          itemStyle: { color: "#df5a66" },
          data: strat,
        },
        {
          name: run.benchmark_is_synthetic ? "合成等权基准" : `基准 ${run.config.benchmark_code}`,
          type: "line",
          showSymbol: false,
          smooth: false,
          lineStyle: { width: 1.5, type: "dashed", color: "#6c93f4" },
          itemStyle: { color: "#6c93f4" },
          data: bench,
        },
        {
          name: "动态回撤",
          type: "line",
          xAxisIndex: 1,
          yAxisIndex: 1,
          showSymbol: false,
          lineStyle: { width: 1.2, color: "#34b588" },
          areaStyle: { color: "rgba(52, 181, 136, 0.18)" },
          data: dd,
        },
      ],
    };
  }, [run]);

  const monthlyMatrix = useMemo(() => {
    const byYear = new Map<number, Record<number, number>>();
    for (const c of run.monthly_returns) {
      const row = byYear.get(c.year) ?? {};
      row[c.month] = c.return_pct;
      byYear.set(c.year, row);
    }
    return Array.from(byYear.entries()).sort((a, b) => b[0] - a[0]);
  }, [run.monthly_returns]);

  return (
    <div className="space-y-3">
      <div className="t-card p-3">
        <div className="text-xs font-semibold t-strong mb-1">净值收益与回撤曲线</div>
        {run.equity_curve.length === 0 ? (
          <div className="py-10 text-center text-xs t-muted">暂无净值曲线数据</div>
        ) : (
          <EChartBox option={equityOption} height={310} />
        )}
      </div>

      {monthlyMatrix.length > 0 && (
        <div className="t-card p-3 overflow-x-auto">
          <div className="text-xs font-semibold t-strong mb-2">月度收益热力矩阵（%）</div>
          <table className="w-full text-[11px] mono">
            <thead>
              <tr className="t-hl-b t-muted">
                <th className="py-1.5 px-2 text-left">年份</th>
                {MONTHS.map((m) => (
                  <th key={m} className="py-1.5 px-1.5 text-center">
                    {m}月
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {monthlyMatrix.map(([year, row]) => (
                <tr key={year} className="t-hl-b">
                  <td className="py-1.5 px-2 font-semibold t-strong">{year}</td>
                  {MONTHS.map((m) => {
                    const val = row[m];
                    if (val == null) {
                      return (
                        <td key={m} className="py-1.5 px-1.5 text-center t-muted">
                          --
                        </td>
                      );
                    }
                    const intensity = Math.min(0.42, Math.abs(val) / 25 + 0.08);
                    const bg = val >= 0 ? `rgba(223, 90, 102, ${intensity})` : `rgba(52, 181, 136, ${intensity})`;
                    return (
                      <td
                        key={m}
                        className={`py-1.5 px-1.5 text-center rounded ${val >= 0 ? "t-up" : "t-down"}`}
                        style={{ background: bg }}
                      >
                        {val >= 0 ? "+" : ""}
                        {val.toFixed(1)}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
