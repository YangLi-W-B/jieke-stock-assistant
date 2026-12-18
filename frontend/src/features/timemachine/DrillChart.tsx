import React, { useMemo } from "react";
import type { EChartsCoreOption } from "echarts";
import { useUiStore } from "../../shared/store/useUiStore";
import { EChartBox } from "../../shared/ui/EChartBox";
import type { DrillAnnouncementItem, DrillBarPoint, FanSeries } from "./types";

interface Props {
  bars: DrillBarPoint[];
  futureBars: DrillBarPoint[] | null;
  announcements: DrillAnnouncementItem[];
  windowSize: number;
  revealed: boolean;
  fan?: FanSeries | null;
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

export const DrillChart: React.FC<Props> = ({
  bars,
  futureBars,
  announcements,
  windowSize,
  revealed,
  fan,
}) => {
  const theme = useUiStore((s) => s.theme);
  const isLight = theme === "paper";

  const option = useMemo<EChartsCoreOption>(() => {
    const nHist = bars.length;
    if (nHist === 0) return {};

    const fut = revealed && futureBars ? futureBars : [];
    const allBars = [...bars, ...fut];
    const labels = allBars.map((b) => b.display_date);
    const kData = allBars.map((b) => [b.open, b.close, b.low, b.high]);
    const closes = allBars.map((b) => b.close);
    const ma5 = calcMA(closes, 5);
    const ma10 = calcMA(closes, 10);
    const ma20 = calcMA(closes, 20);
    const vols = allBars.map((b) => ({
      value: b.volume,
      itemStyle: {
        color: b.close >= b.open ? "rgba(223,90,102,0.72)" : "rgba(52,181,136,0.72)",
      },
    }));

    // Group announcements by matching bar display label
    const barByLabel = new Map<string, DrillBarPoint>();
    for (const b of bars) barByLabel.set(b.display_date, b);

    const groupedPins = new Map<string, string[]>();
    for (const ann of announcements) {
      const pinKey = revealed ? ann.pin_trade_date || ann.pin_display_date : ann.pin_display_date;
      if (!pinKey || !barByLabel.has(pinKey)) continue;
      const list = groupedPins.get(pinKey) ?? [];
      list.push(ann.title);
      groupedPins.set(pinKey, list);
    }

    const markPointData = Array.from(groupedPins.entries()).map(([label, titles]) => {
      const b = barByLabel.get(label)!;
      return {
        name: `公告 (${titles.length})`,
        coord: [label, Number((b.high * 1.015).toFixed(2))],
        value: titles.length > 1 ? `公${titles.length}` : "公",
        tooltip: {
          formatter: () =>
            `<strong>${label} 历史公告 (${titles.length})</strong><br/>${titles
              .slice(0, 4)
              .map((t) => `• ${t}`)
              .join("<br/>")}`,
        },
        itemStyle: { color: "#e8b959" },
        label: { color: "#14171f", fontSize: 10, fontWeight: "bold" },
      };
    });

    const axisText = isLight ? "#5b6475" : "#838b9c";
    const splitLine = isLight ? "rgba(91,100,117,0.14)" : "rgba(131,139,156,0.12)";
    const tooltipBg = isLight ? "rgba(255,255,255,0.96)" : "rgba(23,26,34,0.95)";
    const tooltipText = isLight ? "#1b2230" : "#edf0f6";

    const matchStartIdx = Math.max(0, nHist - windowSize);
    const matchStartLabel = labels[matchStartIdx];
    const t0Label = labels[nHist - 1];
    const t0Close = bars[nHist - 1].close;

    const fanSeries: Array<Record<string, unknown>> = [];
    if (revealed && fan && fan.steps.length > 1 && fut.length > 0) {
      const fanLen = Math.min(fut.length, fan.steps.length - 1);
      const padPrefix = Array(Math.max(0, nHist - 1)).fill(null);
      const padSuffix = Array(Math.max(0, fut.length - fanLen)).fill(null);
      const toPrice = (pct: number) => Number((t0Close * (1 + pct / 100)).toFixed(2));
      const p25 = [...padPrefix, ...Array.from({ length: fanLen + 1 }, (_, i) => toPrice(fan.p25[i] ?? 0)), ...padSuffix];
      const p75 = [...padPrefix, ...Array.from({ length: fanLen + 1 }, (_, i) => toPrice(fan.p75[i] ?? 0)), ...padSuffix];
      const p50 = [...padPrefix, ...Array.from({ length: fanLen + 1 }, (_, i) => toPrice(fan.p50[i] ?? 0)), ...padSuffix];
      fanSeries.push(
        {
          name: "历史分身 P50",
          type: "line",
          data: p50,
          showSymbol: false,
          z: 9,
          lineStyle: { width: 2.0, color: "#6c93f4", type: "dashed" },
        },
        {
          name: "历史分身 P75",
          type: "line",
          data: p75,
          showSymbol: false,
          z: 7,
          lineStyle: { width: 1.1, color: "rgba(108,147,244,0.45)", type: "dotted" },
        },
        {
          name: "历史分身 P25",
          type: "line",
          data: p25,
          showSymbol: false,
          z: 7,
          lineStyle: { width: 1.1, color: "rgba(108,147,244,0.45)", type: "dotted" },
        }
      );
    }

    return {
      animation: false,
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "cross" },
        backgroundColor: tooltipBg,
        borderColor: isLight ? "rgba(27,34,48,0.15)" : "rgba(255,255,255,0.12)",
        textStyle: { color: tooltipText, fontSize: 11 },
      },
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      legend: {
        top: 4,
        left: 8,
        textStyle: { color: axisText, fontSize: 10 },
        itemWidth: 10,
        itemHeight: 6,
        data: revealed ? ["MA5", "MA10", "MA20", "历史分身 P50"] : ["MA5", "MA10", "MA20"],
      },
      grid: [
        { left: 54, right: 24, top: 38, height: "54%" },
        { left: 54, right: 24, top: "71%", height: "16%" },
      ],
      xAxis: [
        {
          type: "category",
          data: labels,
          boundaryGap: true,
          axisLine: { lineStyle: { color: splitLine } },
          axisLabel: { show: false },
          axisTick: { show: false },
        },
        {
          type: "category",
          gridIndex: 1,
          data: labels,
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
          markPoint: {
            symbol: "pin",
            symbolSize: 28,
            data: markPointData,
          },
          markArea: {
            silent: true,
            itemStyle: {
              color: isLight ? "rgba(79,116,227,0.08)" : "rgba(108,147,244,0.11)",
            },
            data: [[{ xAxis: matchStartLabel }, { xAxis: t0Label }]],
          },
          markLine: {
            symbol: "none",
            silent: true,
            label: {
              formatter: revealed ? "T0 判断节点" : "T0 当前日",
              color: axisText,
              fontSize: 10,
              position: "insideEndTop",
              distance: 4,
            },
            lineStyle: { color: "#e8b959", type: "dashed", width: 1.4 },
            data: [{ xAxis: t0Label }],
          },
        },
        { name: "MA5", type: "line", data: ma5, smooth: true, showSymbol: false, lineStyle: { width: 1.1, color: "#e8b959" } },
        { name: "MA10", type: "line", data: ma10, smooth: true, showSymbol: false, lineStyle: { width: 1.1, color: "#6c93f4" } },
        { name: "MA20", type: "line", data: ma20, smooth: true, showSymbol: false, lineStyle: { width: 1.1, color: "#c084fc" } },
        ...fanSeries,
        { name: "成交量", type: "bar", xAxisIndex: 1, yAxisIndex: 1, data: vols },
      ],
    };
  }, [bars, futureBars, announcements, windowSize, revealed, fan, isLight]);

  if (bars.length === 0) {
    return (
      <div className="h-[380px] flex items-center justify-center text-xs t-muted t-subtle rounded-lg">
        点击上方「开始新题」加载历史 K 线与真实公告背景
      </div>
    );
  }

  return <EChartBox option={option} height={415} />;
};
