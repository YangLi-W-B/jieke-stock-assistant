import React from "react";
import { formatPct, formatYuan } from "../../shared/api/client";
import type { SectorRotationResponse } from "../../shared/types/domain";

interface Props {
  rotation: SectorRotationResponse | null;
}

function cellBg(val?: number): React.CSSProperties {
  if (val === undefined || val === null) return {};
  if (val >= 3) return { background: "rgba(223, 90, 102, 0.28)", color: "var(--t-up)" };
  if (val > 0) return { background: "rgba(223, 90, 102, 0.12)", color: "var(--t-up)" };
  if (val <= -3) return { background: "rgba(52, 181, 136, 0.26)", color: "var(--t-down)" };
  if (val < 0) return { background: "rgba(52, 181, 136, 0.12)", color: "var(--t-down)" };
  return { color: "var(--t-muted)" };
}

export const SectorRotationMatrix: React.FC<Props> = ({ rotation }) => {
  const dates = rotation?.dates ?? [];
  const sectors = rotation?.sectors ?? [];
  const missingDates = rotation?.missing_dates ?? [];

  return (
    <div className="t-card p-3 flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-[13px] font-semibold t-strong">板块轮动矩阵</h2>
          <p className="text-[11px] t-muted">覆盖 {dates.length}/{rotation?.requested_days ?? dates.length} 个交易日</p>
          {missingDates.length > 0 && <p className="text-[11px] t-muted">缺少 {missingDates.join("、")}</p>}
        </div>
      </div>

      {sectors.length === 0 ? (
        <div className="py-8 text-center text-xs t-muted t-subtle">
          尚无多日板块快照，盘后同步或开启板块数据源后自动累计轮动轨迹
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-xs border-collapse">
            <thead>
              <tr className="t-hl-b text-[11px] t-muted">
                <th className="text-left py-1.5 pr-2 font-medium">板块</th>
                {dates.map((d) => (
                  <th key={d} className="text-right py-1.5 px-1.5 font-medium mono">
                    {d.slice(5)}
                  </th>
                ))}
                <th className="text-right py-1.5 px-2 font-medium">区间累计</th>
                <th className="text-right py-1.5 pl-2 font-medium">最新主力</th>
              </tr>
            </thead>
            <tbody>
              {sectors.slice(0, 10).map((row) => (
                <tr key={row.sector_code} className="t-hl-b last:border-b-0 hover:bg-white/[0.02]">
                  <td className="py-1.5 pr-2 font-medium t-strong whitespace-nowrap">{row.name}</td>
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
                  <td
                    className={`py-1.5 pl-2 text-right mono ${
                      (row.latest_flow ?? 0) >= 0 ? "t-up" : "t-down"
                    }`}
                  >
                    {row.latest_flow !== null && row.latest_flow !== undefined
                      ? formatYuan(row.latest_flow)
                      : "--"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
