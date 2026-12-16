import React from "react";
import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { apiRequest, formatPct, formatYuan } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import type { SeatActivityResponse } from "../../shared/types/domain";

interface Props {
  seatQuery: string | null;
  onClose: () => void;
}

export const SeatExplorerDrawer: React.FC<Props> = ({ seatQuery, onClose }) => {
  const openStockDrawer = useUiStore((s) => s.openStockDrawer);

  const query = useQuery({
    queryKey: ["lhb", "seat", seatQuery],
    queryFn: () =>
      apiRequest<SeatActivityResponse>(
        `/api/lhb/seats/${encodeURIComponent(seatQuery!)}?days=30`
      ),
    enabled: Boolean(seatQuery),
  });

  if (!seatQuery) return null;
  const data = query.data;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end"
      style={{ background: "rgba(0,0,0,0.45)" }}
      onClick={onClose}
    >
      <aside
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-[540px] h-full flex flex-col t-hl-l"
        style={{ background: "var(--t-bg)" }}
      >
        <div
          className="px-4 py-3 t-hl-b flex items-center justify-between gap-2"
          style={{ background: "var(--t-surface)" }}
        >
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h3 className="text-sm font-semibold t-strong truncate">{seatQuery}</h3>
              {data?.seat_tag && (
                <span className="t-badge-accent px-1.5 py-0.5 rounded text-[10px]">
                  {data.seat_tag}
                </span>
              )}
            </div>
            <p className="text-[11px] t-muted mt-0.5">近 30 日龙虎榜席位轨迹与次日/3日溢价复盘</p>
          </div>
          <button onClick={onClose} className="t-btn-soft p-1.5" aria-label="关闭席位反查">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          {query.isLoading ? (
            <div className="t-subtle p-6 text-center text-xs t-muted animate-pulse">正在检索席位操作历史...</div>
          ) : !data || data.trade_count === 0 ? (
            <div className="t-subtle p-6 text-center text-xs t-muted">
              近 30 日本地龙虎榜库中暂无该席位记录
            </div>
          ) : (
            <>
              <div className="grid grid-cols-3 gap-2.5">
                <div className="t-subtle p-3">
                  <div className="text-[11px] t-muted">上榜次数</div>
                  <div className="mono text-base font-semibold t-strong mt-1">{data.trade_count} 次</div>
                </div>
                <div className="t-subtle p-3">
                  <div className="text-[11px] t-muted">次日胜率 / 均溢价</div>
                  <div className="mono text-sm font-semibold t-up mt-1">
                    {data.win_rate_1d !== null && data.win_rate_1d !== undefined
                      ? `${data.win_rate_1d}%`
                      : "--"}{" "}
                    / {formatPct(data.avg_next_1d_pct)}
                  </div>
                </div>
                <div className="t-subtle p-3">
                  <div className="text-[11px] t-muted">3日平均收益</div>
                  <div
                    className={`mono text-base font-semibold mt-1 ${
                      (data.avg_next_3d_pct ?? 0) >= 0 ? "t-up" : "t-down"
                    }`}
                  >
                    {formatPct(data.avg_next_3d_pct)}
                  </div>
                </div>
              </div>

              <div className="space-y-1.5">
                {data.trades.map((tr, idx) => (
                  <button
                    key={`${tr.ts_code}-${tr.trade_date}-${idx}`}
                    onClick={() => openStockDrawer(tr.ts_code, "lhb", tr.name)}
                    className="w-full t-card p-3 text-left hover:border-white/20 transition flex items-center justify-between gap-2"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-semibold t-strong">{tr.name}</span>
                        <span className="mono text-[10px] t-muted">{tr.ts_code}</span>
                        <span className="mono text-[10px] t-muted">{tr.trade_date}</span>
                      </div>
                      <div className="text-[11px] t-muted mt-0.5 truncate">{tr.seat_name}</div>
                    </div>
                    <div className="text-right mono text-[11px] shrink-0">
                      <div className={tr.seat_net_amount >= 0 ? "t-up font-semibold" : "t-down font-semibold"}>
                        {tr.seat_net_amount >= 0 ? "净买 " : "净卖 "}
                        {formatYuan(Math.abs(tr.seat_net_amount))}
                      </div>
                      <div className="t-muted mt-0.5">
                        次日 {formatPct(tr.next_1d_pct)} · 3日 {formatPct(tr.next_3d_pct)}
                      </div>
                    </div>
                  </button>
                ))}
              </div>
            </>
          )}
        </div>
      </aside>
    </div>
  );
};
