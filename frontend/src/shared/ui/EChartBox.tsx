import React, { useEffect, useRef } from "react";
import * as echarts from "echarts";
import type { ECharts, EChartsCoreOption } from "echarts";

interface Props {
  option: EChartsCoreOption;
  height?: number | string;
  className?: string;
  onChartClick?: (params: Record<string, unknown>) => void;
}

export const EChartBox: React.FC<Props> = ({ option, height = 260, className = "", onChartClick }) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<ECharts | null>(null);
  const clickHandlerRef = useRef(onChartClick);
  clickHandlerRef.current = onChartClick;

  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof window === "undefined") return;
    // Skip canvas init in jsdom environments without client sizing
    if (el.clientWidth === 0 && el.clientHeight === 0 && typeof navigator !== "undefined" && /jsdom/i.test(navigator.userAgent)) {
      return;
    }

    const chart = echarts.init(el, undefined, { renderer: "canvas" });
    chartRef.current = chart;

    chart.on("click", (params) => {
      clickHandlerRef.current?.(params as unknown as Record<string, unknown>);
    });

    const handleResize = () => {
      chart.resize();
    };
    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(handleResize);
      ro.observe(el);
    } else {
      window.addEventListener("resize", handleResize);
    }

    return () => {
      ro?.disconnect();
      window.removeEventListener("resize", handleResize);
      chart.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (chartRef.current) {
      chartRef.current.setOption(option, { notMerge: true });
    }
  }, [option]);

  return (
    <div
      ref={containerRef}
      style={{ height: typeof height === "number" ? `${height}px` : height, width: "100%" }}
      className={className}
    />
  );
};
