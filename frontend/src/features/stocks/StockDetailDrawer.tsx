import React, { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Maximize2, MessageSquare, Minimize2, Plus, Sparkles, Square, Users, Wrench, X } from "lucide-react";
import { apiRequest, formatPct, formatYuan } from "../../shared/api/client";
import { wsClient } from "../../shared/api/wsClient";
import { type StockResearchTab, useUiStore } from "../../shared/store/useUiStore";
import { MarkdownRenderer } from "../../shared/ui/MarkdownRenderer";
import type {
  AgentProfile,
  DailyBar,
  IntradayPoint,
  NewsItem,
  RealtimeQuote,
  StockFinancialReport,
  StockListItem,
  ToolTraceItem,
} from "../../shared/types/domain";
import { StockKLineChart } from "./StockKLineChart";
import { StockFinancialTab } from "./StockFinancialTab";
import { StockNewsTab } from "./StockNewsTab";
import { StockChipsTab } from "./StockChipsTab";
import { StockLhbTab } from "./StockLhbTab";
import { MultiStylePanelView } from "../agents/MultiStylePanelView";
import { sortTradingStyleAgents } from "../chat/useSessionStyle";

interface DetailResponse {
  ts_code: string;
  stock: StockListItem | null;
  quote: RealtimeQuote | null;
  provider_id: string;
}

interface BarsResponse {
  ts_code: string;
  period: "daily" | "intraday";
  bars?: DailyBar[];
  points?: IntradayPoint[];
}

interface FinancialsResponse {
  ts_code: string;
  report: StockFinancialReport | null;
}

interface NewsResponse {
  ts_code: string;
  items: NewsItem[];
}

const BOARD_LABELS: Record<string, string> = {
  MAIN: "主板",
  CHINEXT: "创业板",
  STAR: "科创板",
  BSE: "北交所",
};

const RESEARCH_TABS: Array<{ id: StockResearchTab; label: string }> = [
  { id: "financial", label: "营收与财务" },
  { id: "news", label: "新闻与公告" },
  { id: "chips", label: "资金与筹码" },
  { id: "lhb", label: "龙虎榜历史" },
  { id: "ai", label: "AI 研报" },
];

function isEtfSymbol(code: string | null, stockName?: string | null, board?: string | null): boolean {
  if (!code) return false;
  if (/^(?:(?:51|56|58)\d{4}|(?:159|501|502)\d{3})\.(SH|SZ)$/i.test(code)) return true;
  if (stockName && /ETF/i.test(stockName) && !board) return true;
  return false;
}

interface StockDetailDrawerProps {
  onNavigate?: (path: string) => void;
}

export const StockDetailDrawer: React.FC<StockDetailDrawerProps> = ({ onNavigate }) => {
  const open = useUiStore((s) => s.stockDrawerOpen);
  const tsCode = useUiStore((s) => s.activeStockCode);
  const subTab = useUiStore((s) => s.stockSubTab);
  const closeDrawer = useUiStore((s) => s.closeStockDrawer);
  const setSubTab = useUiStore((s) => s.setStockSubTab);
  const setActiveStockName = useUiStore((s) => s.setActiveStockName);
  const setCopilotOpen = useUiStore((s) => s.setCopilotOpen);
  const showToast = useUiStore((s) => s.showToast);

  const queryClient = useQueryClient();
  const [fullscreen, setFullscreen] = useState(false);
  const [period, setPeriod] = useState<"daily" | "intraday">("daily");
  const [adjust, setAdjust] = useState<"qfq" | "none">("qfq");
  const [liveQuote, setLiveQuote] = useState<RealtimeQuote | null>(null);
  const [aiLoading, setAiLoading] = useState(false);
  const [aiReport, setAiReport] = useState("");
  const [aiToolTrace, setAiToolTrace] = useState<ToolTraceItem[]>([]);
  const [aiTruncated, setAiTruncated] = useState(false);
  const [aiError, setAiError] = useState("");
  const [aiModeLabel, setAiModeLabel] = useState("全维诊断");
  const [showMultiPanel, setShowMultiPanel] = useState(false);
  const activeRunRef = useRef<string | null>(null);
  const activeCodeRef = useRef<string | null>(tsCode);
  activeCodeRef.current = tsCode;

  // Reset per-stock live quote, AI report, and inline panel view when switching stock
  useEffect(() => {
    setLiveQuote(null);
    setAiReport("");
    setAiToolTrace([]);
    setAiTruncated(false);
    setAiError("");
    setAiLoading(false);
    setShowMultiPanel(false);
    activeRunRef.current = null;
  }, [tsCode]);

  // Subscribe to live WS quotes for active stock while open; unsubscribe cleanly on close/switch
  useEffect(() => {
    if (!open || !tsCode) return;
    const unsub = wsClient.subscribe(
      "market.quotes",
      (msg) => {
        if (msg.type === "quote_update" && msg.payload && msg.payload.ts_code === tsCode) {
          setLiveQuote(msg.payload as unknown as RealtimeQuote);
        } else if (msg.type === "batch" && Array.isArray(msg.payload?.items)) {
          const hit = (msg.payload.items as RealtimeQuote[]).find((q) => q?.ts_code === tsCode);
          if (hit) setLiveQuote(hit);
        }
      },
      [tsCode]
    );
    return () => unsub();
  }, [open, tsCode]);

  // Escape is handled centrally by AppShell (prioritized: CommandPalette -> Copilot -> StockDrawer)

  const detailQuery = useQuery({
    queryKey: ["stock", "detail", tsCode],
    queryFn: () => apiRequest<DetailResponse>(`/api/stocks/${encodeURIComponent(tsCode!)}/detail`),
    enabled: Boolean(open && tsCode),
  });

  const dailyBarsQuery = useQuery({
    queryKey: ["stock", "bars", tsCode, "daily", adjust],
    queryFn: () =>
      apiRequest<BarsResponse>(
        `/api/stocks/${encodeURIComponent(tsCode!)}/bars?period=daily&adjust=${adjust}&limit=120`
      ),
    enabled: Boolean(open && tsCode),
  });

  const intradayBarsQuery = useQuery({
    queryKey: ["stock", "bars", tsCode, "intraday"],
    queryFn: () =>
      apiRequest<BarsResponse>(
        `/api/stocks/${encodeURIComponent(tsCode!)}/bars?period=intraday`
      ),
    enabled: Boolean(open && tsCode && period === "intraday"),
  });

  const isEtfCode = isEtfSymbol(tsCode);

  const financialsQuery = useQuery({
    queryKey: ["stock", "financials", tsCode],
    queryFn: () => apiRequest<FinancialsResponse>(`/api/stocks/${encodeURIComponent(tsCode!)}/financials`),
    enabled: Boolean(open && tsCode && !isEtfCode),
  });

  const newsQuery = useQuery({
    queryKey: ["stock", "news", tsCode],
    queryFn: () => apiRequest<NewsResponse>(`/api/stocks/${encodeURIComponent(tsCode!)}/news?limit=25`),
    enabled: Boolean(open && tsCode),
  });

  const agentsQuery = useQuery({
    queryKey: ["agents"],
    queryFn: () => apiRequest<{ items: AgentProfile[] }>("/api/agents"),
    enabled: Boolean(open),
  });
  const agents = agentsQuery.data?.items ?? [];

  const styleButtons = useMemo(() => {
    const tradingStyles = sortTradingStyleAgents(
      agents.filter((a) => a.category === "trading_style")
    );
    if (tradingStyles.length > 0) {
      return tradingStyles.map((a) => ({
        agent_id: a.agent_id,
        label: a.mention_key || a.name,
        description: a.description || a.name,
      }));
    }
    return [
      { agent_id: "livermore_trend", label: "利弗莫尔", description: "利弗莫尔·关键点趋势手" },
      { agent_id: "vcp_momentum", label: "VCP突破", description: "欧奈尔/米勒维尼·VCP 突破手" },
      { agent_id: "emotion_relay", label: "龙头接力", description: "A 股超短·情绪龙头接力手" },
    ];
  }, [agents]);

  const handleRunStockAi = async (
    mode: "full" | "financial" | "news",
    options?: { agentId?: string; label?: string }
  ) => {
    if (!tsCode) return;
    const targetCode = tsCode;
    const runId = `run_stk_${Date.now().toString(36)}`;
    activeRunRef.current = runId;
    setSubTab("ai");
    setShowMultiPanel(false);
    const defaultLabel =
      mode === "financial" ? "AI 读财报" : mode === "news" ? "AI 提炼利好与风险" : "全维深度研报";
    setAiModeLabel(options?.label || defaultLabel);
    setAiLoading(true);
    setAiReport("");
    setAiToolTrace([]);
    setAiTruncated(false);
    setAiError("");

    const unsub = wsClient.subscribe("agent.stream", (msg) => {
      const p = msg.payload;
      if (p.run_id !== runId || activeCodeRef.current !== targetCode) return;
      if (msg.type === "delta" && p.kind === "text" && typeof p.chunk === "string") {
        setAiReport((prev) => prev + p.chunk);
      } else if (msg.type === "tool_end") {
        const item: ToolTraceItem = {
          tool_name: String(p.tool_name || ""),
          latency_ms: Number(p.latency_ms || 0),
          summary_line: String(p.summary_line || ""),
          is_degraded: Boolean(p.is_degraded),
          duplicate_blocked: Boolean(p.duplicate_blocked),
        };
        setAiToolTrace((prev) => [...prev, item]);
      } else if (msg.type === "error" && typeof p.message === "string") {
        setAiError(p.message);
      }
    });

    try {
      const payload: { mode: "full" | "financial" | "news"; run_id: string; agent_id?: string } = {
        mode,
        run_id: runId,
      };
      if (options?.agentId) payload.agent_id = options.agentId;
      const res = await apiRequest<{
        output: string;
        tool_trace?: ToolTraceItem[];
        truncated?: boolean;
        error?: string;
      }>(
        `/api/ai/stock-report/${encodeURIComponent(targetCode)}`,
        { method: "POST", body: JSON.stringify(payload) }
      );
      if (activeCodeRef.current === targetCode && activeRunRef.current === runId) {
        setAiReport(res.output || "");
        if (Array.isArray(res.tool_trace) && res.tool_trace.length > 0) {
          setAiToolTrace(res.tool_trace);
        }
        setAiTruncated(Boolean(res.truncated));
        if (res.error) setAiError(res.error);
      }
    } catch (err) {
      if (activeCodeRef.current === targetCode) {
        const msg = err instanceof Error ? err.message : "请先在「系统设置 → 大模型网关」启用模型";
        setAiError(msg);
        showToast(msg);
      }
    } finally {
      unsub();
      if (activeRunRef.current === runId) {
        activeRunRef.current = null;
        setAiLoading(false);
      }
    }
  };

  const handleStopStockAi = () => {
    const runId = activeRunRef.current;
    if (!runId) return;
    wsClient.cancel("agent", { run_id: runId });
    apiRequest(`/api/agents/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" }).catch(() => {});
  };

  const stock = detailQuery.data?.stock ?? null;
  const isEtf = isEtfSymbol(tsCode, stock?.name, stock?.board);
  const visibleTabs = useMemo(
    () => (isEtf ? RESEARCH_TABS.filter((t) => t.id !== "financial" && t.id !== "lhb") : RESEARCH_TABS),
    [isEtf]
  );

  useEffect(() => {
    if (open && isEtf && (subTab === "financial" || subTab === "lhb")) {
      setSubTab("chips");
    }
  }, [open, isEtf, subTab, setSubTab]);

  const latestDailyBar = dailyBarsQuery.data?.bars?.length
    ? dailyBarsQuery.data.bars[dailyBarsQuery.data.bars.length - 1]
    : null;
  const quote: RealtimeQuote | null =
    liveQuote ??
    detailQuery.data?.quote ??
    (latestDailyBar && tsCode
      ? {
          ts_code: tsCode,
          name: stock?.name || tsCode,
          price: latestDailyBar.close,
          pre_close: latestDailyBar.pre_close,
          open: latestDailyBar.open,
          high: latestDailyBar.high,
          low: latestDailyBar.low,
          change_pct: latestDailyBar.change_pct,
          volume: latestDailyBar.volume,
          amount: latestDailyBar.amount ?? 0,
          turnover_rate: latestDailyBar.turnover_rate ?? null,
          is_limit_up: false,
          is_limit_down: false,
          trade_time: latestDailyBar.trade_date,
        }
      : null);

  useEffect(() => {
    const resolved = stock?.name || quote?.name || null;
    if (open && resolved) setActiveStockName(resolved);
  }, [open, stock?.name, quote?.name, setActiveStockName]);

  if (!open || !tsCode) return null;

  const isUp = (quote?.change_pct ?? 0) >= 0;

  const handleAddWatchlist = async () => {
    try {
      await apiRequest("/api/watchlist", {
        method: "POST",
        body: JSON.stringify({ ts_code: tsCode, group_name: "核心主线" }),
      });
      showToast(`已将 ${stock?.name || tsCode} 加入自选`);
      queryClient.invalidateQueries({ queryKey: ["watchlist"] });
    } catch {
      showToast("加入自选失败");
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end"
      style={{ background: "rgba(0,0,0,0.48)" }}
      onClick={closeDrawer}
    >
      <aside
        onClick={(e) => e.stopPropagation()}
        className={`h-full flex flex-col t-hl-l transition-all duration-200 ${
          fullscreen ? "w-full" : "w-full max-w-[820px]"
        }`}
        style={{ background: "var(--t-bg)" }}
      >
        {/* Sticky Header */}
        <div
          className="px-4 py-3 t-hl-b flex flex-wrap items-center justify-between gap-3 shrink-0"
          style={{ background: "var(--t-surface)" }}
        >
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold t-strong">
                {stock?.name || quote?.name || tsCode}
              </h2>
              <span className="mono text-xs t-muted">{tsCode}</span>
              {stock?.board && (
                <span className="t-subtle px-1.5 py-0.5 text-[10px] t-muted">
                  {BOARD_LABELS[stock.board] ?? stock.board}
                </span>
              )}
              {stock?.industry && (
                <span className="t-badge-accent px-1.5 py-0.5 rounded text-[10px]">
                  {stock.industry}
                </span>
              )}
              {quote?.is_limit_up && (
                <span className="t-badge-up px-1.5 py-0.5 rounded text-[10px] font-medium">涨停</span>
              )}
            </div>

            <div className="flex flex-wrap items-baseline gap-4 mt-1 text-xs">
              <span className={`mono text-lg font-bold ${isUp ? "t-up" : "t-down"}`}>
                {quote ? quote.price.toFixed(2) : "--"}
              </span>
              <span className={`mono font-semibold ${isUp ? "t-up" : "t-down"}`}>
                {formatPct(quote?.change_pct)}
              </span>
              {(!isEtf || stock?.total_mv != null) && (
                <span className="t-muted mono">
                  总市值 {formatYuan(stock?.total_mv)}
                </span>
              )}
              {(!isEtf || stock?.pe_ttm != null || stock?.pb != null) && (
                <span className="t-muted mono">
                  PE {stock?.pe_ttm ? stock.pe_ttm.toFixed(1) : "--"} · PB {stock?.pb ? stock.pb.toFixed(2) : "--"}
                </span>
              )}
              {isEtf && (
                <span className="t-badge-accent px-1.5 py-0.5 rounded text-[10px]">场内 ETF</span>
              )}
            </div>
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            <button
              onClick={() => setCopilotOpen(true)}
              className="t-btn-primary px-2.5 py-1.5 text-xs flex items-center gap-1"
              title="唤起悬浮主 Agent 追问该标的"
            >
              <MessageSquare className="w-3.5 h-3.5" />
              <span>问 AI</span>
            </button>
            <button
              onClick={handleAddWatchlist}
              className="t-btn-soft px-2.5 py-1.5 text-xs flex items-center gap-1"
            >
              <Plus className="w-3.5 h-3.5" />
              <span>加自选</span>
            </button>
            <button
              onClick={() => setFullscreen((v) => !v)}
              title={fullscreen ? "退出全屏" : "全屏研究模式"}
              className="t-btn-soft p-1.5"
            >
              {fullscreen ? <Minimize2 className="w-4 h-4" /> : <Maximize2 className="w-4 h-4" />}
            </button>
            <button
              onClick={closeDrawer}
              title="关闭抽屉"
              aria-label="关闭抽屉"
              className="t-btn-soft p-1.5"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Scrollable Content */}
        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          <StockKLineChart
            period={period}
            onPeriodChange={setPeriod}
            adjust={adjust}
            onAdjustChange={setAdjust}
            bars={dailyBarsQuery.data?.bars ?? []}
            intradayPoints={intradayBarsQuery.data?.points ?? []}
            loading={period === "daily" ? dailyBarsQuery.isLoading : intradayBarsQuery.isLoading}
            onOpenTimeMachine={() => {
              const targetUrl = `/timemachine?tab=analog&code=${encodeURIComponent(tsCode)}`;
              closeDrawer();
              if (onNavigate) {
                onNavigate(targetUrl);
              } else {
                window.location.assign(targetUrl);
              }
            }}
          />

          {/* Deep Research Tabs */}
          <div className="t-card p-3.5 space-y-3.5">
            <div className="flex flex-wrap items-center gap-1.5 t-hl-b pb-2.5">
              {visibleTabs.map((t) => (
                <button
                  key={t.id}
                  onClick={() => setSubTab(t.id)}
                  className={`px-3 py-1.5 rounded-lg text-xs font-medium transition ${
                    subTab === t.id ? "t-btn-primary" : "t-btn-soft t-muted"
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>

            {subTab === "financial" && !isEtf && (
              <StockFinancialTab
                report={financialsQuery.data?.report ?? null}
                loading={financialsQuery.isLoading}
                onAskAi={() => handleRunStockAi("financial")}
              />
            )}

            {subTab === "news" && (
              <StockNewsTab
                items={newsQuery.data?.items ?? []}
                loading={newsQuery.isLoading}
                onAskAi={() => handleRunStockAi("news")}
              />
            )}

            {subTab === "chips" && (
              <StockChipsTab
                quote={quote}
                bars={dailyBarsQuery.data?.bars ?? []}
                loading={dailyBarsQuery.isLoading}
              />
            )}

            {subTab === "lhb" && !isEtf && <StockLhbTab tsCode={tsCode} />}

            {subTab === "ai" && (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 text-xs font-semibold" style={{ color: "var(--t-accent)" }}>
                    <Sparkles className="w-4 h-4" />
                    <span>
                      {showMultiPanel ? "AI 个股研报 · 多风格并行会诊" : `AI 个股研报 · ${aiModeLabel}`}
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {aiLoading ? (
                      <button
                        onClick={handleStopStockAi}
                        className="t-badge-up px-2.5 py-1 rounded text-xs flex items-center gap-1"
                      >
                        <Square className="w-3 h-3" />
                        <span>停止生成</span>
                      </button>
                    ) : (
                      <>
                        <button onClick={() => handleRunStockAi("full")} className="t-btn-primary px-2.5 py-1 text-xs">
                          全维深研
                        </button>
                        <button onClick={() => handleRunStockAi("financial")} className="t-btn-soft px-2.5 py-1 text-xs">
                          AI 读财报
                        </button>
                        <button onClick={() => handleRunStockAi("news")} className="t-btn-soft px-2.5 py-1 text-xs">
                          AI 提炼利好风险
                        </button>
                      </>
                    )}
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 t-subtle px-2.5 py-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[11px] t-muted">流派专研：</span>
                    {styleButtons.map((sb) => (
                      <button
                        key={sb.agent_id}
                        type="button"
                        disabled={aiLoading}
                        title={sb.description}
                        onClick={() => handleRunStockAi("full", { agentId: sb.agent_id, label: `${sb.label}视角` })}
                        className="t-btn-soft px-2 py-0.5 text-[11px] disabled:opacity-50"
                      >
                        {sb.label}
                      </button>
                    ))}
                  </div>
                  <button
                    type="button"
                    disabled={aiLoading}
                    aria-pressed={showMultiPanel}
                    onClick={() => setShowMultiPanel((v) => !v)}
                    className={`px-2.5 py-1 rounded text-xs flex items-center gap-1 transition disabled:opacity-50 ${
                      showMultiPanel ? "t-btn-primary" : "t-badge-accent"
                    }`}
                  >
                    <Users className="w-3.5 h-3.5" />
                    <span>多风格并行会诊</span>
                  </button>
                </div>

                {showMultiPanel ? (
                  <MultiStylePanelView
                    key={tsCode}
                    agents={agents}
                    targetType="stock"
                    tsCode={tsCode}
                    compact
                  />
                ) : (
                  <div className="space-y-2.5">
                    {aiToolTrace.length > 0 && (
                      <div className="t-subtle px-2.5 py-2 space-y-1.5" aria-label="AI 研报工具查数轨迹">
                        <div className="flex items-center justify-between text-[11px]">
                          <span className="font-medium t-strong flex items-center gap-1.5">
                            <Wrench className="w-3.5 h-3.5" style={{ color: "var(--t-accent)" }} />
                            <span>
                              {aiLoading
                                ? `已实时调取 ${aiToolTrace.length} 项数据工具...`
                                : `已核验 ${aiToolTrace.length} 项数据工具`}
                            </span>
                          </span>
                          {aiTruncated && (
                            <span className="t-badge-warn px-1.5 py-0.2 rounded text-[10px]">
                              输出已达长度上限
                            </span>
                          )}
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          {aiToolTrace.map((t, idx) => (
                            <span
                              key={`${t.tool_name}-${idx}`}
                              title={t.summary_line || t.tool_name}
                              className={`px-1.5 py-0.5 rounded text-[10px] mono ${
                                t.is_degraded ? "t-badge-warn" : "t-card t-muted"
                              }`}
                            >
                              {t.tool_name}
                              {typeof t.latency_ms === "number" ? ` ${t.latency_ms}ms` : ""}
                            </span>
                          ))}
                        </div>
                      </div>
                    )}

                    {aiLoading && !aiReport ? (
                      <div className="t-subtle p-6 text-center text-xs t-muted animate-pulse">
                        {aiToolTrace.length > 0
                          ? `已完成 ${aiToolTrace.length} 项工具核验，正在深度推演并生成作战卡...`
                          : "投研 Agent 正在综合调用行情、技术指标、财报与资讯工具生成报告..."}
                      </div>
                    ) : aiReport ? (
                      <div className="t-subtle p-3.5 space-y-2">
                        {aiTruncated && aiToolTrace.length === 0 && (
                          <div className="t-badge-warn px-2 py-1 rounded text-[11px]">
                            输出已达长度上限，内容可能未完全展开
                          </div>
                        )}
                        <MarkdownRenderer content={aiReport} />
                      </div>
                    ) : aiError ? (
                      <div className="t-badge-up p-3.5 rounded-lg text-xs">
                        {aiError}
                      </div>
                    ) : (
                      <div className="t-accent-box p-4 text-xs t-muted leading-relaxed">
                        点击上方「全维深研」「AI 读财报」「AI 提炼利好风险」或流派专研视角，也可开启「多风格并行会诊」同步推演作战卡。
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </aside>
    </div>
  );
};
