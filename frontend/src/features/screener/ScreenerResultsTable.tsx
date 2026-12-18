import React, { useState } from "react";
import { BookmarkPlus, Bot, Check } from "lucide-react";
import { apiRequest, formatPct } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import type { ScreenerCandidate, ScreenerFieldMeta, ScreenerRunResult } from "../../shared/types/domain";

interface Props {
  result: ScreenerRunResult | null;
  fields?: ScreenerFieldMeta[];
}

const BOARD_LABELS: Record<string, string> = {
  MAIN: "主板",
  CHINEXT: "创业板",
  STAR: "科创板",
  BSE: "北交所",
};

export const ScreenerResultsTable: React.FC<Props> = ({ result, fields = [] }) => {
  const openStockDrawer = useUiStore((s) => s.openStockDrawer);
  const openCopilotWithPrompt = useUiStore((s) => s.openCopilotWithPrompt);
  const showToast = useUiStore((s) => s.showToast);

  const [selected, setSelected] = useState<Record<string, boolean>>({});
  const [addedCodes, setAddedCodes] = useState<Record<string, boolean>>({});
  const [batchAdding, setBatchAdding] = useState(false);

  if (!result) {
    return (
      <div className="t-card p-6 text-center text-xs t-muted">
        选择预设策略或自定义条件，点击「立即选股」扫描有可用日线的标的。
      </div>
    );
  }

  const candidates = result.candidates;
  const coverage = result.coverage;
  const selectedItems = candidates.filter((c) => selected[c.ts_code]);

  const toggleOne = (code: string) => {
    setSelected((prev) => ({ ...prev, [code]: !prev[code] }));
  };

  const handleAddWatchlist = async (items: ScreenerCandidate[]) => {
    if (items.length === 0) return;
    setBatchAdding(true);
    try {
      await Promise.all(
        items.map((c) =>
          apiRequest("/api/watchlist", {
            method: "POST",
            body: JSON.stringify({
              ts_code: c.ts_code,
              group_name: "核心主线",
              note: `选股命中：${result.strategy_name}`,
              tags: ["策略选股"],
            }),
          }),
        ),
      );
      setAddedCodes((prev) => {
        const next = { ...prev };
        items.forEach((c) => {
          next[c.ts_code] = true;
        });
        return next;
      });
      showToast(`已将 ${items.length} 只标的加入自选「核心主线」`);
    } catch {
      showToast("加入自选失败，请稍后重试");
    } finally {
      setBatchAdding(false);
    }
  };

  const handleSendToAi = () => {
    const pool = selectedItems.length > 0 ? selectedItems : candidates.slice(0, 8);
    if (pool.length === 0) return;
    const summary = pool.map((c) => `${c.name}(${c.ts_code}, 收盘${c.close.toFixed(2)}, ${formatPct(c.change_pct)})`).join("、");
    openCopilotWithPrompt(
      `请对策略「${result.strategy_name}」在 ${result.as_of_date} 从 ${result.total_scanned} 只已扫描股票中筛出的候选股做二次精选对比。${
        coverage?.incomplete ? "本次输入覆盖不全，判断限于这批候选。" : ""
      }结合资金、财报与风险给出前 3 优先级排序和证伪线：${summary}`,
    );
  };

  return (
    <div className="t-card overflow-hidden">
      <div className="px-3.5 py-2.5 t-hl-b flex flex-wrap items-center justify-between gap-2">
        <div className="text-xs flex items-center gap-2">
          <span className="font-semibold t-strong">选股结果</span>
          <span className="t-badge-accent px-1.5 py-0.5 rounded mono">{candidates.length} 只命中</span>
          <span className="t-muted mono">
            评估日 {result.as_of_date} · 扫描 {result.total_scanned} 只 · {result.elapsed_ms}ms
          </span>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={batchAdding || candidates.length === 0}
            onClick={() => handleAddWatchlist(selectedItems.length > 0 ? selectedItems : candidates.slice(0, 5))}
            className="t-btn-soft px-2.5 py-1 text-xs inline-flex items-center gap-1 disabled:opacity-50"
          >
            <BookmarkPlus className="w-3.5 h-3.5" />
            {selectedItems.length > 0 ? `批量加自选 (${selectedItems.length})` : "前5加入自选"}
          </button>
          <button
            type="button"
            disabled={candidates.length === 0}
            onClick={handleSendToAi}
            className="t-btn-primary px-2.5 py-1 text-xs inline-flex items-center gap-1 disabled:opacity-50"
          >
            <Bot className="w-3.5 h-3.5" />
            送入 AI 二次精选
          </button>
        </div>
      </div>

      {coverage && (
        <div className="px-3.5 py-2.5 t-hl-b text-xs t-muted space-y-1">
          <p>
            日线 {coverage.daily_bar_date ?? "暂无数据"} · 有效日线 {coverage.daily_bar_count.toLocaleString("zh-CN")} 只
            {" · "}当前名录 {coverage.current_catalog_total.toLocaleString("zh-CN")} 只
            {coverage.historical_request && "（历史评估参考）"}
          </p>
          {coverage.incomplete && <p className="t-warn">数据覆盖不足，结果仅代表已扫描范围。</p>}
          {!coverage.dependencies_known && <p>Python 脚本的字段依赖由脚本决定。缺失数据以空值传入。</p>}
          {Object.keys(coverage.fields).length > 0 && (
            <p>字段覆盖 {Object.entries(coverage.fields).map(([field, count]) =>
              `${fields.find((item) => item.name === field)?.label ?? field} ${count}/${result.total_scanned}`
            ).join(" · ")}</p>
          )}
        </div>
      )}
      {candidates.length === 0 ? (
        <div className="p-6 text-center text-xs t-muted">
          {coverage?.incomplete ? "当前覆盖不足，已扫描数据中暂无可确认的命中。" : "当前条件下暂无命中标的。"}
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="t-hl-b t-muted text-left">
                <th className="py-2 pl-3 pr-2 w-8">选</th>
                <th className="py-2 px-2">标的</th>
                <th className="py-2 px-2">行业 / 板块</th>
                <th className="py-2 px-2 text-right">收盘价</th>
                <th className="py-2 px-2 text-right">涨跌幅</th>
                <th className="py-2 px-2 text-right">5日量比</th>
                <th className="py-2 px-2 text-right">20日涨幅</th>
                <th className="py-2 px-2">命中理由</th>
                <th className="py-2 pl-2 pr-3 text-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {candidates.map((c) => {
                const up = c.change_pct > 0;
                const down = c.change_pct < 0;
                const added = addedCodes[c.ts_code];
                return (
                  <tr
                    key={c.ts_code}
                    className="t-hl-b hover:opacity-95 transition-colors"
                    style={{ background: selected[c.ts_code] ? "var(--t-accent-soft)" : undefined }}
                  >
                    <td className="py-2 pl-3 pr-2">
                      <input
                        type="checkbox"
                        checked={Boolean(selected[c.ts_code])}
                        onChange={() => toggleOne(c.ts_code)}
                      />
                    </td>
                    <td className="py-2 px-2">
                      <button
                        type="button"
                        onClick={() => openStockDrawer(c.ts_code, "financial", c.name)}
                        className="text-left hover:underline"
                      >
                        <div className="font-medium t-strong">{c.name}</div>
                        <div className="text-[11px] t-muted mono">{c.ts_code}</div>
                      </button>
                    </td>
                    <td className="py-2 px-2 t-muted whitespace-nowrap">
                      {c.industry || "--"} · <span className="text-[11px]">{BOARD_LABELS[c.board] ?? c.board}</span>
                    </td>
                    <td className="py-2 px-2 text-right mono t-strong">{c.close.toFixed(2)}</td>
                    <td className={`py-2 px-2 text-right mono font-medium ${up ? "t-up" : down ? "t-down" : "t-muted"}`}>
                      {formatPct(c.change_pct)}
                    </td>
                    <td className="py-2 px-2 text-right mono t-muted">
                      {c.metrics.volume_ratio_5d != null ? Number(c.metrics.volume_ratio_5d).toFixed(2) : "--"}
                    </td>
                    <td className="py-2 px-2 text-right mono t-muted">
                      {c.metrics.return_20d != null ? formatPct(Number(c.metrics.return_20d)) : "--"}
                    </td>
                    <td className="py-2 px-2">
                      <div className="flex flex-wrap gap-1 max-w-xs">
                        {c.matched_reasons.slice(0, 3).map((r, i) => (
                          <span key={i} className="t-subtle px-1.5 py-0.5 text-[11px] t-muted">
                            {r}
                          </span>
                        ))}
                      </div>
                    </td>
                    <td className="py-2 pl-2 pr-3 text-right">
                      <button
                        type="button"
                        disabled={added}
                        onClick={() => handleAddWatchlist([c])}
                        className="t-btn-soft px-2 py-1 text-[11px] inline-flex items-center gap-1 disabled:opacity-60"
                      >
                        {added ? <Check className="w-3 h-3 t-down" /> : <BookmarkPlus className="w-3 h-3" />}
                        {added ? "已加" : "自选"}
                      </button>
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
