import React, { useMemo } from "react";
import type { EChartsCoreOption } from "echarts";
import { formatPct, formatYuan } from "../../shared/api/client";
import type { MarketFundFlowData } from "../../shared/types/domain";
import { useUiStore } from "../../shared/store/useUiStore";
import { EChartBox } from "../../shared/ui/EChartBox";
import { marketDataLabel } from "./marketDataStatus";

interface Props {
  fundFlow: MarketFundFlowData | null;
}

export const FundFlowPanel: React.FC<Props> = ({ fundFlow }) => {
  const openStockDrawer = useUiStore((s) => s.openStockDrawer);
  const flows = fundFlow?.sector_flows ?? [];
  const etfs = fundFlow?.etfs ?? [];

  const option = useMemo<EChartsCoreOption>(() => {
    const items = flows.filter((row) => row.net_inflow != null).slice(0, 8).reverse();
    return {
      grid: { left: 74, right: 20, top: 8, bottom: 18 },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        backgroundColor: "rgba(23,26,34,0.94)",
        borderColor: "rgba(255,255,255,0.12)",
        textStyle: { color: "#edf0f6", fontSize: 11 },
        formatter: (params: Array<{ name: string; value: number }>) => {
          const p = params[0];
          return p ? `${p.name}<br/>主力净流入：${formatYuan(p.value)}` : "";
        },
      },
      xAxis: {
        type: "value",
        splitLine: { lineStyle: { color: "rgba(131,139,156,0.14)" } },
        axisLabel: {
          color: "#838b9c",
          fontSize: 10,
          formatter: (v: number) => (Math.abs(v) >= 1e8 ? `${(v / 1e8).toFixed(0)}亿` : `${(v / 1e4).toFixed(0)}万`),
        },
      },
      yAxis: {
        type: "category",
        data: items.map((i) => i.name),
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: "#bfc6d4", fontSize: 11 },
      },
      series: [
        {
          type: "bar",
          barWidth: 11,
          data: items.map((i) => ({
            value: i.net_inflow,
            itemStyle: {
              color: (i.net_inflow ?? 0) >= 0 ? "#df5a66" : "#34b588",
              borderRadius: (i.net_inflow ?? 0) >= 0 ? [0, 3, 3, 0] : [3, 0, 0, 3],
            },
          })),
        },
      ],
    };
  }, [flows]);

  return (
    <div className="t-card p-3 flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-[13px] font-semibold t-strong">资金流向 & 核心 ETF</h2>
          <p className="text-[11px] t-muted">行业主力净额 · ETF 报价与成交额</p>
        </div>
        {fundFlow?.total_main_net !== null && fundFlow?.total_main_net !== undefined && (
          <span
            className={`mono text-xs font-semibold px-2 py-0.5 rounded ${
              fundFlow.total_main_net >= 0 ? "t-badge-up" : "t-badge-down"
            }`}
          >
            主力 {formatYuan(fundFlow.total_main_net)}
          </span>
        )}
      </div>

      {flows.some((row) => row.net_inflow != null) ? (
        <div>
          {fundFlow?.flow_status && <p className="text-[11px] t-muted">{marketDataLabel(fundFlow.flow_status)}</p>}
          <p className="text-[11px] t-muted">图表展示最多 8 个有净额数据的行业</p>
          <EChartBox option={option} height={175} />
          {flows.some((row) => row.net_inflow == null) && (
            <p className="text-[11px] t-muted">
              暂无净额：{flows.filter((row) => row.net_inflow == null).map((row) => row.name).join("、")}
            </p>
          )}
        </div>
      ) : (
        <div className="t-subtle px-3 py-2.5 text-[11px] t-muted">
          行业主力净额暂无数据
        </div>
      )}

      <div>
        <div className="text-[11px] t-muted mb-1.5 font-medium">核心 ETF 报价</div>
        {etfs.length === 0 ? (
          <div className="text-xs t-muted py-2">暂无 ETF 行情</div>
        ) : (
          <div className="grid grid-cols-2 gap-1.5">
            {etfs.map((etf) => {
              const color = etf.change_pct == null ? "t-muted" : etf.change_pct >= 0 ? "t-up" : "t-down";
              return (
                <button
                  key={etf.ts_code}
                  onClick={() => openStockDrawer(etf.ts_code, "chips")}
                  className="t-subtle px-2.5 py-2 text-left hover:border-white/20 transition flex items-center justify-between gap-2"
                >
                  <div className="min-w-0">
                    <div className="text-xs font-medium t-strong truncate">{etf.name}</div>
                    <div className="mono text-[10px] t-muted">{etf.ts_code} · 额 {formatYuan(etf.amount)}</div>
                    {etf.market_status && <div className="text-[10px] t-muted">{marketDataLabel(etf.market_status)}</div>}
                  </div>
                  <div className="text-right shrink-0">
                    <div className="mono text-xs font-semibold t-strong">{etf.price?.toFixed(3) ?? "—"}</div>
                    <div className={`mono text-[11px] ${color}`}>
                      {formatPct(etf.change_pct)}
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
