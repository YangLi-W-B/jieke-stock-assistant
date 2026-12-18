import React, { useMemo } from "react";
import type { EChartsCoreOption } from "echarts";
import { formatPct, formatYuan } from "../../shared/api/client";
import type { DailyBar, RealtimeQuote } from "../../shared/types/domain";
import { EChartBox } from "../../shared/ui/EChartBox";

interface Props {
  quote: RealtimeQuote | null;
  bars: DailyBar[];
  loading?: boolean;
}

export const StockChipsTab: React.FC<Props> = ({ quote, bars, loading }) => {
  const recent = useMemo(() => bars.slice(-20), [bars]);

  const metrics = useMemo(() => {
    if (recent.length === 0) return null;
    const highs = recent.map((b) => b.high);
    const lows = recent.map((b) => b.low);
    const max20 = Math.max(...highs);
    const min20 = Math.min(...lows);
    const completeAmounts = recent.every((b) => b.amount != null);
    const totalAmt = completeAmounts ? recent.reduce((acc, b) => acc + (b.amount ?? 0), 0) : null;
    const avgAmt = totalAmt == null ? null : totalAmt / recent.length;
    const totalVol = recent.reduce((acc, b) => acc + b.volume, 0);
    const vwap = totalAmt != null && totalVol > 0 ? totalAmt / totalVol : null;
    const curPrice = quote?.price ?? recent[recent.length - 1].close;
    const posPct = max20 > min20 ? ((curPrice - min20) / (max20 - min20)) * 100 : 50;
    return { max20, min20, avgAmt, vwap, posPct, curPrice };
  }, [recent, quote]);

  const amountOption = useMemo<EChartsCoreOption>(() => {
    const slice = recent.slice(-10);
    return {
      tooltip: {
        trigger: "axis",
        backgroundColor: "rgba(23,26,34,0.94)",
        borderColor: "rgba(255,255,255,0.12)",
        textStyle: { color: "#edf0f6", fontSize: 11 },
      },
      grid: { left: 48, right: 12, top: 16, bottom: 22 },
      xAxis: {
        type: "category",
        data: slice.map((b) => b.trade_date.slice(5)),
        axisLabel: { color: "#838b9c", fontSize: 10 },
      },
      yAxis: {
        type: "value",
        splitLine: { lineStyle: { color: "rgba(131,139,156,0.12)" } },
        axisLabel: {
          color: "#838b9c",
          fontSize: 10,
          formatter: (v: number) => `${(v / 1e8).toFixed(1)}亿`,
        },
      },
      series: [
        {
          name: "成交额",
          type: "bar",
          barMaxWidth: 20,
          data: slice.map((b) => ({
            value: b.amount,
            itemStyle: {
              color: b.change_pct >= 0 ? "rgba(223,90,102,0.8)" : "rgba(52,181,136,0.8)",
              borderRadius: [3, 3, 0, 0],
            },
          })),
        },
      ],
    };
  }, [recent]);

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-2.5">
        <div className="t-subtle p-3">
          <div className="text-[11px] t-muted">今日换手 / 量比</div>
          <div className="mono text-sm font-semibold t-strong mt-1">
            {quote?.turnover_rate !== null && quote?.turnover_rate !== undefined
              ? `${quote.turnover_rate.toFixed(2)}%`
              : "--"}
          </div>
          <div className="mono text-[11px] t-muted mt-0.5">
            量比 {quote?.volume_ratio !== null && quote?.volume_ratio !== undefined ? quote.volume_ratio.toFixed(2) : "--"}
          </div>
        </div>

        <div className="t-subtle p-3">
          <div className="text-[11px] t-muted">涨停 / 跌停价</div>
          <div className="mono text-sm font-semibold mt-1">
            <span className="t-up">{quote?.limit_up_price ? quote.limit_up_price.toFixed(2) : "--"}</span>
            <span className="t-muted mx-1">/</span>
            <span className="t-down">{quote?.limit_down_price ? quote.limit_down_price.toFixed(2) : "--"}</span>
          </div>
          <div className="mono text-[11px] t-muted mt-0.5">当日成交 {formatYuan(quote?.amount)}</div>
        </div>

        <div className="t-subtle p-3">
          <div className="text-[11px] t-muted">近 20 日区间</div>
          <div className="mono text-sm font-semibold t-strong mt-1">
            {metrics ? `${metrics.min20.toFixed(2)} ~ ${metrics.max20.toFixed(2)}` : "--"}
          </div>
          <div className="mono text-[11px] t-muted mt-0.5">
            {metrics ? `区间分位 ${metrics.posPct.toFixed(0)}%` : "需日线数据"}
          </div>
        </div>

        <div className="t-subtle p-3">
          <div className="text-[11px] t-muted">20 日均额 / 估算成本</div>
          <div className="mono text-sm font-semibold t-strong mt-1">
            {metrics ? formatYuan(metrics.avgAmt) : "--"}
          </div>
          <div className="mono text-[11px] t-muted mt-0.5">
            {metrics?.vwap != null ? `参考均价 ${metrics.vwap.toFixed(2)}` : "参考均价暂无数据"}
          </div>
        </div>
      </div>

      {recent.length > 0 ? (
        <div className="t-subtle p-3 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold t-strong">近 10 日量能与红绿柱分布</span>
            <span className="mono text-[11px] t-muted">
              最新收盘 {recent[recent.length - 1].close.toFixed(2)} ({formatPct(recent[recent.length - 1].change_pct)})
            </span>
          </div>
          <EChartBox option={amountOption} height={190} />
        </div>
      ) : loading ? (
        <div className="t-subtle p-6 text-center text-xs t-muted animate-pulse">
          正在载入近 20 日量价与筹码区间...
        </div>
      ) : (
        <div className="t-subtle p-6 text-center text-xs t-muted">
          暂无历史日线量价数据，回填日线后将自动计算筹码区间与 10 日量能分布。
        </div>
      )}
    </div>
  );
};
