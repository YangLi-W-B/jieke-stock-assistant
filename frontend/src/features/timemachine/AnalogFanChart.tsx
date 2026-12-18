import React, { useMemo } from "react";
import type { EChartsCoreOption } from "echarts";
import { useUiStore } from "../../shared/store/useUiStore";
import { EChartBox } from "../../shared/ui/EChartBox";
import type { AnalogBarPoint, AnalogCaseItem, FanSeries } from "./types";

interface Props {
  queryBars: AnalogBarPoint[];
  matchWindowStartIdx: number;
  fan: FanSeries;
  cases: AnalogCaseItem[];
  horizon: number;
  highlightedCaseId: string | null;
  loading?: boolean;
}

function calcMA(values: number[], dayCount: number): Array<number | null> {
  const res: Array<number | null> = [];
  for (let i = 0; i < values.length; i++) {
    if (i < dayCount - 1) {
      res.push(null);
      continue;
    }
    let sum = 0;
    for (let j = 0; j < dayCount; j++) sum += values[i - j];
    res.push(Number((sum / dayCount).toFixed(2)));
  }
  return res;
}

export function buildAnalogFanOption(params: {
  queryBars: AnalogBarPoint[];
  matchWindowStartIdx: number;
  fan: FanSeries;
  cases: AnalogCaseItem[];
  horizon: number;
  highlightedCaseId: string | null;
  isLight: boolean;
}): EChartsCoreOption {
  const { queryBars, matchWindowStartIdx, fan, cases, horizon, highlightedCaseId, isLight } = params;
  const nHist = queryBars.length;
  if (nHist === 0) return {};

  const anchorClose = queryBars[nHist - 1].close;
  const futureLen = Math.max(0, Math.min(horizon, (fan.steps?.length || 1) - 1));
  const histDates = queryBars.map((b) => b.trade_date);
  const futureLabels = Array.from({ length: futureLen }, (_, i) => `+${i + 1}日`);
  const allLabels = [...histDates, ...futureLabels];

  // ECharts 5 CandlestickSeries mutates array items in place (item.unshift(index)) and crashes on `null`.
  // Each empty future slot must be a distinct placeholder array so ECharts skips plotting cleanly.
  const kData: Array<Array<number | string>> = [
    ...queryBars.map((b) => [b.open, b.close, b.low, b.high]),
    ...Array.from({ length: futureLen }, () => ["-", "-", "-", "-"]),
  ];
  const closes = queryBars.map((b) => b.close);
  const ma5 = [...calcMA(closes, 5), ...Array(futureLen).fill(null)];
  const ma20 = [...calcMA(closes, 20), ...Array(futureLen).fill(null)];
  const vols = [
    ...queryBars.map((b) => ({
      value: b.volume,
      itemStyle: {
        color: b.close >= b.open ? "rgba(223,90,102,0.72)" : "rgba(52,181,136,0.72)",
      },
    })),
    ...Array.from({ length: futureLen }, () => ({ value: null })),
  ];

  const toPrice = (pct: number) => Number((anchorClose * (1 + pct / 100)).toFixed(2));
  const padPrefix = Array(Math.max(0, nHist - 1)).fill(null);

  const p25Prices = [
    ...padPrefix,
    ...Array.from({ length: futureLen + 1 }, (_, i) => toPrice(fan.p25[i] ?? 0)),
  ];
  const p75Spread = [
    ...padPrefix,
    ...Array.from({ length: futureLen + 1 }, (_, i) => {
      const lo = toPrice(fan.p25[i] ?? 0);
      const hi = toPrice(fan.p75[i] ?? 0);
      return Number(Math.max(0, hi - lo).toFixed(2));
    }),
  ];
  const p50Prices = [
    ...padPrefix,
    ...Array.from({ length: futureLen + 1 }, (_, i) => toPrice(fan.p50[i] ?? 0)),
  ];
  const minPrices = [
    ...padPrefix,
    ...Array.from({ length: futureLen + 1 }, (_, i) => toPrice(fan.min_vals[i] ?? 0)),
  ];
  const maxPrices = [
    ...padPrefix,
    ...Array.from({ length: futureLen + 1 }, (_, i) => toPrice(fan.max_vals[i] ?? 0)),
  ];

  const axisText = isLight ? "#5b6475" : "#838b9c";
  const splitLine = isLight ? "rgba(91,100,117,0.14)" : "rgba(131,139,156,0.12)";
  const tooltipBg = isLight ? "rgba(255,255,255,0.96)" : "rgba(23,26,34,0.95)";
  const tooltipText = isLight ? "#1b2230" : "#edf0f6";
  const matchStartLabel = histDates[Math.max(0, Math.min(nHist - 1, matchWindowStartIdx))];
  const matchEndLabel = histDates[nHist - 1];

  const highlightedCase = cases.find((c) => c.case_id === highlightedCaseId) ?? null;

  const caseSeries = cases.slice(0, 15).map((c) => {
    const isHighlighted = highlightedCaseId === c.case_id;
    const pts = [
      ...padPrefix,
      ...Array.from({ length: futureLen + 1 }, (_, i) =>
        i < c.forward_path.length ? toPrice(c.forward_path[i]) : null
      ),
    ];
    return {
      name: `${c.stock_name} (${c.end_date})`,
      type: "line",
      data: pts,
      showSymbol: false,
      smooth: false,
      silent: !isHighlighted,
      z: isHighlighted ? 12 : 4,
      lineStyle: {
        width: isHighlighted ? 2.6 : 1.0,
        color: isHighlighted
          ? "#f59e0b"
          : isLight
          ? "rgba(79,116,227,0.28)"
          : "rgba(108,147,244,0.26)",
        type: "solid",
      },
    };
  });

  return {
    animation: false,
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "cross" },
      backgroundColor: tooltipBg,
      borderColor: isLight ? "rgba(27,34,48,0.15)" : "rgba(255,255,255,0.12)",
      textStyle: { color: tooltipText, fontSize: 11 },
      formatter: (rawParams: unknown) => {
        const list = Array.isArray(rawParams) ? rawParams : [];
        if (list.length === 0) return "";
        const first = list[0] as { dataIndex?: number; axisValueLabel?: string };
        const idx = typeof first.dataIndex === "number" ? first.dataIndex : -1;
        const label = first.axisValueLabel || "";
        const lines: string[] = [`<strong>${label}</strong>`];

        if (idx >= 0 && idx < nHist) {
          const bar = queryBars[idx];
          const sign = bar.change_pct >= 0 ? "+" : "";
          lines.push(
            `开 ${bar.open.toFixed(2)} · 收 ${bar.close.toFixed(2)} (${sign}${bar.change_pct.toFixed(2)}%)`
          );
          lines.push(`高 ${bar.high.toFixed(2)} · 低 ${bar.low.toFixed(2)}`);
          if (ma5[idx] != null || ma20[idx] != null) {
            lines.push(
              `MA5 ${ma5[idx] != null ? ma5[idx] : "--"} · MA20 ${ma20[idx] != null ? ma20[idx] : "--"}`
            );
          }
        }

        const stepIdx = idx - (nHist - 1);
        if (stepIdx >= 0 && stepIdx <= futureLen && fan.p50.length > stepIdx) {
          const fmt = (v: number) => `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
          lines.push(
            `P50 中位：${toPrice(fan.p50[stepIdx]).toFixed(2)} (${fmt(fan.p50[stepIdx])})`
          );
          lines.push(
            `P25~P75：${fmt(fan.p25[stepIdx] ?? 0)} ~ ${fmt(fan.p75[stepIdx] ?? 0)}`
          );
          lines.push(
            `极值包络：${fmt(fan.min_vals[stepIdx] ?? 0)} ~ ${fmt(fan.max_vals[stepIdx] ?? 0)}`
          );
          if (highlightedCase && stepIdx < highlightedCase.forward_path.length) {
            const hv = highlightedCase.forward_path[stepIdx];
            lines.push(
              `<span style="color:#f59e0b">${highlightedCase.stock_name} (${highlightedCase.end_date})</span>：${toPrice(hv).toFixed(2)} (${fmt(hv)})`
            );
          }
        }
        return lines.join("<br/>");
      },
    },
    axisPointer: { link: [{ xAxisIndex: "all" }] },
    legend: {
      top: 4,
      left: 8,
      textStyle: { color: axisText, fontSize: 10 },
      itemWidth: 10,
      itemHeight: 6,
      data: ["MA5", "MA20", "P50 中位预测", "P25-P75 扇形"],
    },
    grid: [
      { left: 54, right: 24, top: 38, height: "54%" },
      { left: 54, right: 24, top: "71%", height: "16%" },
    ],
    xAxis: [
      {
        type: "category",
        data: allLabels,
        boundaryGap: true,
        axisLine: { lineStyle: { color: splitLine } },
        axisLabel: { show: false },
        axisTick: { show: false },
      },
      {
        type: "category",
        gridIndex: 1,
        data: allLabels,
        boundaryGap: true,
        axisLine: { lineStyle: { color: splitLine } },
        axisLabel: { color: axisText, fontSize: 10, margin: 8 },
      },
    ],
    yAxis: [
      {
        scale: true,
        splitLine: { lineStyle: { color: splitLine } },
        axisLabel: { color: axisText, fontSize: 10 },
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
      {
        type: "inside",
        xAxisIndex: [0, 1],
        start: Math.max(0, 100 - Math.round(((45 + futureLen) / Math.max(1, allLabels.length)) * 100)),
        end: 100,
      },
    ],
    series: [
      {
        name: "日K",
        type: "candlestick",
        data: kData,
        z: 6,
        itemStyle: {
          color: "#df5a66",
          color0: "#34b588",
          borderColor: "#df5a66",
          borderColor0: "#34b588",
        },
        markArea: {
          silent: true,
          itemStyle: {
            color: isLight ? "rgba(79,116,227,0.09)" : "rgba(108,147,244,0.12)",
          },
          data: [[{ xAxis: matchStartLabel }, { xAxis: matchEndLabel }]],
        },
        markLine: {
          symbol: "none",
          silent: true,
          label: {
            formatter: "比对终点",
            color: axisText,
            fontSize: 10,
            position: "insideEndTop",
            distance: 4,
          },
          lineStyle: { color: "#e8b959", type: "dashed", width: 1.2 },
          data: [{ xAxis: matchEndLabel }],
        },
      },
      {
        name: "MA5",
        type: "line",
        data: ma5,
        smooth: true,
        showSymbol: false,
        lineStyle: { width: 1.1, color: "#e8b959" },
      },
      {
        name: "MA20",
        type: "line",
        data: ma20,
        smooth: true,
        showSymbol: false,
        lineStyle: { width: 1.1, color: "#c084fc" },
      },
      // Stacked fan band (invisible P25 base + translucent P75-P25 band)
      {
        name: "P25基线",
        type: "line",
        data: p25Prices,
        stack: "fanBand",
        showSymbol: false,
        silent: true,
        lineStyle: { opacity: 0 },
        areaStyle: { opacity: 0 },
        tooltip: { show: false },
      },
      {
        name: "P25-P75 扇形",
        type: "line",
        data: p75Spread,
        stack: "fanBand",
        showSymbol: false,
        silent: true,
        lineStyle: { opacity: 0 },
        areaStyle: {
          color: isLight ? "rgba(79,116,227,0.18)" : "rgba(108,147,244,0.22)",
        },
        tooltip: { show: false },
      },
      {
        name: "外包络上沿",
        type: "line",
        data: maxPrices,
        showSymbol: false,
        silent: true,
        lineStyle: { width: 1, type: "dotted", color: "rgba(223,90,102,0.45)" },
      },
      {
        name: "外包络下沿",
        type: "line",
        data: minPrices,
        showSymbol: false,
        silent: true,
        lineStyle: { width: 1, type: "dotted", color: "rgba(52,181,136,0.45)" },
      },
      ...caseSeries,
      {
        name: "P50 中位预测",
        type: "line",
        data: p50Prices,
        showSymbol: false,
        z: 10,
        lineStyle: { width: 2.4, color: "#6c93f4" },
      },
      {
        name: "成交量",
        type: "bar",
        xAxisIndex: 1,
        yAxisIndex: 1,
        data: vols,
      },
    ],
  };
}

export const AnalogFanChart: React.FC<Props> = ({
  queryBars,
  matchWindowStartIdx,
  fan,
  cases,
  horizon,
  highlightedCaseId,
  loading = false,
}) => {
  const theme = useUiStore((s) => s.theme);
  const isLight = theme === "paper";

  const option = useMemo<EChartsCoreOption>(
    () =>
      buildAnalogFanOption({
        queryBars,
        matchWindowStartIdx,
        fan,
        cases,
        horizon,
        highlightedCaseId,
        isLight,
      }),
    [queryBars, matchWindowStartIdx, fan, cases, horizon, highlightedCaseId, isLight]
  );

  if (queryBars.length === 0) {
    return (
      <div
        className={`h-[380px] flex items-center justify-center text-xs t-muted t-subtle rounded-lg ${
          loading ? "animate-pulse" : ""
        }`}
      >
        {loading
          ? "正在扫描本地历史 K 线并计算多维历史分身..."
          : "请选择标的并点击「运行比对」生成历史分身与概率扇形"}
      </div>
    );
  }

  return <EChartBox option={option} height={415} />;
};
