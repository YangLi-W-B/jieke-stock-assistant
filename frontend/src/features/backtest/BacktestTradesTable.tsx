import React, { useEffect, useMemo, useState } from "react";
import { formatPct } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import type { BacktestTrade } from "../../shared/types/domain";

interface Props {
  trades: BacktestTrade[];
}

const PAGE_SIZE = 30;

export const BacktestTradesTable: React.FC<Props> = ({ trades }) => {
  const openStockDrawer = useUiStore((s) => s.openStockDrawer);
  const [sideFilter, setSideFilter] = useState<"ALL" | "BUY" | "SELL">("ALL");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return trades.filter((t) => {
      if (sideFilter !== "ALL" && t.side !== sideFilter) return false;
      if (q && !t.ts_code.toLowerCase().includes(q) && !t.name.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [trades, sideFilter, search]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  useEffect(() => {
    setPage(1);
  }, [sideFilter, search, trades]);

  const safePage = Math.min(page, totalPages);
  const pageItems = useMemo(
    () => filtered.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE),
    [filtered, safePage]
  );

  return (
    <div className="t-card overflow-hidden">
      <div className="px-3.5 py-2.5 t-hl-b flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="font-semibold t-strong">逐笔成交明细（{filtered.length}）</div>
        <div className="flex items-center gap-2">
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="过滤代码 / 简称"
            className="w-36 rounded px-2 py-1 text-xs t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
          />
          <div className="inline-flex rounded overflow-hidden" style={{ border: "1px solid var(--t-border)" }}>
            {(["ALL", "BUY", "SELL"] as const).map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => setSideFilter(s)}
                className="px-2 py-1 text-[11px]"
                style={{
                  background: sideFilter === s ? "var(--t-accent-soft)" : "transparent",
                  color: sideFilter === s ? "var(--t-accent)" : "var(--t-muted)",
                }}
              >
                {s === "ALL" ? "全部" : s === "BUY" ? "买入" : "卖出"}
              </button>
            ))}
          </div>
        </div>
      </div>

      {filtered.length === 0 ? (
        <div className="p-6 text-center text-xs t-muted">暂无成交记录</div>
      ) : (
        <div className="overflow-x-auto max-h-80 overflow-y-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="t-hl-b t-muted text-left">
                <th className="py-2 pl-3 pr-2">成交日</th>
                <th className="py-2 px-2">标的</th>
                <th className="py-2 px-2">方向</th>
                <th className="py-2 px-2 text-right">成交价</th>
                <th className="py-2 px-2 text-right">股数</th>
                <th className="py-2 px-2 text-right">成交额</th>
                <th className="py-2 px-2 text-right">费用</th>
                <th className="py-2 px-2 text-right">盈亏%</th>
                <th className="py-2 pl-2 pr-3">触发说明</th>
              </tr>
            </thead>
            <tbody>
              {pageItems.map((t, idx) => (
                <tr key={`${t.trade_date}-${t.ts_code}-${t.side}-${(safePage - 1) * PAGE_SIZE + idx}`} className="t-hl-b">
                  <td className="py-1.5 pl-3 pr-2 mono t-muted">{t.trade_date}</td>
                  <td className="py-1.5 px-2">
                    <button
                      type="button"
                      onClick={() => openStockDrawer(t.ts_code, "financial", t.name)}
                      className="text-left hover:underline"
                    >
                      <span className="font-medium t-strong">{t.name}</span>{" "}
                      <span className="mono text-[11px] t-muted">{t.ts_code}</span>
                    </button>
                  </td>
                  <td className="py-1.5 px-2">
                    <span className={`px-1.5 py-0.5 rounded text-[10px] ${t.side === "BUY" ? "t-badge-up" : "t-badge-down"}`}>
                      {t.side === "BUY" ? "买入" : "卖出"}
                    </span>
                  </td>
                  <td className="py-1.5 px-2 text-right mono t-strong">{t.price.toFixed(2)}</td>
                  <td className="py-1.5 px-2 text-right mono t-muted">{t.shares}</td>
                  <td className="py-1.5 px-2 text-right mono t-muted">{t.amount.toFixed(0)}</td>
                  <td className="py-1.5 px-2 text-right mono t-muted">{t.fee.toFixed(2)}</td>
                  <td
                    className={`py-1.5 px-2 text-right mono font-medium ${
                      t.pnl_pct == null ? "t-muted" : t.pnl_pct > 0 ? "t-up" : t.pnl_pct < 0 ? "t-down" : "t-muted"
                    }`}
                  >
                    {t.pnl_pct == null ? "--" : formatPct(t.pnl_pct)}
                  </td>
                  <td className="py-1.5 pl-2 pr-3 t-muted">{t.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {totalPages > 1 && (
            <div className="px-3.5 py-2 t-hl-t flex items-center justify-between text-[11px] t-muted">
              <span className="mono">
                第 {safePage} / {totalPages} 页 · 共 {filtered.length} 笔
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={safePage <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="t-btn-soft px-2 py-0.5 disabled:opacity-40"
                >
                  上一页
                </button>
                <button
                  type="button"
                  disabled={safePage >= totalPages}
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  className="t-btn-soft px-2 py-0.5 disabled:opacity-40"
                >
                  下一页
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
