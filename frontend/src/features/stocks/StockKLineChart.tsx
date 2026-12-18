import React, { useMemo } from "react";
import type { EChartsCoreOption } from "echarts";
import { History } from "lucide-react";
import type { DailyBar, IntradayPoint } from "../../shared/types/domain";
import { EChartBox } from "../../shared/ui/EChartBox";

interface Props {
  period: "daily" | "intraday";
  onPeriodChange: (p: "daily" | "intraday") => void;
  adjust: "qfq" | "none";
  onAdjustChange: (a: "qfq" | "none") => void;
  bars: DailyBar[];
  intradayPoints: IntradayPoint[];
  loading?: boolean;
  onOpenTimeMachine?: () => void;
}

function calcMA(closes: number[], dayCount: number): Array<number | null> {
  const result: Array<number | null> = [];
  for (let i = 0; i < closes.length; i++) {
    if (i < dayCount - 1) {
      result.push(null);
      continue;
    }
    let sum = 0;
    for (let j = 0; j < dayCount; j++) sum += closes[i - j];
    result.push(Number((sum / dayCount).toFixed(2)));
  }
  return result;
}

export const StockKLineChart: React.FC<Props> = ({
  period,
  onPeriodChange,
  adjust,
  onAdjustChange,
  bars,
  intradayPoints,
  loading = false,
  onOpenTimeMachine,
}) => {
  const dailyOption = useMemo<EChartsCoreOption>(() => {
    const dates = bars.map((b) => b.trade_date);
    // ECharts candlestick data order: [open, close, lowest, highest]
    const kData = bars.map((b) => [b.open, b.close, b.low, b.high]);
    const closes = bars.map((b) => b.close);
    const ma5 = calcMA(closes, 5);
    const ma10 = calcMA(closes, 10);
    const ma20 = calcMA(closes, 20);
    const vols = bars.map((b) => ({
      value: b.volume,
      itemStyle: { color: b.close >= b.open ? "rgba(223,90,102,0.72)" : "rgba(52,181,136,0.72)" },
    }));

    return {
      animation: false,
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "cross" },
        backgroundColor: "rgba(23,26,34,0.95)",
        borderColor: "rgba(255,255,255,0.12)",
        textStyle: { color: "#edf0f6", fontSize: 11 },
      },
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      legend: {
        top: 2,
        left: 8,
        textStyle: { color: "#838b9c", fontSize: 10 },
        itemWidth: 10,
        itemHeight: 6,
        data: ["MA5", "MA10", "MA20"],
      },
      grid: [
        { left: 48, right: 28, top: 28, height: "58%" },
        { left: 48, right: 28, top: "74%", height: "18%" },
      ],
      xAxis: [
        {
          type: "category",
          data: dates,
          boundaryGap: true,
          axisLine: { lineStyle: { color: "rgba(131,139,156,0.25)" } },
          axisLabel: { show: false },
          axisTick: { show: false },
        },
        {
          type: "category",
          gridIndex: 1,
          data: dates,
          boundaryGap: true,
          axisLine: { lineStyle: { color: "rgba(131,139,156,0.25)" } },
          axisLabel: { color: "#838b9c", fontSize: 10 },
        },
      ],
      yAxis: [
        {
          scale: true,
          splitLine: { lineStyle: { color: "rgba(131,139,156,0.12)" } },
          axisLabel: { color: "#838b9c", fontSize: 10 },
        },
        {
          scale: true,
          gridIndex: 1,
          splitNumber: 2,
          axisLabel: { show: false },
          axisLine: { show: false },
          axisTick: { show: false },
          splitLine: { show: false },
        },
      ],
      dataZoom: [
        { type: "inside", xAxisIndex: [0, 1], start: Math.max(0, 100 - Math.round((65 / Math.max(1, dates.length)) * 100)), end: 100 },
      ],
      series: [
        {
          name: "日K",
          type: "candlestick",
          data: kData,
          itemStyle: {
            color: "#df5a66",
            color0: "#34b588",
            borderColor: "#df5a66",
            borderColor0: "#34b588",
          },
        },
        { name: "MA5", type: "line", data: ma5, smooth: true, showSymbol: false, lineStyle: { width: 1.2, color: "#e8b959" } },
        { name: "MA10", type: "line", data: ma10, smooth: true, showSymbol: false, lineStyle: { width: 1.2, color: "#6c93f4" } },
        { name: "MA20", type: "line", data: ma20, smooth: true, showSymbol: false, lineStyle: { width: 1.2, color: "#c084fc" } },
        { name: "成交量", type: "bar", xAxisIndex: 1, yAxisIndex: 1, data: vols },
      ],
    };
  }, [bars]);

  const intradayOption = useMemo<EChartsCoreOption>(() => {
    const times = intradayPoints.map((p) => p.time);
    const prices = intradayPoints.map((p) => p.price);
    const avgs = intradayPoints.map((p) => p.avg_price ?? null);
    const vols = intradayPoints.map((p, idx) => {
      const prev = idx > 0 ? intradayPoints[idx - 1].price : p.price;
      return {
        value: p.volume,
        itemStyle: { color: p.price >= prev ? "rgba(223,90,102,0.68)" : "rgba(52,181,136,0.68)" },
      };
    });

    return {
      animation: false,
      tooltip: {
        trigger: "axis",
        backgroundColor: "rgba(23,26,34,0.95)",
        borderColor: "rgba(255,255,255,0.12)",
        textStyle: { color: "#edf0f6", fontSize: 11 },
      },
      grid: [
        { left: 48, right: 14, top: 18, height: "60%" },
        { left: 48, right: 14, top: "74%", height: "18%" },
      ],
      xAxis: [
        { type: "category", data: times, axisLabel: { show: false }, axisTick: { show: false } },
        { type: "category", gridIndex: 1, data: times, axisLabel: { color: "#838b9c", fontSize: 10 } },
      ],
      yAxis: [
        { scale: true, splitLine: { lineStyle: { color: "rgba(131,139,156,0.12)" } }, axisLabel: { color: "#838b9c", fontSize: 10 } },
        { gridIndex: 1, axisLabel: { show: false }, splitLine: { show: false } },
      ],
      series: [
        {
          name: "分时价",
          type: "line",
          data: prices,
          showSymbol: false,
          lineStyle: { width: 1.6, color: "#6c93f4" },
          areaStyle: { color: "rgba(108,147,244,0.12)" },
        },
        {
          name: "均价",
          type: "line",
          data: avgs,
          showSymbol: false,
          lineStyle: { width: 1.1, color: "#e8b959", type: "dashed" },
        },
        { name: "量", type: "bar", xAxisIndex: 1, yAxisIndex: 1, data: vols },
      ],
    };
  }, [intradayPoints]);

  const isEmpty = period === "daily" ? bars.length === 0 : intradayPoints.length === 0;

  return (
    <div className="t-card p-3 space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1 p-0.5 rounded-lg" style={{ background: "var(--t-elevated)" }}>
          <button
            onClick={() => onPeriodChange("daily")}
            className={`px-2.5 py-1 rounded-md text-xs font-medium transition ${
              period === "daily" ? "t-btn-primary" : "t-muted hover:t-strong"
            }`}
          >
            日 K
          </button>
          <button
            onClick={() => onPeriodChange("intraday")}
            className={`px-2.5 py-1 rounded-md text-xs font-medium transition ${
              period === "intraday" ? "t-btn-primary" : "t-muted hover:t-strong"
            }`}
          >
            分时
          </button>
        </div>

        <div className="flex items-center gap-2">
          {period === "daily" && (
            <div className="flex items-center gap-1 text-[11px]">
              {(
                [
                  ["qfq", "前复权"],
                  ["none", "不复权"],
                ] as const
              ).map(([k, label]) => (
                <button
                  key={k}
                  onClick={() => onAdjustChange(k)}
                  className={`px-2 py-0.5 rounded ${
                    adjust === k ? "t-badge-accent font-medium" : "t-muted hover:t-strong"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          )}
          {onOpenTimeMachine && (
            <button
              type="button"
              onClick={onOpenTimeMachine}
              className="t-btn-soft px-2 py-1 rounded-md text-[11px] flex items-center gap-1 font-medium"
              title="跳转到 K 线时光机检索历史分身与概率扇形"
            >
              <History className="w-3 h-3" style={{ color: "var(--t-accent)" }} />
              <span>找历史分身</span>
            </button>
          )}
        </div>
      </div>

      {loading && isEmpty ? (
        <div className="h-[260px] flex items-center justify-center text-xs t-muted t-subtle animate-pulse">
          正在载入行情走势...
        </div>
      ) : isEmpty ? (
        <div className="h-[260px] flex items-center justify-center text-xs t-muted t-subtle px-4 text-center">
          {period === "daily"
            ? "暂无历史日线数据，可在系统设置中回填历史日线"
            : "盘后/非交易时段或当前行情源暂未返回今日分时数据，可切换「日 K」查看走势"}
        </div>
      ) : (
        <EChartBox option={period === "daily" ? dailyOption : intradayOption} height={275} />
      )}
    </div>
  );
};
