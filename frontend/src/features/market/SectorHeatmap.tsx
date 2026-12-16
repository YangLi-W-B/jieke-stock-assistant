import React, { useMemo } from "react";
import type { EChartsCoreOption } from "echarts";
import { formatPct, formatYuan } from "../../shared/api/client";
import type { MarketDataStatus, SectorQuote } from "../../shared/types/domain";
import { marketDataLabel } from "./marketDataStatus";
import { useUiStore } from "../../shared/store/useUiStore";
import { EChartBox } from "../../shared/ui/EChartBox";

interface Props {
  sectors: SectorQuote[];
  sectorType: "CONCEPT" | "INDUSTRY";
  onSectorTypeChange: (next: "CONCEPT" | "INDUSTRY") => void;
  height?: number;
  status?: MarketDataStatus | null;
}

function tileColor(pct: number): string {
  if (pct >= 4) return "#a83844";
  if (pct >= 2) return "#8d343e";
  if (pct >= 0.5) return "#6b313a";
  if (pct > -0.5) return "#363c49";
  if (pct > -2) return "#245949";
  if (pct > -4) return "#1e6f57";
  return "#1a8364";
}

export const SectorHeatmap: React.FC<Props> = ({
  sectors,
  sectorType,
  onSectorTypeChange,
  height = 290,
  status,
}) => {
  const openStockDrawer = useUiStore((s) => s.openStockDrawer);
  const showToast = useUiStore((s) => s.showToast);

  const option = useMemo<EChartsCoreOption>(() => {
    const nodes = sectors.slice(0, 24).map((sec) => {
      const sizeWeight = Math.max(sec.amount || 0, (sec.constituents.length || 1) * 5e8);
      return {
        name: sec.name,
        value: [sizeWeight, sec.change_pct, sec.amount],
        sector: sec,
        itemStyle: {
          color: tileColor(sec.change_pct),
          borderColor: "rgba(16,18,22,0.55)",
          borderWidth: 1.5,
          gapWidth: 1.5,
        },
      };
    });

    return {
      tooltip: {
        backgroundColor: "rgba(23,26,34,0.94)",
        borderColor: "rgba(255,255,255,0.12)",
        textStyle: { color: "#edf0f6", fontSize: 12 },
        formatter: (params: { data?: { sector?: SectorQuote } }) => {
          const sec = params.data?.sector;
          if (!sec) return "";
          const leader = sec.leader_name
            ? `<br/>领涨：${sec.leader_name} (${formatPct(sec.leader_change_pct)})`
            : "";
          const sample = status?.state === "estimated" ? `<br/>样本：${sec.constituents.length} 只` : "";
          return `<strong>${sec.name}</strong><br/>涨幅：${formatPct(sec.change_pct)}<br/>成交：${formatYuan(
            sec.amount
          )}<br/>涨/跌家数：${sec.up_count} / ${sec.down_count}${sample}${leader}`;
        },
      },
      series: [
        {
          type: "treemap",
          roam: false,
          nodeClick: false,
          breadcrumb: { show: false },
          left: 0,
          right: 0,
          top: 0,
          bottom: 0,
          label: {
            show: true,
            formatter: (params: { data?: { sector?: SectorQuote } }) => {
              const sec = params.data?.sector;
              if (!sec) return "";
              const leader = sec.leader_name ? `\n${sec.leader_name}` : "";
              return `{name|${sec.name}}\n{pct|${formatPct(sec.change_pct)}}${leader ? `{lead|${leader}}` : ""}`;
            },
            rich: {
              name: { color: "#f3f6ff", fontSize: 12, fontWeight: 600, lineHeight: 16 },
              pct: { color: "#f3f6ff", fontSize: 11, fontFamily: "ui-monospace, monospace", lineHeight: 15 },
              lead: { color: "rgba(243,246,255,0.78)", fontSize: 10, lineHeight: 14 },
            },
          },
          data: nodes,
        },
      ],
    };
  }, [sectors, status?.state]);

  const handleTileClick = (params: Record<string, unknown>) => {
    const sec = (params.data as { sector?: SectorQuote } | undefined)?.sector;
    if (!sec) return;
    if (sec.leader_ts_code) {
      openStockDrawer(sec.leader_ts_code, "financial");
    } else if (sec.constituents.length > 0) {
      openStockDrawer(sec.constituents[0], "financial");
    } else {
      showToast(`板块「${sec.name}」暂未关联领涨标的`);
    }
  };

  return (
    <div className="t-card p-3 flex flex-col gap-2.5">
      <div className="flex items-center justify-between gap-2">
        <div>
          <h2 className="text-[13px] font-semibold t-strong">板块热力图</h2>
          <p className="text-[11px] t-muted">有成交额时按金额加权，点击色块查看领涨股</p>
          {status && <p className="text-[11px] t-muted">{marketDataLabel(status)}</p>}
        </div>
        <div className="flex items-center gap-1 p-0.5 rounded-lg" style={{ background: "var(--t-elevated)" }}>
          {(["CONCEPT", "INDUSTRY"] as const).map((tp) => (
            <button
              key={tp}
              onClick={() => onSectorTypeChange(tp)}
              className={`px-2.5 py-1 rounded-md text-[11px] font-medium transition ${
                sectorType === tp ? "t-btn-primary" : "t-muted hover:t-strong"
              }`}
            >
              {tp === "CONCEPT" ? "概念板块" : "行业板块"}
            </button>
          ))}
        </div>
      </div>

      {sectors.length === 0 ? (
        <div className="h-[260px] flex items-center justify-center text-xs t-muted t-subtle">
          暂无板块热力数据
        </div>
      ) : (
        <>
          <EChartBox option={option} height={height} onChartClick={handleTileClick} />
          {/* Quick interactive leader chips for rapid click-through */}
          <div className="flex flex-wrap gap-1.5 pt-1">
            {sectors.slice(0, 6).map((sec) => (
              <button
                key={sec.sector_code}
                onClick={() => {
                  const code = sec.leader_ts_code || sec.constituents[0];
                  if (code) openStockDrawer(code, "financial");
                }}
                className="t-btn-soft px-2 py-1 text-[11px] flex items-center gap-1.5"
              >
                <span className="t-strong">{sec.name}</span>
                <span className={`mono font-medium ${sec.change_pct >= 0 ? "t-up" : "t-down"}`}>
                  {formatPct(sec.change_pct)}
                </span>
                {status?.state === "estimated" && (
                  <span className="t-muted">{sec.constituents.length} 只样本</span>
                )}
                {sec.leader_name && <span className="t-muted">· {sec.leader_name}</span>}
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
};
