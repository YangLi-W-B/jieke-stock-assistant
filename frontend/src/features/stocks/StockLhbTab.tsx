import React from "react";
import { useQuery } from "@tanstack/react-query";
import { apiRequest, formatPct, formatYuan } from "../../shared/api/client";
import type { LhbHistoryItem } from "../../shared/types/domain";

interface Props {
  tsCode: string;
}

export const StockLhbTab: React.FC<Props> = ({ tsCode }) => {
  const query = useQuery({
    queryKey: ["lhb", "stock", tsCode],
    queryFn: () =>
      apiRequest<{ ts_code: string; days: number; items: LhbHistoryItem[] }>(
        `/api/lhb/stock/${encodeURIComponent(tsCode)}?days=90`
      ),
    enabled: Boolean(tsCode),
  });

  if (query.isLoading) {
    return <div className="t-subtle p-6 text-center text-xs t-muted animate-pulse">正在载入近 90 日龙虎榜历史...</div>;
  }

  const items = query.data?.items ?? [];
  if (items.length === 0) {
    return (
      <div className="t-subtle p-6 text-center text-xs t-muted">
        近 90 日该标的暂无龙虎榜上榜记录。
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {items.map((item) => {
        const buySeats = item.seats.filter((s) => s.direction === "BUY").slice(0, 3);
        const sellSeats = item.seats.filter((s) => s.direction === "SELL").slice(0, 3);
        return (
          <div key={`${item.ts_code}-${item.trade_date}`} className="t-subtle p-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex items-center gap-2">
                <span className="mono font-semibold t-strong">{item.trade_date}</span>
                <span className={`mono font-semibold ${item.change_pct == null ? "t-muted" : item.change_pct >= 0 ? "t-up" : "t-down"}`}>
                  {formatPct(item.change_pct)}
                </span>
                <span className="text-[11px] t-muted truncate max-w-[260px]">{item.reason}</span>
              </div>
              <div className="flex items-center gap-3 mono text-[11px]">
                <span className={item.net_buy == null ? "t-muted" : item.net_buy >= 0 ? "t-up font-medium" : "t-down font-medium"}>
                  净买 {formatYuan(item.net_buy)}
                </span>
                {item.inst_net_buy !== null && item.inst_net_buy !== undefined && (
                  <span className="t-badge-accent px-1.5 py-0.5 rounded text-[10px]">
                    机构 {formatYuan(item.inst_net_buy)}
                  </span>
                )}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-4 text-[11px] mono t-muted">
              <span>次日：{formatPct(item.next_1d_pct)}</span>
              <span>3日：{formatPct(item.next_3d_pct)}</span>
              <span>5日：{formatPct(item.next_5d_pct)}</span>
            </div>

            {item.seats.length > 0 && (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2 pt-1 text-[11px]">
                <div className="space-y-1">
                  {buySeats.map((s, i) => (
                    <div key={`b-${i}`} className="flex items-center justify-between gap-2">
                      <span className="truncate t-strong">
                        买：{s.seat_name} {s.seat_tag ? `[${s.seat_tag}]` : ""}
                      </span>
                      <span className="mono t-up shrink-0">{formatYuan(s.net_amount)}</span>
                    </div>
                  ))}
                </div>
                <div className="space-y-1">
                  {sellSeats.map((s, i) => (
                    <div key={`s-${i}`} className="flex items-center justify-between gap-2">
                      <span className="truncate t-muted">
                        卖：{s.seat_name} {s.seat_tag ? `[${s.seat_tag}]` : ""}
                      </span>
                      <span className={`mono shrink-0 ${s.net_amount >= 0 ? "t-up" : "t-down"}`}>
                        卖出 {formatYuan(s.sell_amount)}
                        <span className="text-[10px] opacity-80 ml-1">
                          ({s.net_amount >= 0 ? "净买" : "净卖"} {formatYuan(Math.abs(s.net_amount))})
                        </span>
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
};
