import React, { useMemo, useState } from "react";
import { formatPct } from "../../shared/api/client";
import type { LimitUpItem, PoolDataStatus } from "../../shared/types/domain";
import { useUiStore } from "../../shared/store/useUiStore";
import { marketDataLabel } from "./marketDataStatus";

interface Props {
  items: LimitUpItem[];
  compact?: boolean;
  status?: PoolDataStatus | null;
}

type PoolTab = "SEALED" | "BROKEN" | "LIMIT_DOWN";

export const LimitUpLadder: React.FC<Props> = ({ items, compact = false, status }) => {
  const [tab, setTab] = useState<PoolTab>("SEALED");
  const openStockDrawer = useUiStore((s) => s.openStockDrawer);

  const counts = useMemo(
    () => ({
      SEALED: items.filter((i) => i.status === "SEALED").length,
      BROKEN: items.filter((i) => i.status === "BROKEN").length,
      LIMIT_DOWN: items.filter((i) => i.status === "LIMIT_DOWN").length,
    }),
    [items]
  );

  const filtered = useMemo(
    () =>
      items
        .filter((i) => i.status === tab)
        .sort((a, b) => (b.consecutive_days ?? 0) - (a.consecutive_days ?? 0) || b.change_pct - a.change_pct),
    [items, tab]
  );

  const groupedByBoard = useMemo(() => {
    const map = new Map<number | null, LimitUpItem[]>();
    for (const it of filtered) {
      const d = it.consecutive_days;
      if (!map.has(d)) map.set(d, []);
      map.get(d)!.push(it);
    }
    return Array.from(map.entries()).sort((a, b) => (b[0] ?? 0) - (a[0] ?? 0));
  }, [filtered]);

  return (
    <div className="t-card p-3 flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-[13px] font-semibold t-strong">连板梯队 & 涨跌停池</h2>
          <p className="text-[11px] t-muted">追踪市场空间高度、封板强度与炸板回落</p>
          {status?.[tab] && <p className="text-[11px] t-muted">{marketDataLabel(status[tab])}</p>}
        </div>
        <div className="flex items-center gap-1 p-0.5 rounded-lg" style={{ background: "var(--t-elevated)" }}>
          {(
            [
              ["SEALED", "涨停", counts.SEALED],
              ["BROKEN", "炸板", counts.BROKEN],
              ["LIMIT_DOWN", "跌停", counts.LIMIT_DOWN],
            ] as const
          ).map(([key, label, cnt]) => (
            <button
              key={key}
              onClick={() => setTab(key)}
              className={`px-2 py-1 rounded-md text-[11px] font-medium flex items-center gap-1 transition ${
                tab === key ? "t-btn-primary" : "t-muted hover:t-strong"
              }`}
            >
              <span>{label}</span>
              <span className="mono opacity-85">{status?.[key]?.state === "missing" ? "—" : cnt}</span>
            </button>
          ))}
        </div>
      </div>

      {filtered.length === 0 ? (
        <div className="py-6 text-center text-xs t-muted t-subtle">
          {status?.[tab]?.state === "missing" ? "该池暂无数据" : "当前分组暂无标的"}
        </div>
      ) : tab === "SEALED" ? (
        <div className={`space-y-2 ${compact ? "max-h-[250px] overflow-y-auto pr-1" : ""}`}>
          {groupedByBoard.map(([days, list]) => (
            <div key={days} className="flex items-start gap-2">
              <span
                className={`mono text-[11px] font-semibold px-2 py-0.5 rounded shrink-0 mt-0.5 ${
                  (days ?? 0) >= 3 ? "t-badge-up" : "t-badge-accent"
                }`}
              >
                {days == null ? "连板高度未知" : days === 1 ? "首板" : `${days}连板`}
              </span>
              <div className="flex flex-wrap gap-1.5 flex-1">
                {list.slice(0, compact ? 12 : 30).map((it) => (
                  <button
                    key={it.ts_code}
                    onClick={() => openStockDrawer(it.ts_code, "chips")}
                    className="t-subtle px-2 py-1 text-left hover:border-white/20 transition flex items-center gap-1.5"
                  >
                    <span className="text-xs font-medium t-strong">{it.name}</span>
                    <span className="mono text-[11px] t-up">{formatPct(it.change_pct)}</span>
                    {it.reason_tags[0] && (
                      <span className="text-[10px] t-muted">· {it.reason_tags[0]}</span>
                    )}
                  </button>
                ))}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5 max-h-[240px] overflow-y-auto pr-1">
          {filtered.map((it) => (
            <button
              key={it.ts_code}
              onClick={() => openStockDrawer(it.ts_code, "chips")}
              className="t-subtle px-2.5 py-1.5 text-left hover:border-white/20 transition flex items-center justify-between gap-2"
            >
              <div className="min-w-0">
                <div className="text-xs font-medium t-strong truncate">{it.name}</div>
                <div className="mono text-[10px] t-muted">{it.ts_code}</div>
              </div>
              <span className={`mono text-xs font-medium ${it.change_pct >= 0 ? "t-up" : "t-down"}`}>
                {formatPct(it.change_pct)}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
};
