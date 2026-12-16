import React, { useMemo } from "react";
import type { EChartsCoreOption } from "echarts";
import { Sparkles } from "lucide-react";
import { formatPct, formatYuan } from "../../shared/api/client";
import type { StockFinancialReport } from "../../shared/types/domain";
import { EChartBox } from "../../shared/ui/EChartBox";

interface Props {
  report: StockFinancialReport | null;
  loading?: boolean;
  onAskAi?: () => void;
}

export const StockFinancialTab: React.FC<Props> = ({ report, loading = false, onAskAi }) => {
  const quarterOption = useMemo<EChartsCoreOption>(() => {
    const qs = report?.quarters ?? [];
    return {
      tooltip: {
        trigger: "axis",
        backgroundColor: "rgba(23,26,34,0.94)",
        borderColor: "rgba(255,255,255,0.12)",
        textStyle: { color: "#edf0f6", fontSize: 11 },
      },
      legend: {
        top: 0,
        right: 8,
        textStyle: { color: "#838b9c", fontSize: 11 },
        data: ["报告期营收(亿)", "报告期净利(亿)"],
      },
      grid: { left: 46, right: 16, top: 28, bottom: 24 },
      xAxis: {
        type: "category",
        data: qs.map((q) => q.period),
        axisLine: { lineStyle: { color: "rgba(131,139,156,0.22)" } },
        axisLabel: { color: "#838b9c", fontSize: 11 },
      },
      yAxis: {
        type: "value",
        splitLine: { lineStyle: { color: "rgba(131,139,156,0.12)" } },
        axisLabel: { color: "#838b9c", fontSize: 10 },
      },
      series: [
        {
          name: "报告期营收(亿)",
          type: "bar",
          barMaxWidth: 22,
          data: qs.map((q) => Number((q.revenue / 1e8).toFixed(2))),
          itemStyle: { color: "#6c93f4", borderRadius: [3, 3, 0, 0] },
        },
        {
          name: "报告期净利(亿)",
          type: "bar",
          barMaxWidth: 22,
          data: qs.map((q) => Number((q.net_profit / 1e8).toFixed(2))),
          itemStyle: { color: "#df5a66", borderRadius: [3, 3, 0, 0] },
        },
      ],
    };
  }, [report]);

  if (loading && !report) {
    return <div className="t-subtle p-6 text-center text-xs t-muted animate-pulse">正在载入财务与营收拆解...</div>;
  }

  if (!report) {
    return (
      <div className="t-subtle p-6 text-center text-xs t-muted">
        暂未获取到该标的的最新财报摘要，可在设置中检查财报数据源（如东方财富或 Tushare）。
      </div>
    );
  }

  const kpis = [
    {
      label: "营业收入",
      value: formatYuan(report.revenue),
      sub: report.revenue_yoy !== null && report.revenue_yoy !== undefined ? `同比 ${formatPct(report.revenue_yoy)}` : "--",
      isUp: (report.revenue_yoy ?? 0) >= 0,
    },
    {
      label: "归母净利润",
      value: formatYuan(report.net_profit),
      sub: report.net_profit_yoy !== null && report.net_profit_yoy !== undefined ? `同比 ${formatPct(report.net_profit_yoy)}` : "--",
      isUp: (report.net_profit_yoy ?? 0) >= 0,
    },
    {
      label: "毛利率 / 净利率",
      value: `${report.gross_margin !== null && report.gross_margin !== undefined ? report.gross_margin.toFixed(1) : "--"}%`,
      sub: `净利率 ${report.net_margin !== null && report.net_margin !== undefined ? report.net_margin.toFixed(1) : "--"}%`,
      isUp: true,
    },
    {
      label: "ROE / 负债率",
      value: `${report.roe !== null && report.roe !== undefined ? report.roe.toFixed(1) : "--"}%`,
      sub: `负债率 ${report.debt_ratio !== null && report.debt_ratio !== undefined ? report.debt_ratio.toFixed(1) : "--"}%`,
      isUp: true,
    },
  ];

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between text-xs">
        <div className="flex items-center gap-2">
          <span className="t-muted">最新报告期</span>
          <span className="mono font-semibold t-badge-accent px-2 py-0.5 rounded">{report.report_period}</span>
          {report.announcement_date && <span className="text-[11px] t-muted">公告 {report.announcement_date}</span>}
        </div>
        {onAskAi && (
          <button onClick={onAskAi} className="t-btn-soft px-2.5 py-1 text-[11px] flex items-center gap-1">
            <Sparkles className="w-3 h-3" style={{ color: "var(--t-accent)" }} />
            <span>AI 读财报</span>
          </button>
        )}
      </div>

      {/* KPI cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-2.5">
        {kpis.map((k) => (
          <div key={k.label} className="t-subtle p-3">
            <div className="text-[11px] t-muted">{k.label}</div>
            <div className="mono text-base font-semibold t-strong mt-1">{k.value}</div>
            <div className={`mono text-[11px] mt-0.5 ${k.isUp ? "t-up" : "t-down"}`}>{k.sub}</div>
          </div>
        ))}
      </div>

      {report.guidance_summary && (
        <div className="t-accent-box p-3 text-xs leading-relaxed">
          <span className="font-semibold" style={{ color: "var(--t-accent)" }}>业绩预告与亮点：</span>
          <span className="t-strong">{report.guidance_summary}</span>
        </div>
      )}

      {/* Single-quarter Revenue & Net Profit chart */}
      {report.quarters.length > 0 && (
        <div className="t-subtle p-3 space-y-2">
          <div className="text-xs font-semibold t-strong">历期营收与归母净利润趋势</div>
          <EChartBox option={quarterOption} height={190} />
        </div>
      )}

      {/* Main business revenue segment breakdown */}
      {report.revenue_segments.length > 0 && (
        <div className="t-subtle p-3 space-y-2.5">
          <div className="text-xs font-semibold t-strong">主营业务营收构成与毛利</div>
          <div className="space-y-2.5">
            {report.revenue_segments.map((seg) => (
              <div key={seg.name} className="space-y-1">
                <div className="flex flex-wrap items-center justify-between text-xs gap-2">
                  <span className="font-medium t-strong">{seg.name}</span>
                  <div className="flex items-center gap-3 mono text-[11px]">
                    <span className="t-strong">占比 {seg.share_pct.toFixed(1)}%</span>
                    {seg.revenue !== null && seg.revenue !== undefined && (
                      <span className="t-muted">{formatYuan(seg.revenue)}</span>
                    )}
                    {seg.gross_margin !== null && seg.gross_margin !== undefined && (
                      <span className="t-up">毛利 {seg.gross_margin.toFixed(1)}%</span>
                    )}
                  </div>
                </div>
                <div className="h-1.5 rounded-full overflow-hidden" style={{ background: "var(--t-surface)" }}>
                  <div
                    className="h-full rounded-full"
                    style={{
                      width: `${Math.min(100, Math.max(2, seg.share_pct))}%`,
                      background: "var(--t-accent)",
                    }}
                  />
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
