import React, { useState } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";
import { apiRequest, formatPct, formatYuan } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import type { DragonTigerRecord } from "../../shared/types/domain";

interface Props {
  records: DragonTigerRecord[];
  onSelectSeat: (seatQuery: string) => void;
}

export const LhbDailyTable: React.FC<Props> = ({ records, onSelectSeat }) => {
  const [expandedCode, setExpandedCode] = useState<string | null>(null);
  const [loadedSeatsByKey, setLoadedSeatsByKey] = useState<Record<string, DragonTigerRecord["seats"]>>({});
  const [loadingSeatKey, setLoadingSeatKey] = useState<string | null>(null);
  const openStockDrawer = useUiStore((s) => s.openStockDrawer);

  const handleToggleExpand = async (rec: DragonTigerRecord) => {
    const isOpen = expandedCode === rec.ts_code;
    if (isOpen) {
      setExpandedCode(null);
      return;
    }
    setExpandedCode(rec.ts_code);
    const key = `${rec.ts_code}-${rec.trade_date}`;
    if (rec.seats.length === 0 && !loadedSeatsByKey[key] && rec.trade_date) {
      setLoadingSeatKey(key);
      try {
        const refreshed = await apiRequest<DragonTigerRecord>(
          `/api/lhb/stock/${encodeURIComponent(rec.ts_code)}/seats?trade_date=${encodeURIComponent(rec.trade_date)}`
        );
        if (refreshed?.seats) {
          setLoadedSeatsByKey((prev) => ({ ...prev, [key]: refreshed.seats }));
        }
      } catch {
        // leave empty gracefully
      } finally {
        setLoadingSeatKey((cur) => (cur === key ? null : cur));
      }
    }
  };

  if (records.length === 0) {
    return (
      <div className="t-card p-8 text-center text-xs t-muted">
        当前交易日暂无龙虎榜明细（非交易日、盘中尚未披露或数据源降级时可切换至前一交易日查看）。
      </div>
    );
  }

  const activeDate = records[0]?.trade_date || "";
  const seatedCount = records.filter((r) => r.seats.length > 0).length;

  return (
    <div className="t-card overflow-hidden">
      <div className="px-3 py-2 t-hl-b flex flex-wrap items-center justify-between gap-2 text-[11px]">
        <div className="flex items-center gap-2">
          <span className="font-semibold t-strong">每日龙虎榜明细</span>
          {activeDate && (
            <span className="t-badge-accent px-1.5 py-0.2 rounded mono text-[10px]">
              榜单日期 {activeDate}
            </span>
          )}
        </div>
        <div className="mono t-muted">
          共 {records.length} 只上榜 · 已载入席位 {seatedCount} 只
        </div>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs border-collapse">
          <thead>
            <tr className="t-hl-b text-[11px] t-muted" style={{ background: "var(--t-elevated)" }}>
              <th className="text-left py-2.5 px-3 font-medium">标的</th>
              <th className="text-left py-2.5 px-2 font-medium">上榜原因与资金标签</th>
              <th className="text-right py-2.5 px-2 font-medium">收盘 / 涨幅</th>
              <th className="text-right py-2.5 px-2 font-medium">龙虎榜净买</th>
              <th className="text-right py-2.5 px-2 font-medium">机构净买</th>
              <th className="text-right py-2.5 px-3 font-medium">席位明细</th>
            </tr>
          </thead>
          <tbody>
            {records.map((rec) => {
              const rowKey = `${rec.ts_code}-${rec.trade_date}`;
              const seats = loadedSeatsByKey[rowKey] ?? rec.seats;
              const isOpen = expandedCode === rec.ts_code;
              const isLoadingSeats = loadingSeatKey === rowKey;
              const quoteColor = rec.change_pct == null ? "t-muted" : rec.change_pct >= 0 ? "t-up" : "t-down";
              const uniqueTags = Array.from(
                new Set(seats.map((s) => s.seat_tag).filter(Boolean) as string[])
              );
              const buySeats = seats.filter((s) => s.direction === "BUY");
              const sellSeats = seats.filter((s) => s.direction === "SELL");

              return (
                <React.Fragment key={`${rec.ts_code}-${rec.trade_date}`}>
                  <tr
                    onClick={() => openStockDrawer(rec.ts_code, "lhb", rec.name)}
                    className="t-hl-b hover:bg-white/[0.03] cursor-pointer transition"
                  >
                    <td className="py-2.5 px-3 whitespace-nowrap">
                      <div className="font-semibold t-strong">{rec.name}</div>
                      <div className="mono text-[10px] t-muted">{rec.ts_code}</div>
                    </td>
                    <td className="py-2.5 px-2 max-w-[320px]">
                      <div className="text-xs t-strong truncate" title={rec.reason}>
                        {rec.reason || "--"}
                      </div>
                      {uniqueTags.length > 0 && (
                        <div className="flex flex-wrap gap-1 mt-1">
                          {uniqueTags.map((tag) => (
                            <button
                              key={tag}
                              onClick={(e) => {
                                e.stopPropagation();
                                onSelectSeat(tag);
                              }}
                              className={`px-1.5 py-0.5 rounded text-[10px] font-medium ${
                                tag === "机构"
                                  ? "t-badge-accent"
                                  : tag === "拉萨散户"
                                  ? "t-subtle t-muted"
                                  : "t-badge-up"
                              }`}
                            >
                              {tag}
                            </button>
                          ))}
                        </div>
                      )}
                    </td>
                    <td className="py-2.5 px-2 text-right mono whitespace-nowrap">
                      <div className="font-medium t-strong">{rec.close.toFixed(2)}</div>
                      <div className={`text-[11px] font-semibold ${quoteColor}`}>
                        {formatPct(rec.change_pct)}
                      </div>
                    </td>
                    <td
                      className={`py-2.5 px-2 text-right mono font-semibold whitespace-nowrap ${
                        rec.net_buy == null ? "t-muted" : rec.net_buy >= 0 ? "t-up" : "t-down"
                      }`}
                    >
                      {formatYuan(rec.net_buy)}
                    </td>
                    <td
                      className={`py-2.5 px-2 text-right mono whitespace-nowrap ${
                        rec.inst_net_buy === null || rec.inst_net_buy === undefined
                          ? "t-muted"
                          : rec.inst_net_buy >= 0
                          ? "t-up"
                          : "t-down"
                      }`}
                    >
                      {rec.inst_net_buy !== null && rec.inst_net_buy !== undefined
                        ? formatYuan(rec.inst_net_buy)
                        : "--"}
                    </td>
                    <td className="py-2.5 px-3 text-right whitespace-nowrap">
                      <button
                        aria-label={`展开席位 ${rec.name}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          void handleToggleExpand(rec);
                        }}
                        className="t-btn-soft px-2 py-1 text-[11px] inline-flex items-center gap-1"
                      >
                        <span>
                          {isOpen ? "收起" : seats.length > 0 ? `席位 (${seats.length})` : "查席位"}
                        </span>
                        {isOpen ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
                      </button>
                    </td>
                  </tr>

                  {isOpen && (
                    <tr className="t-hl-b" style={{ background: "var(--t-elevated)" }}>
                      <td colSpan={6} className="p-3">
                        {isLoadingSeats ? (
                          <div className="text-xs t-muted text-center py-2 animate-pulse">
                            正在按需拉取前五买卖席位明细...
                          </div>
                        ) : seats.length === 0 ? (
                          <div className="text-xs t-muted text-center py-2">
                            该标的暂无前五买卖席位明细
                          </div>
                        ) : (
                          <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
                            <div>
                              <div className="text-[11px] font-semibold t-up mb-1.5">买入前五席位</div>
                              <div className="space-y-1">
                                {buySeats.map((s, idx) => (
                                  <div
                                    key={`b-${idx}`}
                                    className="t-card px-2.5 py-1.5 flex items-center justify-between gap-2 text-[11px]"
                                  >
                                    <button
                                      onClick={() => onSelectSeat(s.seat_name)}
                                      className="text-left hover:underline t-strong truncate flex items-center gap-1.5"
                                    >
                                      <span className="truncate">{s.seat_name}</span>
                                      {s.seat_tag && (
                                        <span className="t-badge-accent px-1.5 py-0.2 rounded text-[10px] shrink-0">
                                          {s.seat_tag}
                                        </span>
                                      )}
                                    </button>
                                    <span className="mono t-up font-medium shrink-0">
                                      买入 {formatYuan(s.buy_amount)}
                                      {s.sell_amount > 0 ? (
                                        <span className="t-muted ml-1">
                                          (净 {s.net_amount >= 0 ? "+" : ""}
                                          {formatYuan(s.net_amount)})
                                        </span>
                                      ) : null}
                                    </span>
                                  </div>
                                ))}
                              </div>
                            </div>

                            <div>
                              <div className="text-[11px] font-semibold t-down mb-1.5">卖出前五席位</div>
                              <div className="space-y-1">
                                {sellSeats.map((s, idx) => (
                                  <div
                                    key={`s-${idx}`}
                                    className="t-card px-2.5 py-1.5 flex items-center justify-between gap-2 text-[11px]"
                                  >
                                    <button
                                      onClick={() => onSelectSeat(s.seat_name)}
                                      className="text-left hover:underline t-strong truncate flex items-center gap-1.5"
                                    >
                                      <span className="truncate">{s.seat_name}</span>
                                      {s.seat_tag && (
                                        <span className="t-subtle px-1.5 py-0.2 rounded text-[10px] t-muted shrink-0">
                                          {s.seat_tag}
                                        </span>
                                      )}
                                    </button>
                                    <span className="mono t-down font-medium shrink-0">
                                      卖出 {formatYuan(s.sell_amount)}
                                      {s.buy_amount > 0 ? (
                                        <span className={`ml-1 ${s.net_amount >= 0 ? "t-up" : "t-muted"}`}>
                                          (净 {s.net_amount >= 0 ? "+" : ""}
                                          {formatYuan(s.net_amount)})
                                        </span>
                                      ) : null}
                                    </span>
                                  </div>
                                ))}
                              </div>
                            </div>
                          </div>
                        )}
                      </td>
                    </tr>
                  )}
                </React.Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
};
