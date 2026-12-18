import React, { useEffect, useMemo, useState } from "react";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUpDown, ChevronLeft, ChevronRight, Plus, RefreshCw, Search } from "lucide-react";
import { apiRequest, formatPct, formatYuan } from "../../shared/api/client";
import { wsClient } from "../../shared/api/wsClient";
import { useUiStore } from "../../shared/store/useUiStore";
import type { RealtimeQuote, StockListItem, StockListResponse } from "../../shared/types/domain";

type BoardFilter = "ALL" | "MAIN" | "CHINEXT" | "STAR" | "BSE";
type QuickFilter = "ALL" | "LIMIT_UP" | "STRONG" | "HIGH_TURNOVER";
type SortField = "change_pct" | "price" | "turnover_rate" | "amount" | "total_mv" | "pe_ttm";

const QUICK_FILTERS: Array<[QuickFilter, string]> = [
  ["ALL", "全部"],
  ["LIMIT_UP", "涨停"],
  ["STRONG", "强势 >3%"],
  ["HIGH_TURNOVER", "高换手 >5%"],
];

const BOARD_FILTERS: Array<[BoardFilter, string]> = [
  ["ALL", "全市场"],
  ["MAIN", "主板"],
  ["CHINEXT", "创业板"],
  ["STAR", "科创板"],
  ["BSE", "北交所"],
];

const PAGE_SIZE_OPTIONS = [30, 50, 100] as const;

const SOURCE_LABELS: Record<string, string> = {
  tencent: "腾讯实时",
  sina: "新浪实时",
  eastmoney: "东财快照",
  local_fallback: "本地降级",
};

function formatSourceLabel(raw?: string): string {
  if (!raw) return "本地缓存";
  if (SOURCE_LABELS[raw]) return SOURCE_LABELS[raw];
  if (raw.startsWith("cache:")) {
    const inner = raw.slice("cache:".length);
    return `缓存·${SOURCE_LABELS[inner] ?? inner}`;
  }
  if (raw.includes("+")) {
    return raw
      .split("+")
      .map((part) => SOURCE_LABELS[part] ?? part)
      .join("+");
  }
  return raw;
}

function formatClock(iso?: string): string {
  if (!iso) return "";
  const match = iso.match(/T(\d{2}:\d{2}:\d{2})/);
  return match ? match[1] : "";
}

export const StockListPage: React.FC = () => {
  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [quickFilter, setQuickFilter] = useState<QuickFilter>("ALL");
  const [board, setBoard] = useState<BoardFilter>("ALL");
  const [sortField, setSortField] = useState<SortField>("change_pct");
  const [sortDesc, setSortDesc] = useState(true);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<number>(50);
  const [forcingRefresh, setForcingRefresh] = useState(false);
  const [liveQuotes, setLiveQuotes] = useState<Record<string, RealtimeQuote>>({});

  const openStockDrawer = useUiStore((s) => s.openStockDrawer);
  const showToast = useUiStore((s) => s.showToast);
  const queryClient = useQueryClient();

  useEffect(() => {
    const trimmed = searchInput.trim();
    if (trimmed === debouncedSearch) return;
    const timer = window.setTimeout(() => {
      setDebouncedSearch(trimmed);
      setPage(1);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchInput, debouncedSearch]);

  const sortDir = sortDesc ? "desc" : "asc";

  const buildUrl = (forceRefresh = false) => {
    const params = new URLSearchParams({
      search: debouncedSearch,
      board,
      quick_filter: quickFilter,
      sort_by: sortField,
      sort_dir: sortDir,
      page: String(page),
      page_size: String(pageSize),
    });
    if (forceRefresh) params.set("force_refresh", "true");
    return `/api/stocks?${params.toString()}`;
  };

  const queryKey = ["stocks", "list", debouncedSearch, board, quickFilter, sortField, sortDir, page, pageSize] as const;

  const query = useQuery({
    queryKey,
    queryFn: () => apiRequest<StockListResponse>(buildUrl(false)),
    staleTime: 8_000,
    refetchInterval: 15_000,
    placeholderData: keepPreviousData,
  });

  const data = query.data;
  const rows = data?.items ?? [];
  const total = data?.total ?? 0;
  const filteredTotal = data?.filtered_total ?? total;
  const totalPages = Math.max(1, data?.total_pages ?? 1);
  const ttlSec = data?.cache_ttl_seconds ?? 10;
  const sourceLabel = formatSourceLabel(data?.snapshot_source);
  const quoteClock = formatClock(data?.quote_time ?? data?.cached_at);
  const visibleCodesKey = useMemo(() => rows.map((r) => r.ts_code).join(","), [rows]);

  // Clear fast-tier WS overlay once a newer full snapshot arrives
  useEffect(() => {
    setLiveQuotes({});
  }, [data?.snapshot_version, data?.cached_at]);

  // Tier 1 (full-market ~10s): refetch current memory slice whenever backend publishes a newer full snapshot
  useEffect(() => {
    const unsub = wsClient.subscribe("market.stock_list", (msg) => {
      if (msg.type === "snapshot_updated") {
        void queryClient.invalidateQueries({ queryKey: ["stocks", "list"] });
      }
    });
    return () => unsub();
  }, [queryClient]);

  // Tier 2 (visible page ~3s): subscribe to fast-tier quote updates for the rows currently on screen
  useEffect(() => {
    if (!visibleCodesKey) return;
    const codes = visibleCodesKey.split(",");
    const unsub = wsClient.subscribe(
      "market.quotes",
      (msg) => {
        if (msg.type !== "quote_update") return;
        const q = msg.payload as unknown as RealtimeQuote;
        if (!q || !q.ts_code) return;
        setLiveQuotes((prev) => ({ ...prev, [q.ts_code]: q }));
      },
      codes,
    );
    return () => unsub();
  }, [visibleCodesKey]);

  useEffect(() => {
    if (!query.isPlaceholderData && data && data.page !== page) {
      const clampedKey = [
        "stocks",
        "list",
        debouncedSearch,
        board,
        quickFilter,
        sortField,
        sortDir,
        data.page,
        pageSize,
      ] as const;
      const clampedKeyStr = JSON.stringify(clampedKey);
      void queryClient.invalidateQueries({
        queryKey: ["stocks", "list"],
        refetchType: "none",
        predicate: (q) => JSON.stringify(q.queryKey) !== clampedKeyStr,
      });
      queryClient.setQueryData(clampedKey, data);
      setPage(data.page);
    }
  }, [data, query.isPlaceholderData, page, debouncedSearch, board, quickFilter, sortField, sortDir, pageSize, queryClient]);

  const toggleSort = (field: SortField) => {
    if (sortField === field) {
      setSortDesc((v) => !v);
    } else {
      setSortField(field);
      setSortDesc(true);
    }
    setPage(1);
  };

  const handleForceRefresh = async () => {
    if (forcingRefresh) return;
    setForcingRefresh(true);
    try {
      const fresh = await apiRequest<StockListResponse>(buildUrl(true));
      await queryClient.invalidateQueries({ queryKey: ["stocks", "list"], refetchType: "none" });
      const targetKey = [
        "stocks",
        "list",
        debouncedSearch,
        board,
        quickFilter,
        sortField,
        sortDir,
        fresh.page,
        pageSize,
      ] as const;
      queryClient.setQueryData(targetKey, fresh);
      if (fresh.page !== page) {
        setPage(fresh.page);
      }
    } catch {
      showToast("刷新股票行情快照失败");
    } finally {
      setForcingRefresh(false);
    }
  };

  const handleAddWatch = async (e: React.MouseEvent, item: StockListItem) => {
    e.stopPropagation();
    try {
      await apiRequest("/api/watchlist", {
        method: "POST",
        body: JSON.stringify({ ts_code: item.ts_code, group_name: "核心主线" }),
      });
      showToast(`已将 ${item.name} 加入自选`);
      queryClient.invalidateQueries({ queryKey: ["watchlist"] });
    } catch {
      showToast("加入自选失败");
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-[15px] font-semibold t-strong">全 A 股票列表</h1>
            <span className="t-subtle px-2 py-0.5 rounded text-[10px] mono t-muted">
              {ttlSec}s 缓存 · {sourceLabel}
              {quoteClock ? ` · ${quoteClock}` : ""}
              {typeof data?.coverage_pct === "number" && data.coverage_pct > 0 && data.coverage_pct < 99.5
                ? ` · 覆盖 ${data.coverage_pct.toFixed(1)}%`
                : ""}
            </span>
            {data?.is_degraded && (
              <span className="t-badge-warn px-2 py-0.5 rounded text-[10px]">降级分页模式</span>
            )}
          </div>
          <p className="text-[11px] t-muted mt-0.5">
            共 {total.toLocaleString("en-US")} 只 A 股 · 当前命中 {filteredTotal.toLocaleString("en-US")} 只 · 点击任意行打开 5 页签个股研究工作台
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="w-3.5 h-3.5 t-muted absolute left-2.5 top-1/2 -translate-y-1/2" />
            <input
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="代码 / 简称 / 行业 / 概念..."
              className="t-subtle pl-8 pr-3 py-1.5 text-xs w-[220px] focus:outline-none focus:border-white/25"
            />
          </div>
          <button
            type="button"
            onClick={() => void handleForceRefresh()}
            disabled={forcingRefresh}
            className="t-btn-soft px-2.5 py-1.5 text-xs flex items-center gap-1 disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${query.isFetching || forcingRefresh ? "animate-spin" : ""}`} />
            <span>刷新</span>
          </button>
        </div>
      </div>

      {/* Quick filter & board filter chips */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {QUICK_FILTERS.map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => {
                setQuickFilter(key);
                setPage(1);
              }}
              className={`px-2.5 py-1 rounded-lg text-xs transition ${
                quickFilter === key ? "t-btn-primary" : "t-btn-soft t-muted"
              }`}
            >
              {label}
            </button>
          ))}
          <span className="mx-1 h-4 w-px" style={{ background: "var(--t-border)" }} />
          {BOARD_FILTERS.map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => {
                setBoard(key);
                setPage(1);
              }}
              className={`px-2.5 py-1 rounded-lg text-xs transition ${
                board === key ? "t-btn-primary" : "t-btn-soft t-muted"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-1.5 text-[11px] t-muted">
          <span>每页</span>
          <select
            aria-label="每页显示条数"
            value={pageSize}
            onChange={(e) => {
              setPageSize(Number(e.target.value));
              setPage(1);
            }}
            className="t-subtle px-2 py-1 text-xs t-strong mono focus:outline-none"
          >
            {PAGE_SIZE_OPTIONS.map((sz) => (
              <option key={sz} value={sz}>
                {sz} 条
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="t-card overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-xs border-collapse">
            <thead>
              <tr className="t-hl-b text-[11px] t-muted whitespace-nowrap" style={{ background: "var(--t-elevated)" }}>
                <th className="text-left py-2.5 px-3 font-medium whitespace-nowrap">标的</th>
                <th className="text-left py-2.5 px-2 font-medium whitespace-nowrap">行业 / 概念</th>
                <th className="text-right py-2.5 px-2 font-medium whitespace-nowrap">
                  <button type="button" onClick={() => toggleSort("price")} className="inline-flex items-center gap-0.5 hover:t-strong whitespace-nowrap">
                    <span>现价</span>
                    <ArrowUpDown className="w-3 h-3" />
                  </button>
                </th>
                <th className="text-right py-2.5 px-2 font-medium whitespace-nowrap">
                  <button type="button" onClick={() => toggleSort("change_pct")} className="inline-flex items-center gap-0.5 hover:t-strong whitespace-nowrap">
                    <span>涨跌幅</span>
                    <ArrowUpDown className="w-3 h-3" />
                  </button>
                </th>
                <th className="text-right py-2.5 px-2 font-medium whitespace-nowrap">
                  <button type="button" onClick={() => toggleSort("turnover_rate")} className="inline-flex items-center gap-0.5 hover:t-strong whitespace-nowrap">
                    <span>换手率</span>
                    <ArrowUpDown className="w-3 h-3" />
                  </button>
                </th>
                <th className="text-right py-2.5 px-2 font-medium whitespace-nowrap">
                  <button type="button" onClick={() => toggleSort("amount")} className="inline-flex items-center gap-0.5 hover:t-strong whitespace-nowrap">
                    <span>成交额</span>
                    <ArrowUpDown className="w-3 h-3" />
                  </button>
                </th>
                <th className="text-right py-2.5 px-2 font-medium whitespace-nowrap">
                  <button type="button" onClick={() => toggleSort("total_mv")} className="inline-flex items-center gap-0.5 hover:t-strong whitespace-nowrap">
                    <span>市值 / PE</span>
                    <ArrowUpDown className="w-3 h-3" />
                  </button>
                </th>
                <th className="text-right py-2.5 px-3 font-medium whitespace-nowrap">直达研究</th>
              </tr>
            </thead>
            <tbody>
              {query.isLoading && rows.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-10 text-center t-muted">
                    正在加载全 A 股票列表与实时行情快照（首次拉取约需 3–6 秒，盘中分层实时推送）...
                  </td>
                </tr>
              ) : rows.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-10 text-center t-muted">
                    没有匹配当前筛选条件的股票
                  </td>
                </tr>
              ) : (
                rows.map((baseRow) => {
                  const live = liveQuotes[baseRow.ts_code];
                  const s: StockListItem = live
                    ? {
                        ...baseRow,
                        price: live.price ?? baseRow.price,
                        change_pct: live.change_pct ?? baseRow.change_pct,
                        turnover_rate: live.turnover_rate ?? baseRow.turnover_rate,
                        volume_ratio: live.volume_ratio ?? baseRow.volume_ratio,
                        amount: live.amount ?? baseRow.amount,
                        is_limit_up: live.is_limit_up ?? baseRow.is_limit_up,
                        is_limit_down: live.is_limit_down ?? baseRow.is_limit_down,
                      }
                    : baseRow;
                  const isUp = (s.change_pct ?? 0) >= 0;
                  return (
                    <tr
                      key={s.ts_code}
                      onClick={() => openStockDrawer(s.ts_code, "financial")}
                      className="t-hl-b last:border-b-0 hover:bg-white/[0.03] cursor-pointer transition"
                    >
                      <td className="py-2.5 px-3 whitespace-nowrap">
                        <div className="flex items-center gap-1.5">
                          <span className="font-semibold t-strong whitespace-nowrap">{s.name}</span>
                          {s.is_limit_up && (
                            <span className="t-badge-up text-[10px] px-1 rounded whitespace-nowrap shrink-0">涨停</span>
                          )}
                          {s.is_st && (
                            <span className="t-badge-warn text-[10px] px-1 rounded whitespace-nowrap shrink-0">ST</span>
                          )}
                        </div>
                        <div className="mono text-[10px] t-muted">{s.ts_code}</div>
                      </td>
                      <td className="py-2.5 px-2 max-w-[220px]">
                        <div className="t-strong text-xs truncate">{s.industry || "--"}</div>
                        {s.concepts.length > 0 && (
                          <div className="text-[10px] t-muted truncate">{s.concepts.slice(0, 3).join(" · ")}</div>
                        )}
                      </td>
                      <td className="py-2.5 px-2 text-right mono font-medium t-strong">
                        {s.price !== null && s.price !== undefined ? s.price.toFixed(2) : "--"}
                      </td>
                      <td
                        className={`py-2.5 px-2 text-right mono font-semibold ${
                          s.change_pct === null || s.change_pct === undefined
                            ? "t-muted"
                            : isUp
                            ? "t-up"
                            : "t-down"
                        }`}
                      >
                        {formatPct(s.change_pct)}
                      </td>
                      <td className="py-2.5 px-2 text-right mono t-muted">
                        {s.turnover_rate !== null && s.turnover_rate !== undefined
                          ? `${s.turnover_rate.toFixed(2)}%`
                          : "--"}
                      </td>
                      <td className="py-2.5 px-2 text-right mono t-muted">
                        {formatYuan(s.amount)}
                      </td>
                      <td className="py-2.5 px-2 text-right mono t-muted whitespace-nowrap">
                        {formatYuan(s.total_mv)} / {s.pe_ttm ? s.pe_ttm.toFixed(1) : "--"}
                      </td>
                      <td className="py-2.5 px-3 text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-1">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              openStockDrawer(s.ts_code, "financial");
                            }}
                            className="t-btn-soft px-2 py-1 text-[11px]"
                          >
                            财报
                          </button>
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              openStockDrawer(s.ts_code, "news");
                            }}
                            className="t-btn-soft px-2 py-1 text-[11px]"
                          >
                            新闻
                          </button>
                          <button
                            type="button"
                            onClick={(e) => handleAddWatch(e, s)}
                            title="加入自选"
                            className="t-btn-soft p-1"
                          >
                            <Plus className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination bar */}
        <div className="px-3.5 py-2.5 t-hl-t flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="t-muted mono text-[11px]">
            第 {page} / {totalPages} 页 · 共 {filteredTotal.toLocaleString("en-US")} 条
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setPage(1)}
              disabled={page <= 1}
              className="t-btn-soft px-2 py-1 text-[11px] disabled:opacity-40"
            >
              首页
            </button>
            <button
              type="button"
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page <= 1}
              className="t-btn-soft px-2 py-1 text-[11px] inline-flex items-center gap-0.5 disabled:opacity-40"
            >
              <ChevronLeft className="w-3.5 h-3.5" />
              <span>上一页</span>
            </button>
            <button
              type="button"
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={page >= totalPages}
              className="t-btn-soft px-2 py-1 text-[11px] inline-flex items-center gap-0.5 disabled:opacity-40"
            >
              <span>下一页</span>
              <ChevronRight className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setPage(totalPages)}
              disabled={page >= totalPages}
              className="t-btn-soft px-2 py-1 text-[11px] disabled:opacity-40"
            >
              末页
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
