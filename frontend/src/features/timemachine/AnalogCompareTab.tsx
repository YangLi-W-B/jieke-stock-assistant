import React, { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { BookmarkPlus, History, Info, Search, Sparkles } from "lucide-react";
import { apiRequest, formatPct } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import { MarkdownRenderer } from "../../shared/ui/MarkdownRenderer";
import type { StockListItem } from "../../shared/types/domain";
import { AnalogFanChart } from "./AnalogFanChart";
import {
  createReviewNote,
  explainAnalog,
  fetchAnalogScopes,
  parseTimeMachineError,
  searchAnalogs,
} from "./api";
import type {
  AnalogCaseItem,
  AnalogScope,
  AnalogSearchResponse,
  CoachExplainResponse,
  HorizonDays,
  WindowSize,
} from "./types";

interface Props {
  initialCode?: string | null;
}

const SCOPE_LABELS: Record<AnalogScope, string> = {
  concept: "同题材",
  industry: "同行业",
  watchlist_group: "同自选分组",
  all: "全市场",
  self: "自身历史",
};

const COACH_STYLES = [
  { id: "master", label: "短线总教官" },
  { id: "livermore_trend", label: "利弗莫尔" },
  { id: "vcp_momentum", label: "VCP突破" },
  { id: "emotion_relay", label: "龙头接力" },
];

export const AnalogCompareTab: React.FC<Props> = ({ initialCode }) => {
  const showToast = useUiStore((s) => s.showToast);
  const openStockDrawer = useUiStore((s) => s.openStockDrawer);

  const [stockInput, setStockInput] = useState(initialCode || "300308.SZ");
  const [selectedCode, setSelectedCode] = useState(initialCode || "300308.SZ");
  const [showDropdown, setShowDropdown] = useState(false);
  const [windowSize, setWindowSize] = useState<WindowSize>(20);
  const [scope, setScope] = useState<AnalogScope>("concept");
  const [sectorName, setSectorName] = useState("");
  const [watchlistGroup, setWatchlistGroup] = useState("");
  const [horizon, setHorizon] = useState<HorizonDays>(10);
  const [topK, setTopK] = useState<10 | 20 | 30>(10);
  const [highlightedCaseId, setHighlightedCaseId] = useState<string | null>(null);
  const [result, setResult] = useState<AnalogSearchResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState("");
  const [coachAgentId, setCoachAgentId] = useState("livermore_trend");
  const [coachRes, setCoachRes] = useState<CoachExplainResponse | null>(null);
  const [coachNotice, setCoachNotice] = useState("");
  const autoRanCodeRef = useRef<string | null>(null);
  const stockBoxRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!showDropdown) return;
    const handleOutside = (ev: MouseEvent) => {
      if (stockBoxRef.current && !stockBoxRef.current.contains(ev.target as Node)) {
        setShowDropdown(false);
      }
    };
    document.addEventListener("mousedown", handleOutside);
    return () => document.removeEventListener("mousedown", handleOutside);
  }, [showDropdown]);

  const scopesQuery = useQuery({
    queryKey: ["timemachine", "scopes"],
    queryFn: fetchAnalogScopes,
  });

  const stockSuggestQuery = useQuery({
    queryKey: ["timemachine", "stock-suggest", stockInput],
    queryFn: () =>
      apiRequest<{ total: number; items: StockListItem[] }>(
        `/api/stocks?search=${encodeURIComponent(stockInput.trim())}&limit=8`
      ),
    enabled: showDropdown && stockInput.trim().length > 0,
  });

  const searchMutation = useMutation({
    mutationFn: searchAnalogs,
    onSuccess: (data) => {
      setResult(data);
      setErrorMsg("");
      setCoachRes(null);
      setCoachNotice("");
      setHighlightedCaseId(data.cases[0]?.case_id ?? null);
    },
    onError: (err) => {
      const parsed = parseTimeMachineError(err);
      setErrorMsg(parsed.message);
    },
  });

  const runSearch = (codeOverride?: string) => {
    setShowDropdown(false);
    const raw = (codeOverride ?? selectedCode ?? stockInput).trim();
    const code = raw.split(/\s+/)[0] ?? "";
    if (!code) {
      setErrorMsg("请先输入或选择股票代码");
      return;
    }
    searchMutation.mutate({
      ts_code: code,
      window_size: windowSize,
      scope,
      sector_name: scope === "concept" || scope === "industry" ? sectorName : "",
      watchlist_group: scope === "watchlist_group" ? watchlistGroup : "",
      horizon,
      top_k: topK,
    });
  };

  useEffect(() => {
    if (initialCode && autoRanCodeRef.current !== initialCode) {
      autoRanCodeRef.current = initialCode;
      setStockInput(initialCode);
      setSelectedCode(initialCode);
      runSearch(initialCode);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialCode]);

  const saveBookmarkMutation = useMutation({
    mutationFn: async () => {
      if (!result) throw new Error("暂无可收藏的比对结果");
      const hStat = result.horizon_stats[String(horizon)];
      const title = `历史分身收藏 · ${result.stock_name} (${result.end_date}) · ${SCOPE_LABELS[result.effective_scope]}`;
      const content = [
        `- **标的**：${result.stock_name}（\`${result.ts_code}\`） @ \`${result.end_date}\``,
        `- **比对参数**：近 ${result.window_size} 日窗口 · ${SCOPE_LABELS[result.effective_scope]}（扫描 ${result.scanned_stocks} 股 / ${result.scanned_windows} 窗）`,
        hStat
          ? `- **未来 ${horizon} 日统计**：胜率 \`${hStat.win_rate.toFixed(1)}%\`，中位收益 \`${formatPct(hStat.median_return)}\`，中位最大回撤 \`${formatPct(hStat.median_max_drawdown)}\``
          : "",
        "\n### 观察笔记\n- ",
      ]
        .filter(Boolean)
        .join("\n");
      return createReviewNote({
        note_type: "analog",
        ts_code: result.ts_code,
        stock_name: result.stock_name,
        trade_date: result.end_date,
        title,
        content_md: content,
        tags: [SCOPE_LABELS[result.effective_scope], `${result.window_size}日形态`, ...result.resolved_concepts.slice(0, 2)],
        horizon,
        outcome_pct: hStat?.median_return ?? null,
        snapshot: {
          analog_summary: {
            available: true,
            horizon,
            sample_count: hStat?.sample_count ?? result.cases.length,
            win_rate: hStat?.win_rate ?? null,
            median_return: hStat?.median_return ?? null,
            cases: result.cases.slice(0, 5),
          },
        },
        ai_summary: coachRes?.content ?? "",
      });
    },
    onSuccess: () => showToast("已收藏到「复盘笔记与胜率」"),
    onError: (err) => showToast(parseTimeMachineError(err).message),
  });

  const explainMutation = useMutation({
    mutationFn: () => {
      if (!result) throw new Error("请先运行历史分身比对");
      return explainAnalog({
        ts_code: result.ts_code,
        stock_name: result.stock_name,
        end_date: result.end_date,
        window_size: result.window_size,
        horizon,
        agent_id: coachAgentId,
        horizon_stats: result.horizon_stats,
        cases: result.cases,
      });
    },
    onSuccess: (data) => {
      setCoachRes(data);
      setCoachNotice("");
    },
    onError: (err) => {
      const parsed = parseTimeMachineError(err);
      setCoachNotice(parsed.message);
    },
  });

  const activeStats = result?.horizon_stats?.[String(horizon)] ?? null;
  const highlightedCase: AnalogCaseItem | null = useMemo(
    () => result?.cases.find((c) => c.case_id === highlightedCaseId) ?? null,
    [result, highlightedCaseId]
  );

  const conceptOptions = useMemo(() => {
    const s = scopesQuery.data;
    if (!s) return [];
    return Array.from(new Set([...s.concepts, ...s.hot_concepts]));
  }, [scopesQuery.data]);

  return (
    <div className="space-y-3">
      {/* Control Bar */}
      <div className="t-card p-3 flex flex-wrap items-center gap-2 text-xs">
        <div ref={stockBoxRef} className="relative min-w-[200px] flex-1 max-w-[260px]">
          <div className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg t-input">
            <Search className="w-3.5 h-3.5 t-muted shrink-0" />
            <input
              aria-label="搜索股票代码或名称"
              value={stockInput}
              onChange={(e) => {
                setStockInput(e.target.value);
                setSelectedCode(e.target.value.trim());
                setShowDropdown(true);
              }}
              onKeyDown={(e) => {
                if (e.key === "Escape") {
                  setShowDropdown(false);
                } else if (e.key === "Enter") {
                  setShowDropdown(false);
                  runSearch(selectedCode || stockInput.trim());
                }
              }}
              placeholder="输入代码/名称如 300308.SZ"
              className="w-full bg-transparent focus:outline-none text-xs"
            />
          </div>
          {showDropdown && (stockSuggestQuery.data?.items?.length ?? 0) > 0 && (
            <div
              className="absolute left-0 right-0 top-full mt-1 z-40 t-card p-1 max-h-48 overflow-y-auto shadow-xl"
              style={{ background: "var(--t-surface)", borderColor: "var(--t-border-strong)" }}
            >
              {stockSuggestQuery.data!.items.map((item) => (
                <button
                  key={item.ts_code}
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => {
                    setStockInput(`${item.ts_code} ${item.name}`);
                    setSelectedCode(item.ts_code);
                    setShowDropdown(false);
                  }}
                  className="w-full text-left px-2 py-1.5 rounded hover:opacity-90 t-subtle flex items-center justify-between"
                >
                  <span className="t-strong font-medium truncate">{item.name}</span>
                  <span className="mono t-muted ml-2 shrink-0">{item.ts_code}</span>
                </button>
              ))}
            </div>
          )}
        </div>

        <select
          aria-label="比对窗口"
          value={windowSize}
          onChange={(e) => setWindowSize(Number(e.target.value) as WindowSize)}
          className="px-2.5 py-1.5 rounded-lg t-input text-xs"
        >
          {[15, 20, 30, 45].map((w) => (
            <option key={w} value={w}>
              窗口: {w} 日
            </option>
          ))}
        </select>

        <select
          aria-label="比对范围"
          value={scope}
          onChange={(e) => {
            setScope(e.target.value as AnalogScope);
            setSectorName("");
          }}
          className="px-2.5 py-1.5 rounded-lg t-input text-xs"
        >
          {(["concept", "industry", "watchlist_group", "all", "self"] as AnalogScope[]).map((sc) => (
            <option key={sc} value={sc}>
              范围: {SCOPE_LABELS[sc]}
            </option>
          ))}
        </select>

        {scope === "concept" && conceptOptions.length > 0 && (
          <select
            aria-label="指定概念"
            value={sectorName}
            onChange={(e) => setSectorName(e.target.value)}
            className="px-2.5 py-1.5 rounded-lg t-input text-xs max-w-[160px]"
          >
            <option value="">自动识别所属概念</option>
            {conceptOptions.map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        )}

        {scope === "industry" && (scopesQuery.data?.industries?.length ?? 0) > 0 && (
          <select
            aria-label="指定行业"
            value={sectorName}
            onChange={(e) => setSectorName(e.target.value)}
            className="px-2.5 py-1.5 rounded-lg t-input text-xs max-w-[150px]"
          >
            <option value="">自动识别所属行业</option>
            {scopesQuery.data!.industries.map((ind) => (
              <option key={ind} value={ind}>
                {ind}
              </option>
            ))}
          </select>
        )}

        {scope === "watchlist_group" && (
          <select
            aria-label="指定自选分组"
            value={watchlistGroup}
            onChange={(e) => setWatchlistGroup(e.target.value)}
            className="px-2.5 py-1.5 rounded-lg t-input text-xs max-w-[150px]"
          >
            <option value="">全部自选股</option>
            {(scopesQuery.data?.watchlist_groups ?? []).map((g) => (
              <option key={g} value={g}>
                {g}
              </option>
            ))}
          </select>
        )}

        <select
          aria-label="观察周期"
          value={horizon}
          onChange={(e) => setHorizon(Number(e.target.value) as HorizonDays)}
          className="px-2.5 py-1.5 rounded-lg t-input text-xs"
        >
          {[5, 10, 20].map((h) => (
            <option key={h} value={h}>
              预测: 未来 {h} 日
            </option>
          ))}
        </select>

        <select
          aria-label="相似案例数"
          value={topK}
          onChange={(e) => setTopK(Number(e.target.value) as 10 | 20 | 30)}
          className="px-2.5 py-1.5 rounded-lg t-input text-xs"
        >
          {[10, 20, 30].map((k) => (
            <option key={k} value={k}>
              Top {k}
            </option>
          ))}
        </select>

        <button
          onClick={() => runSearch()}
          disabled={searchMutation.isPending}
          className="t-btn-primary px-3 py-1.5 rounded-lg flex items-center gap-1.5 font-medium"
        >
          <History className="w-3.5 h-3.5" />
          <span>{searchMutation.isPending ? "检索中..." : "运行比对"}</span>
        </button>

        {result && (
          <button
            onClick={() => saveBookmarkMutation.mutate()}
            disabled={saveBookmarkMutation.isPending}
            className="t-btn-soft px-2.5 py-1.5 rounded-lg flex items-center gap-1"
          >
            <BookmarkPlus className="w-3.5 h-3.5" />
            <span>收藏为复盘笔记</span>
          </button>
        )}

        {scopesQuery.data && (
          <span className="ml-auto text-[11px] t-muted mono">
            本地仓: {scopesQuery.data.local_stock_count} 股 ·{" "}
            {scopesQuery.data.local_bar_rows.toLocaleString()} 条日线
          </span>
        )}
      </div>

      {errorMsg && (
        <div
          className="t-card p-3 text-xs flex items-center gap-2"
          style={{ borderColor: "rgba(223,90,102,0.45)", color: "#df5a66" }}
        >
          <Info className="w-4 h-4 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      {result && result.scope_note && (
        <div className="t-card px-3 py-2 text-xs t-muted flex items-center gap-2">
          <Info className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--t-accent)" }} />
          <span>{result.scope_note}</span>
        </div>
      )}

      {/* Main Content */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
        {/* Left: Chart + On-Demand AI Coach */}
        <div className="lg:col-span-8 space-y-3">
          <div className="t-card p-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <h3 className="text-sm font-semibold t-strong">
                  {result ? `${result.stock_name} (${result.ts_code})` : "历史分身与概率扇形图"}
                </h3>
                {result?.industry && <span className="t-badge text-[11px]">{result.industry}</span>}
                {result?.resolved_concepts.slice(0, 3).map((c) => (
                  <span key={c} className="t-badge-accent text-[11px]">
                    {c}
                  </span>
                ))}
              </div>
              {result && (
                <span className="text-[11px] t-muted mono">
                  已扫描 {result.scanned_stocks} 股 · {result.scanned_windows.toLocaleString()} 个历史窗口 · 0 Token
                </span>
              )}
            </div>

            <AnalogFanChart
              queryBars={result?.query_bars ?? []}
              matchWindowStartIdx={result?.match_window_start_idx ?? 0}
              fan={
                result?.fan ?? {
                  steps: [],
                  p25: [],
                  p50: [],
                  p75: [],
                  min_vals: [],
                  max_vals: [],
                }
              }
              cases={result?.cases ?? []}
              horizon={result?.horizon ?? horizon}
              highlightedCaseId={highlightedCaseId}
              loading={searchMutation.isPending}
            />

            {highlightedCase && (
              <div className="px-2.5 py-2 rounded-lg t-subtle flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="t-badge-accent">当前高亮分身</span>
                  <button
                    onClick={() => openStockDrawer(highlightedCase.ts_code, "financial", highlightedCase.stock_name)}
                    className="t-strong font-medium hover:underline"
                  >
                    {highlightedCase.stock_name} ({highlightedCase.ts_code})
                  </button>
                  <span className="t-muted mono">
                    {highlightedCase.start_date} ~ {highlightedCase.end_date}
                  </span>
                  <span className="mono t-strong">综合 {highlightedCase.similarity.toFixed(1)}%</span>
                </div>
                <div className="flex items-center gap-3 mono text-[11px] t-muted">
                  <span>形态 {highlightedCase.shape_sim.toFixed(0)}</span>
                  <span>量能 {highlightedCase.volume_sim.toFixed(0)}</span>
                  <span>尺度 {highlightedCase.scale_sim.toFixed(0)}</span>
                  <span>均线 {highlightedCase.ma_sim.toFixed(0)}</span>
                </div>
              </div>
            )}
          </div>

          {/* On-Demand Low-Token AI Explain Card */}
          {result && result.cases.length > 0 && (
            <div className="t-card p-3 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Sparkles className="w-4 h-4" style={{ color: "var(--t-accent)" }} />
                  <span className="text-xs font-semibold t-strong">
                    AI 拆解分身异同（按需单次低耗，绝不自动消耗 Token）
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <select
                    aria-label="选择AI流派"
                    value={coachAgentId}
                    onChange={(e) => setCoachAgentId(e.target.value)}
                    className="px-2 py-1 rounded t-input text-xs"
                  >
                    {COACH_STYLES.map((st) => (
                      <option key={st.id} value={st.id}>
                        {st.label}
                      </option>
                    ))}
                  </select>
                  <button
                    onClick={() => explainMutation.mutate()}
                    disabled={explainMutation.isPending}
                    className="t-btn-primary px-3 py-1 rounded-lg text-xs"
                  >
                    {explainMutation.isPending ? "拆解中..." : "AI 拆解分身异同"}
                  </button>
                </div>
              </div>
              {coachNotice && <p className="text-xs t-muted">{coachNotice}</p>}
              {coachRes && (
                <div className="space-y-1.5 pt-1 t-hl-t">
                  <div className="flex items-center justify-between text-[11px] t-muted">
                    <span>
                      流派视角：<strong className="t-strong">{coachRes.agent_name}</strong>
                    </span>
                    <span className="mono">
                      {coachRes.model} · 输入 {coachRes.prompt_tokens} / 输出 {coachRes.completion_tokens} tok
                    </span>
                  </div>
                  <MarkdownRenderer content={coachRes.content} />
                </div>
              )}
            </div>
          )}
        </div>

        {/* Right: KPI Stats + Top-K Analog Case List */}
        <div className="lg:col-span-4 space-y-3">
          <div className="t-card p-3 space-y-2.5">
            <div className="flex items-center justify-between">
              <h4 className="text-xs font-semibold t-strong">
                未来 {horizon} 日历史概率统计 {activeStats ? `(N=${activeStats.sample_count})` : ""}
              </h4>
              {result && (
                <span className="text-[11px] t-muted">{SCOPE_LABELS[result.effective_scope]}</span>
              )}
            </div>
            <div className="grid grid-cols-2 gap-2">
              <div className="p-2.5 rounded-lg t-subtle">
                <div className="text-[11px] t-muted">历史胜率 (&gt;0%)</div>
                <div className="text-lg font-semibold mono t-strong">
                  {activeStats ? `${activeStats.win_rate.toFixed(1)}%` : "--"}
                </div>
              </div>
              <div className="p-2.5 rounded-lg t-subtle">
                <div className="text-[11px] t-muted">中位收益</div>
                <div
                  className="text-lg font-semibold mono"
                  style={{
                    color:
                      activeStats && activeStats.median_return >= 0
                        ? "var(--t-up, #df5a66)"
                        : "var(--t-down, #34b588)",
                  }}
                >
                  {activeStats ? formatPct(activeStats.median_return) : "--"}
                </div>
              </div>
              <div className="p-2.5 rounded-lg t-subtle">
                <div className="text-[11px] t-muted">盈亏比</div>
                <div className="text-base font-semibold mono t-strong">
                  {activeStats?.profit_loss_ratio != null
                    ? activeStats.profit_loss_ratio.toFixed(2)
                    : "--"}
                </div>
              </div>
              <div className="p-2.5 rounded-lg t-subtle">
                <div className="text-[11px] t-muted">中位最大回撤</div>
                <div className="text-base font-semibold mono" style={{ color: "#34b588" }}>
                  {activeStats ? formatPct(activeStats.median_max_drawdown) : "--"}
                </div>
              </div>
            </div>

            {result && (
              <div className="grid grid-cols-3 gap-1.5 pt-1 text-[11px]">
                {(["5", "10", "20"] as const).map((hk) => {
                  const st = result.horizon_stats[hk];
                  return (
                    <div key={hk} className="px-2 py-1.5 rounded t-subtle text-center">
                      <div className="t-muted">{hk} 日胜率</div>
                      <div className="mono t-strong font-medium">
                        {st ? `${st.win_rate.toFixed(0)}%` : "--"}
                      </div>
                      <div className="mono t-muted">{st ? formatPct(st.median_return) : "--"}</div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          <div className="t-card p-3 space-y-2">
            <div className="flex items-center justify-between">
              <h4 className="text-xs font-semibold t-strong">
                {result ? `Top ${result.cases.length} 历史相似分身` : "历史相似分身"}
              </h4>
              <span className="text-[11px] t-muted">点击高亮扇形轨迹</span>
            </div>

            <div className="space-y-1.5 max-h-[380px] overflow-y-auto pr-0.5">
              {(result?.cases ?? []).length === 0 ? (
                <div className="py-10 text-center text-xs t-muted">
                  {searchMutation.isPending ? "正在扫描本地历史 K 线..." : "运行比对后在此展示最相似的历史案例"}
                </div>
              ) : (
                result!.cases.map((c, idx) => {
                  const ret =
                    horizon === 5
                      ? c.return_5d
                      : horizon === 20
                      ? c.return_20d
                      : c.return_10d;
                  const active = highlightedCaseId === c.case_id;
                  return (
                    <button
                      key={c.case_id}
                      type="button"
                      onMouseEnter={() => setHighlightedCaseId(c.case_id)}
                      onClick={() => setHighlightedCaseId(c.case_id)}
                      className={`w-full text-left p-2 rounded-lg transition border ${
                        active ? "t-badge-accent" : "t-subtle border-transparent hover:opacity-90"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <span className="t-strong font-medium truncate">
                          #{idx + 1} {c.stock_name}{" "}
                          <span className="mono t-muted text-[11px]">{c.ts_code}</span>
                        </span>
                        <span
                          className="mono font-semibold shrink-0"
                          style={{
                            color: (ret ?? 0) >= 0 ? "#df5a66" : "#34b588",
                          }}
                        >
                          {formatPct(ret)}
                        </span>
                      </div>
                      <div className="flex items-center justify-between mt-1 text-[11px] t-muted mono">
                        <span>
                          {c.start_date} ~ {c.end_date}
                        </span>
                        <span>相似 {c.similarity.toFixed(1)}%</span>
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
