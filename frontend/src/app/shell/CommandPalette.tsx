import React, { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Search } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { apiRequest, formatPct } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import type { StockListItem } from "../../shared/types/domain";

export const CommandPalette: React.FC = () => {
  const navigate = useNavigate();
  const cmdOpen = useUiStore((s) => s.cmdOpen);
  const setCmdOpen = useUiStore((s) => s.setCmdOpen);
  const openStockDrawer = useUiStore((s) => s.openStockDrawer);
  const setTheme = useUiStore((s) => s.setTheme);
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (cmdOpen) {
      setQuery("");
      setTimeout(() => inputRef.current?.focus(), 30);
    }
  }, [cmdOpen]);

  const { data } = useQuery({
    queryKey: ["cmd-stocks", query],
    queryFn: () =>
      apiRequest<{ total: number; items: StockListItem[] }>(
        `/api/stocks?search=${encodeURIComponent(query)}&limit=6`
      ),
    enabled: cmdOpen,
  });

  if (!cmdOpen) return null;

  const quickNav = [
    { label: "前往 · 盘面驾驶舱", action: () => navigate("/") },
    { label: "前往 · 股票列表", action: () => navigate("/stocks") },
    { label: "前往 · 龙虎榜", action: () => navigate("/lhb") },
    { label: "前往 · 策略选股", action: () => navigate("/screener") },
    { label: "前往 · 回测中心", action: () => navigate("/backtest") },
    { label: "前往 · K 线时光机（历史分身与盲测复盘）", action: () => navigate("/timemachine") },
    { label: "前往 · AI 对话", action: () => navigate("/chat") },
    { label: "前往 · Agent 工作室", action: () => navigate("/agents") },
    { label: "前往 · 工作流画布", action: () => navigate("/workflow") },
    { label: "前往 · 定时任务", action: () => navigate("/scheduler") },
    { label: "前往 · 系统设置（数据源、大模型与外观）", action: () => navigate("/settings") },
    { label: "切换主题 · 暗夜石墨", action: () => setTheme("graphite") },
    { label: "切换主题 · 暖炭护眼", action: () => setTheme("charcoal") },
    { label: "切换主题 · 雾白纸感", action: () => setTheme("paper") },
  ].filter((c) => !query.trim() || c.label.toLowerCase().includes(query.trim().toLowerCase()));

  return (
    <div
      onClick={() => setCmdOpen(false)}
      className="fixed inset-0 z-50 bg-black/55 flex items-start justify-center pt-16 px-4"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-lg t-card overflow-hidden"
      >
        <div className="p-3 t-hl-b flex items-center gap-2">
          <Search className="w-4 h-4 shrink-0" style={{ color: "var(--t-accent)" }} />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="输入股票代码/简称、或跳转页面..."
            className="flex-1 bg-transparent text-sm focus:outline-none"
          />
          <button onClick={() => setCmdOpen(false)} className="px-1.5 py-0.5 t-btn-soft text-xs mono">
            ESC
          </button>
        </div>

        <div className="max-h-80 overflow-y-auto p-1.5 space-y-1 text-xs">
          {(data?.items ?? []).length > 0 && (
            <>
              <div className="px-2 py-1 t-muted">标的直达</div>
              {data!.items.map((s) => (
                <button
                  key={s.ts_code}
                  onClick={() => {
                    setCmdOpen(false);
                    openStockDrawer(s.ts_code, "financial");
                  }}
                  className="w-full px-2.5 py-2 rounded-md t-subtle flex items-center justify-between hover:opacity-90"
                >
                  <span>
                    <strong className="t-strong">{s.name}</strong>{" "}
                    <span className="t-muted mono ml-1">
                      {s.ts_code}
                      {s.industry ? ` · ${s.industry}` : ""}
                    </span>
                  </span>
                  <span
                    className={`mono font-medium ${
                      (s.change_pct ?? 0) > 0 ? "t-up" : (s.change_pct ?? 0) < 0 ? "t-down" : "t-muted"
                    }`}
                  >
                    {s.price != null ? s.price.toFixed(2) : "--"} ({formatPct(s.change_pct)})
                  </span>
                </button>
              ))}
            </>
          )}

          {quickNav.length > 0 && (
            <>
              <div className="px-2 py-1 mt-1 t-muted">快捷操作</div>
              {quickNav.map((c) => (
                <button
                  key={c.label}
                  onClick={() => {
                    setCmdOpen(false);
                    c.action();
                  }}
                  className="w-full px-2.5 py-1.5 rounded-md text-left hover:opacity-80"
                >
                  {c.label}
                </button>
              ))}
            </>
          )}
        </div>
      </div>
    </div>
  );
};
