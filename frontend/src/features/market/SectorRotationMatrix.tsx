import React, { useMemo, useState } from "react";
import { ArrowRight } from "lucide-react";
import { formatPct, formatYuan } from "../../shared/api/client";
import type { SectorRotationResponse } from "../../shared/types/domain";

interface Props {
  rotation: SectorRotationResponse | null;
  days?: number;
  onDaysChange?: (nextDays: number) => void;
  sectorType?: "CONCEPT" | "INDUSTRY";
  onSectorTypeChange?: (next: "CONCEPT" | "INDUSTRY") => void;
  /** "overview" shows concise top-10 preview + link to full tab; "full" shows all sectors with search/sort/day switcher */
  mode?: "overview" | "full";
  onViewAll?: () => void;
  loading?: boolean;
}

type SortByKey = "cumulative" | "latest";

function cellBg(val?: number): React.CSSProperties {
  if (val === undefined || val === null) return {};
  if (val >= 3) return { background: "rgba(223, 90, 102, 0.28)", color: "var(--t-up)" };
  if (val > 0) return { background: "rgba(223, 90, 102, 0.12)", color: "var(--t-up)" };
  if (val <= -3) return { background: "rgba(52, 181, 136, 0.26)", color: "var(--t-down)" };
  if (val < 0) return { background: "rgba(52, 181, 136, 0.12)", color: "var(--t-down)" };
  return { color: "var(--t-muted)" };
}

export const SectorRotationMatrix: React.FC<Props> = ({
  rotation,
  days = 5,
  onDaysChange,
  sectorType,
  onSectorTypeChange,
  mode = "overview",
  onViewAll,
  loading = false,
}) => {
  const dates = rotation?.dates ?? [];
  const sectors = rotation?.sectors ?? [];
  const missingDates = rotation?.missing_dates ?? [];
  const latestDate = dates[dates.length - 1] ?? "";
  const hasFlowData = useMemo(
    () => sectors.some((s) => s.latest_flow !== null && s.latest_flow !== undefined),
    [sectors]
  );

  const [search, setSearch] = useState("");
  const [sortBy, setSortBy] = useState<SortByKey>("cumulative");
  const [sortDir, setSortDir] = useState<"desc" | "asc">("desc");

  const visibleSectors = useMemo(() => {
    const q = search.trim().toLowerCase();
    const base = q ? sectors.filter((s) => s.name.toLowerCase().includes(q)) : sectors;
    const sorted = [...base].sort((a, b) => {
      const va = sortBy === "latest" ? a.daily[latestDate] : a.cumulative_pct;
      const vb = sortBy === "latest" ? b.daily[latestDate] : b.cumulative_pct;
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      return sortDir === "desc" ? vb - va : va - vb;
    });
    return mode === "overview" ? sorted.slice(0, 10) : sorted;
  }, [sectors, search, sortBy, sortDir, latestDate, mode]);

  return (
    <div className="t-card p-3 flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-[13px] font-semibold t-strong">
              {mode === "overview" ? "板块轮动 Top 10" : "完整板块轮动矩阵"}
            </h2>
            <span className="t-badge text-[10px] mono">共 {sectors.length} 个板块</span>
            {loading && <span className="text-[10px] t-muted animate-pulse">更新中...</span>}
          </div>
          <p className="text-[11px] t-muted">
            覆盖近 {dates.length} 个交易日
            {missingDates.length > 0 ? `（缺少 ${missingDates.join("、")}）` : ""}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {mode === "full" && (
            <input
              aria-label="搜索轮动板块"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="搜板块名称..."
              className="t-input px-2 py-1 rounded-md text-xs w-40"
            />
          )}

          {onSectorTypeChange && sectorType && (
            <div className="flex items-center gap-0.5 p-0.5 rounded-md" style={{ background: "var(--t-elevated)" }}>
              {(["CONCEPT", "INDUSTRY"] as const).map((tp) => (
                <button
                  key={tp}
                  type="button"
                  onClick={() => onSectorTypeChange(tp)}
                  className={`px-2 py-0.5 rounded text-[11px] transition ${
                    sectorType === tp ? "t-btn-primary" : "t-muted hover:t-strong"
                  }`}
                >
                  {tp === "CONCEPT" ? "概念" : "行业"}
                </button>
              ))}
            </div>
          )}

          {onDaysChange && (
            <div className="flex items-center gap-0.5 p-0.5 rounded-md" style={{ background: "var(--t-elevated)" }}>
              {(mode === "full" ? [5, 10, 15, 20] : [5, 10]).map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => onDaysChange(d)}
                  className={`px-1.5 py-0.5 rounded text-[10px] mono transition ${
                    days === d ? "t-btn-primary" : "t-muted hover:t-strong"
                  }`}
                >
                  {d}日
                </button>
              ))}
            </div>
          )}

          {mode === "full" && (
            <>
              <button
                type="button"
                onClick={() => setSortBy((k) => (k === "cumulative" ? "latest" : "cumulative"))}
                className="t-btn-soft px-2 py-0.5 text-[11px]"
              >
                按{sortBy === "cumulative" ? "区间累计" : "最新一日"}
              </button>
              <button
                type="button"
                onClick={() => setSortDir((d) => (d === "desc" ? "asc" : "desc"))}
                className="t-btn-soft px-2 py-0.5 text-[11px]"
              >
                {sortDir === "desc" ? "领涨序" : "领跌序"}
              </button>
            </>
          )}

          {mode === "overview" && onViewAll && (
            <button
              type="button"
              onClick={onViewAll}
              className="t-btn-soft px-2 py-1 text-[11px] inline-flex items-center gap-1"
            >
              <span>完整矩阵</span>
              <ArrowRight className="w-3 h-3" />
            </button>
          )}
        </div>
      </div>

      {visibleSectors.length === 0 ? (
        <div className="py-8 text-center text-xs t-muted t-subtle">
          {sectors.length === 0
            ? "尚无多日板块快照，盘后同步或开启板块数据源后自动累计轮动轨迹"
            : "没有匹配当前关键词的板块"}
        </div>
      ) : (
        <div className={`${mode === "full" ? "overflow-auto max-h-[640px] pr-1" : "overflow-x-auto"} ${loading ? "opacity-60 transition-opacity" : ""}`}>
          <table className="w-full text-xs border-collapse">
            <thead className="sticky top-0 z-10" style={{ background: "var(--t-surface)" }}>
              <tr className="t-hl-b text-[11px] t-muted">
                {mode === "full" && <th className="text-left py-1.5 pr-2 font-medium w-8">#</th>}
                <th
                  className="text-left py-1.5 pr-2 font-medium sticky left-0"
                  style={{ background: "var(--t-surface)" }}
                >
                  板块
                </th>
                {dates.map((d) => (
                  <th key={d} className="text-right py-1.5 px-1.5 font-medium mono whitespace-nowrap">
                    {d.slice(5)}
                  </th>
                ))}
                <th className="text-right py-1.5 px-2 font-medium whitespace-nowrap">区间累计</th>
                {hasFlowData && <th className="text-right py-1.5 pl-2 font-medium whitespace-nowrap">最新主力</th>}
              </tr>
            </thead>
            <tbody>
              {visibleSectors.map((row, idx) => (
                <tr key={row.sector_code} className="t-hl-b last:border-b-0 hover:bg-white/[0.02]">
                  {mode === "full" && <td className="py-1.5 pr-2 mono text-[11px] t-muted">{idx + 1}</td>}
                  <td
                    className="py-1.5 pr-2 font-medium t-strong whitespace-nowrap sticky left-0"
                    style={{ background: "var(--t-surface)" }}
                  >
                    {row.name}
                  </td>
                  {dates.map((d) => {
                    const v = row.daily[d];
                    return (
                      <td key={d} className="py-1 px-1 text-right mono">
                        <span
                          className="inline-block px-1.5 py-0.5 rounded text-[11px] min-w-[52px] text-right"
                          style={cellBg(v)}
                        >
                          {v !== undefined ? formatPct(v) : "--"}
                        </span>
                      </td>
                    );
                  })}
                  <td
                    className={`py-1.5 px-2 text-right mono font-semibold ${
                      row.cumulative_pct == null ? "t-muted" : row.cumulative_pct >= 0 ? "t-up" : "t-down"
                    }`}
                  >
                    {formatPct(row.cumulative_pct)}
                  </td>
                  {hasFlowData && (
                    <td
                      className={`py-1.5 pl-2 text-right mono ${
                        (row.latest_flow ?? 0) >= 0 ? "t-up" : "t-down"
                      }`}
                    >
                      {row.latest_flow !== null && row.latest_flow !== undefined
                        ? formatYuan(row.latest_flow)
                        : "--"}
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
