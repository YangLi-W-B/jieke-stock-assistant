import React, { useMemo, useState } from "react";
import type { EChartsCoreOption } from "echarts";
import { ArrowRight } from "lucide-react";
import { formatPct, formatYuan } from "../../shared/api/client";
import type { MarketDataStatus, SectorQuote } from "../../shared/types/domain";
import { useUiStore } from "../../shared/store/useUiStore";
import { EChartBox } from "../../shared/ui/EChartBox";

interface Props {
  sectors: SectorQuote[];
  sectorType: "CONCEPT" | "INDUSTRY";
  onSectorTypeChange: (next: "CONCEPT" | "INDUSTRY") => void;
  height?: number;
  status?: MarketDataStatus | null;
  /** "overview" shows core heatmap + link to full tab; "full" shows full searchable table + heatmap toggle */
  mode?: "overview" | "full";
  onViewAll?: () => void;
  loading?: boolean;
}

type SectorSortKey = "change_pct" | "amount";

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
  mode = "overview",
  onViewAll,
  loading = false,
}) => {
  const openStockDrawer = useUiStore((s) => s.openStockDrawer);
  const showToast = useUiStore((s) => s.showToast);

  const [fullView, setFullView] = useState<"list" | "heatmap">("list");
  const [sortBy, setSortBy] = useState<SectorSortKey>("change_pct");
  const [sortDir, setSortDir] = useState<"desc" | "asc">("desc");
  const [search, setSearch] = useState("");

  const filteredSorted = useMemo(() => {
    const q = search.trim().toLowerCase();
    const base = q
      ? sectors.filter(
          (s) =>
            s.name.toLowerCase().includes(q) ||
            (s.leader_name && s.leader_name.toLowerCase().includes(q))
        )
      : sectors;
    const sorted = [...base].sort((a, b) => {
      const diff = sortBy === "amount" ? (b.amount || 0) - (a.amount || 0) : b.change_pct - a.change_pct;
      return sortDir === "desc" ? diff : -diff;
    });
    return sorted;
  }, [sectors, search, sortBy, sortDir]);

  // Balanced heatmap slice: top gainers + top decliners so both red and green sectors are visible
  const heatmapLimit = mode === "overview" ? 28 : 60;
  const heatmapItems = useMemo(() => {
    if (filteredSorted.length <= heatmapLimit || sortBy === "amount" || search.trim()) {
      return filteredSorted.slice(0, heatmapLimit);
    }
    const topUpCount = Math.ceil(heatmapLimit * 0.65);
    const topDownCount = heatmapLimit - topUpCount;
    const topUp = filteredSorted.slice(0, topUpCount);
    const topDown = filteredSorted.slice(-topDownCount);
    const seen = new Set(topUp.map((s) => s.sector_code));
    return [...topUp, ...topDown.filter((s) => !seen.has(s.sector_code))];
  }, [filteredSorted, heatmapLimit, sortBy, search]);

  const option = useMemo<EChartsCoreOption>(() => {
    const nodes = heatmapItems.map((sec) => {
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
          const upDn =
            sec.up_count || sec.down_count
              ? `<br/>涨/跌家数：${sec.up_count} / ${sec.down_count}`
              : "";
          return `<strong>${sec.name}</strong><br/>涨幅：${formatPct(sec.change_pct)}<br/>成交：${formatYuan(
            sec.amount
          )}${upDn}${leader}`;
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
              name: { color: "#f3f6ff", fontSize: 11, fontWeight: 600, lineHeight: 15 },
              pct: { color: "#f3f6ff", fontSize: 10, fontFamily: "ui-monospace, monospace", lineHeight: 14 },
              lead: { color: "rgba(243,246,255,0.78)", fontSize: 10, lineHeight: 13 },
            },
          },
          data: nodes,
        },
      ],
    };
  }, [heatmapItems]);

  const handleSectorClick = (sec: SectorQuote) => {
    if (sec.leader_ts_code) {
      openStockDrawer(sec.leader_ts_code, "financial");
    } else if (sec.constituents.length > 0) {
      openStockDrawer(sec.constituents[0], "financial");
    } else {
      showToast(`板块「${sec.name}」暂未关联领涨标的`);
    }
  };

  const handleTileClick = (params: Record<string, unknown>) => {
    const sec = (params.data as { sector?: SectorQuote } | undefined)?.sector;
    if (sec) handleSectorClick(sec);
  };

  const showHeatmap = mode === "overview" || fullView === "heatmap";
  const typeLabel = sectorType === "CONCEPT" ? "概念" : "行业";
  const hasUpDownData = useMemo(() => sectors.some((s) => s.up_count > 0 || s.down_count > 0), [sectors]);
  const hasLeaderData = useMemo(() => sectors.some((s) => Boolean(s.leader_name)), [sectors]);

  return (
    <div className="t-card p-3 flex flex-col gap-2.5 h-full">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-[13px] font-semibold t-strong">
              {mode === "overview" ? "板块热力图" : "全量板块榜单"}
            </h2>
            <span className="t-badge text-[10px] mono">
              共 {sectors.length} 个{typeLabel}
            </span>
            {status?.trade_date && (
              <span className="text-[11px] t-muted mono">{status.trade_date}</span>
            )}
          </div>
          <p className="text-[11px] t-muted">
            {mode === "overview"
              ? "精选领涨与领跌核心板块，按成交额加权展示"
              : `完整${typeLabel}板块列表，支持搜索、排序与点击领涨股`}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <div className="flex items-center gap-0.5 p-0.5 rounded-lg" style={{ background: "var(--t-elevated)" }}>
            {(["CONCEPT", "INDUSTRY"] as const).map((tp) => (
              <button
                key={tp}
                type="button"
                onClick={() => onSectorTypeChange(tp)}
                className={`px-2 py-1 rounded-md text-[11px] font-medium transition ${
                  sectorType === tp ? "t-btn-primary" : "t-muted hover:t-strong"
                }`}
              >
                {tp === "CONCEPT" ? "概念板块" : "行业板块"}
              </button>
            ))}
          </div>

          {mode === "overview" && onViewAll && (
            <button
              type="button"
              onClick={onViewAll}
              className="t-btn-soft px-2 py-1 text-[11px] inline-flex items-center gap-1"
            >
              <span>查看全部 {sectors.length}</span>
              <ArrowRight className="w-3 h-3" />
            </button>
          )}

          {mode === "full" && (
            <div className="flex items-center gap-0.5 p-0.5 rounded-lg" style={{ background: "var(--t-elevated)" }}>
              <button
                type="button"
                onClick={() => setFullView("list")}
                className={`px-2 py-1 rounded-md text-[11px] transition ${
                  fullView === "list" ? "t-btn-primary" : "t-muted hover:t-strong"
                }`}
              >
                列表
              </button>
              <button
                type="button"
                onClick={() => setFullView("heatmap")}
                className={`px-2 py-1 rounded-md text-[11px] transition ${
                  fullView === "heatmap" ? "t-btn-primary" : "t-muted hover:t-strong"
                }`}
              >
                热力图
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Full-tab filter & sort bar */}
      {mode === "full" && sectors.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
          <input
            aria-label="筛选板块名称"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={`搜索${typeLabel}板块或领涨股...`}
            className="t-input px-2.5 py-1 rounded-md text-xs w-56"
          />
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setSortBy((s) => (s === "change_pct" ? "amount" : "change_pct"))}
              className="t-btn-soft px-2.5 py-1 text-[11px]"
            >
              按{sortBy === "change_pct" ? "涨跌幅" : "成交额"}排序
            </button>
            <button
              type="button"
              onClick={() => setSortDir((d) => (d === "desc" ? "asc" : "desc"))}
              className="t-btn-soft px-2.5 py-1 text-[11px]"
            >
              {sortDir === "desc" ? "降序（领涨）" : "升序（领跌）"}
            </button>
          </div>
        </div>
      )}

      {loading && sectors.length === 0 ? (
        <div className="h-[260px] flex items-center justify-center text-xs t-muted t-subtle animate-pulse">
          正在载入{typeLabel}板块数据...
        </div>
      ) : sectors.length === 0 ? (
        <div className="h-[260px] flex items-center justify-center text-xs t-muted t-subtle">
          暂无板块数据
        </div>
      ) : showHeatmap ? (
        <>
          <EChartBox option={option} height={mode === "full" ? 480 : height} onChartClick={handleTileClick} />
          <div className="flex flex-wrap gap-1.5 pt-1">
            {filteredSorted.slice(0, mode === "overview" ? 8 : 20).map((sec) => (
              <button
                key={sec.sector_code}
                type="button"
                onClick={() => handleSectorClick(sec)}
                className="t-btn-soft px-2 py-1 text-[11px] flex items-center gap-1.5"
              >
                <span className="t-strong">{sec.name}</span>
                <span className={`mono font-medium ${sec.change_pct >= 0 ? "t-up" : "t-down"}`}>
                  {formatPct(sec.change_pct)}
                </span>
                {sec.leader_name && <span className="t-muted">· {sec.leader_name}</span>}
              </button>
            ))}
          </div>
        </>
      ) : (
        <div className="overflow-y-auto max-h-[640px] pr-1">
          <table className="w-full text-xs border-collapse">
            <thead className="sticky top-0 z-10" style={{ background: "var(--t-surface)" }}>
              <tr className="t-hl-b text-[11px] t-muted">
                <th className="text-left py-2 pr-2 font-medium w-10">#</th>
                <th className="text-left py-2 pr-3 font-medium">板块名称</th>
                <th className="text-right py-2 px-3 font-medium">涨跌幅</th>
                <th className="text-right py-2 px-3 font-medium">成交额</th>
                {hasUpDownData && <th className="text-right py-2 px-3 font-medium">涨 / 跌家数</th>}
                {hasLeaderData && <th className="text-right py-2 pl-3 font-medium">领涨股</th>}
              </tr>
            </thead>
            <tbody>
              {filteredSorted.map((sec, idx) => (
                <tr
                  key={sec.sector_code}
                  onClick={() => handleSectorClick(sec)}
                  className="t-hl-b last:border-b-0 hover:bg-white/[0.03] cursor-pointer"
                >
                  <td className="py-2 pr-2 mono text-[11px] t-muted">{idx + 1}</td>
                  <td className="py-2 pr-3 font-medium t-strong">{sec.name}</td>
                  <td
                    className={`py-2 px-3 text-right mono font-semibold ${
                      sec.change_pct >= 0 ? "t-up" : "t-down"
                    }`}
                  >
                    {formatPct(sec.change_pct)}
                  </td>
                  <td className="py-2 px-3 text-right mono t-muted">
                    {sec.amount ? formatYuan(sec.amount) : "--"}
                  </td>
                  {hasUpDownData && (
                    <td className="py-2 px-3 text-right mono text-[11px]">
                      {sec.up_count || sec.down_count ? (
                        <span>
                          <span className="t-up">{sec.up_count}</span>
                          <span className="t-muted"> / </span>
                          <span className="t-down">{sec.down_count}</span>
                        </span>
                      ) : (
                        <span className="t-muted">--</span>
                      )}
                    </td>
                  )}
                  {hasLeaderData && (
                    <td className="py-2 pl-3 text-right text-[11px] t-muted whitespace-nowrap">
                      {sec.leader_name ? (
                        <span>
                          <span className="t-strong">{sec.leader_name}</span>{" "}
                          <span className={`mono ${(sec.leader_change_pct ?? 0) >= 0 ? "t-up" : "t-down"}`}>
                            {formatPct(sec.leader_change_pct)}
                          </span>
                        </span>
                      ) : (
                        "--"
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
