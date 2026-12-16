import React, { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { apiRequest, formatPct } from "../../shared/api/client";
import type { RealtimeQuote, WatchlistItem } from "../../shared/types/domain";
import { useUiStore } from "../../shared/store/useUiStore";

interface Props {
  groups: string[];
  items: WatchlistItem[];
  liveQuotes: Record<string, RealtimeQuote>;
}

const watchlistQuery = { queryKey: ["watchlist"], exact: true };

export const WatchlistCard: React.FC<Props> = ({ groups, items, liveQuotes }) => {
  const queryClient = useQueryClient();
  const [selectedGroup, setSelectedGroup] = useState<string>("全部");
  const [addingCode, setAddingCode] = useState("");
  const [targetGroup, setTargetGroup] = useState("核心主线");
  const [submitting, setSubmitting] = useState(false);

  const openStockDrawer = useUiStore((s) => s.openStockDrawer);
  const showToast = useUiStore((s) => s.showToast);

  const visible = useMemo(() => {
    const base = selectedGroup === "全部" ? items : items.filter((i) => i.group_name === selectedGroup);
    return base.map((it) => {
      const live = liveQuotes[it.ts_code];
      if (!live) return it;
      return {
        ...it,
        price: live.price,
        change_pct: live.change_pct,
        turnover_rate: live.turnover_rate ?? it.turnover_rate,
        volume_ratio: live.volume_ratio ?? it.volume_ratio,
        is_limit_up: live.is_limit_up,
      };
    });
  }, [items, liveQuotes, selectedGroup]);

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    const raw = addingCode.trim();
    if (!raw) return;
    setSubmitting(true);
    try {
      await apiRequest("/api/watchlist", {
        method: "POST",
        body: JSON.stringify({ ts_code: raw, group_name: targetGroup }),
      });
      setAddingCode("");
      showToast(`已将 ${raw.toUpperCase()} 加入「${targetGroup}」`);
      void queryClient.invalidateQueries(watchlistQuery);
    } catch (err) {
      showToast(`添加自选失败：${err instanceof Error ? err.message : "请检查股票代码"}`);
    } finally {
      setSubmitting(false);
    }
  };

  const handleDelete = async (e: React.MouseEvent, item: WatchlistItem) => {
    e.stopPropagation();
    try {
      await apiRequest(
        `/api/watchlist/${encodeURIComponent(item.ts_code)}?group=${encodeURIComponent(item.group_name)}`,
        { method: "DELETE" }
      );
      await queryClient.cancelQueries(watchlistQuery);
      queryClient.setQueryData<Pick<Props, "groups" | "items">>(watchlistQuery.queryKey, (current) => {
        if (!current) return current;
        return {
          ...current,
          items: current.items.filter(
            (entry) => entry.ts_code !== item.ts_code || entry.group_name !== item.group_name
          ),
        };
      });
      showToast(`已移出自选：${item.name || item.ts_code}`);
      void queryClient.invalidateQueries(watchlistQuery);
    } catch {
      showToast("移出自选失败，请稍后重试");
    }
  };

  return (
    <div className="t-card p-3 flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-[13px] font-semibold t-strong">我的关注</h2>
          <p className="text-[11px] t-muted">多分组盯盘池，盘中实时报价自动刷新</p>
        </div>
        <form onSubmit={handleAdd} className="flex items-center gap-1.5">
          <input
            value={addingCode}
            onChange={(e) => setAddingCode(e.target.value)}
            placeholder="输入代码如 300308"
            className="t-subtle px-2.5 py-1 text-xs w-[138px] focus:outline-none focus:border-white/25"
          />
          <select
            value={targetGroup}
            onChange={(e) => setTargetGroup(e.target.value)}
            className="t-subtle px-2 py-1 text-xs focus:outline-none"
          >
            {groups.map((g) => (
              <option key={g} value={g}>
                {g}
              </option>
            ))}
          </select>
          <button
            type="submit"
            disabled={submitting}
            className="t-btn-primary px-2.5 py-1 text-xs flex items-center gap-1 disabled:opacity-50"
          >
            <Plus className="w-3.5 h-3.5" />
            <span>加入</span>
          </button>
        </form>
      </div>

      {/* Group filter pills */}
      <div className="flex flex-wrap items-center gap-1.5">
        {["全部", ...groups].map((g) => (
          <button
            key={g}
            onClick={() => setSelectedGroup(g)}
            className={`px-2.5 py-0.5 rounded-full text-[11px] transition ${
              selectedGroup === g ? "t-badge-accent font-medium" : "t-btn-soft t-muted"
            }`}
          >
            {g}
          </button>
        ))}
      </div>

      {visible.length === 0 ? (
        <div className="py-8 text-center text-xs t-muted t-subtle">
          该分组暂无自选标的，可在上方输入 6 位代码快速添加
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-xs border-collapse">
            <thead>
              <tr className="t-hl-b text-[11px] t-muted">
                <th className="text-left py-1.5 pr-2 font-medium">标的</th>
                <th className="text-left py-1.5 px-2 font-medium">分组 / 行业</th>
                <th className="text-right py-1.5 px-2 font-medium">现价</th>
                <th className="text-right py-1.5 px-2 font-medium">涨跌幅</th>
                <th className="text-right py-1.5 px-2 font-medium">换手 / 量比</th>
                <th className="text-right py-1.5 pl-2 font-medium">直达</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((it) => {
                const isUp = (it.change_pct ?? 0) >= 0;
                return (
                  <tr
                    key={`${it.ts_code}-${it.group_name}`}
                    onClick={() => openStockDrawer(it.ts_code, "financial")}
                    className="t-hl-b last:border-b-0 hover:bg-white/[0.03] cursor-pointer transition"
                  >
                    <td className="py-2 pr-2">
                      <div className="flex items-center gap-1.5">
                        <span className="font-medium t-strong">{it.name || it.ts_code}</span>
                        {it.is_limit_up && (
                          <span className="t-badge-up text-[10px] px-1 rounded">涨停</span>
                        )}
                      </div>
                      <div className="mono text-[10px] t-muted">{it.ts_code}</div>
                    </td>
                    <td className="py-2 px-2">
                      <div className="flex items-center gap-1.5">
                        <span className="t-subtle px-1.5 py-0.5 text-[10px] t-muted">{it.group_name}</span>
                        {it.industry && <span className="text-[11px] t-muted">{it.industry}</span>}
                      </div>
                    </td>
                    <td className="py-2 px-2 text-right mono font-medium t-strong">
                      {it.price !== null && it.price !== undefined ? it.price.toFixed(2) : "--"}
                    </td>
                    <td
                      className={`py-2 px-2 text-right mono font-semibold ${
                        it.change_pct === null || it.change_pct === undefined
                          ? "t-muted"
                          : isUp
                          ? "t-up"
                          : "t-down"
                      }`}
                    >
                      {formatPct(it.change_pct)}
                    </td>
                    <td className="py-2 px-2 text-right mono text-[11px] t-muted">
                      {it.turnover_rate !== null && it.turnover_rate !== undefined
                        ? `${it.turnover_rate.toFixed(2)}%`
                        : "--"}{" "}
                      /{" "}
                      {it.volume_ratio !== null && it.volume_ratio !== undefined
                        ? it.volume_ratio.toFixed(2)
                        : "--"}
                    </td>
                    <td className="py-2 pl-2 text-right whitespace-nowrap">
                      <div className="inline-flex items-center gap-1">
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            openStockDrawer(it.ts_code, "financial");
                          }}
                          className="t-btn-soft px-2 py-0.5 text-[11px]"
                        >
                          财报
                        </button>
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            openStockDrawer(it.ts_code, "news");
                          }}
                          className="t-btn-soft px-2 py-0.5 text-[11px]"
                        >
                          新闻
                        </button>
                        <button
                          onClick={(e) => handleDelete(e, it)}
                          title="移出自选"
                          className="p-1 rounded hover:bg-white/[0.06] t-muted hover:t-up"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
