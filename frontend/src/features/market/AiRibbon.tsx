import React, { useRef, useState } from "react";
import { AlertTriangle, ChevronDown, ChevronUp, Maximize2, Minimize2, Sparkles, Square } from "lucide-react";
import { apiRequest, formatPct, formatYuan } from "../../shared/api/client";
import { wsClient } from "../../shared/api/wsClient";
import { useUiStore } from "../../shared/store/useUiStore";
import { MarkdownRenderer } from "../../shared/ui/MarkdownRenderer";
import type { MarketDataStatus, MarketFundFlowData, MarketOverview, SectorQuote } from "../../shared/types/domain";

interface Props {
  overview: MarketOverview | null;
  sectors: SectorQuote[];
  fundFlow?: MarketFundFlowData | null;
  sectorStatus?: MarketDataStatus | null;
  defaultExpanded?: boolean;
}

export const AiRibbon: React.FC<Props> = ({
  overview,
  sectors,
  fundFlow,
  sectorStatus,
  defaultExpanded = true,
}) => {
  const [expanded, setExpanded] = useState(defaultExpanded);
  const [fullHeight, setFullHeight] = useState(false);
  const [running, setRunning] = useState(false);
  const [aiReport, setAiReport] = useState<string>("");
  const [truncated, setTruncated] = useState(false);
  const activeRunRef = useRef<string | null>(null);
  const showToast = useUiStore((s) => s.showToast);

  const topSectors = sectors.slice(0, 3);
  const weakSectors = [...sectors].sort((a, b) => a.change_pct - b.change_pct).slice(0, 3);
  const sectorFlows = (fundFlow?.sector_flows ?? []).filter(
    (f): f is typeof f & { net_inflow: number } => typeof f.net_inflow === "number"
  );
  const inflowSectors = [...sectorFlows]
    .filter((f) => f.net_inflow > 0)
    .sort((a, b) => b.net_inflow - a.net_inflow);
  const outflowSectors = [...sectorFlows]
    .filter((f) => f.net_inflow < 0)
    .sort((a, b) => a.net_inflow - b.net_inflow);
  const topInflows = inflowSectors.slice(0, 2);
  const topOutflows = outflowSectors.slice(0, 1);
  const maxBoard = overview?.max_consecutive_boards;

  const handleRunAiAnalysis = async () => {
    const runId = `run_mkt_${Date.now().toString(36)}`;
    activeRunRef.current = runId;
    setExpanded(true);
    setRunning(true);
    setAiReport("");
    setTruncated(false);

    const unsub = wsClient.subscribe("agent.stream", (msg) => {
      const p = msg.payload;
      if (p.run_id !== runId) return;
      if (msg.type === "delta" && p.kind === "text" && typeof p.chunk === "string") {
        setAiReport((prev) => prev + p.chunk);
      } else if (msg.type === "done" && p.truncated === true) {
        setTruncated(true);
      }
    });

    try {
      const res = await apiRequest<{ run_id: string; output: string; truncated?: boolean }>("/api/ai/market-analysis", {
        method: "POST",
        body: JSON.stringify({ run_id: runId }),
      });
      if (activeRunRef.current === runId) {
        setAiReport(res.output);
        setTruncated(Boolean(res.truncated));
      }
    } catch (err) {
      showToast(err instanceof Error ? err.message : "请先在「系统设置 → 大模型网关」启用模型");
    } finally {
      unsub();
      if (activeRunRef.current === runId) {
        activeRunRef.current = null;
        setRunning(false);
      }
    }
  };

  const handleStop = () => {
    const runId = activeRunRef.current;
    if (!runId) return;
    wsClient.cancel("agent", { run_id: runId });
    apiRequest(`/api/agents/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" }).catch(() => {});
  };

  return (
    <div className="t-accent-box px-3.5 py-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <Sparkles className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--t-accent)" }} />
          <span className="text-xs font-semibold shrink-0" style={{ color: "var(--t-accent)" }}>
            大盘 AI 脉搏
          </span>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {running ? (
            <button
              type="button"
              onClick={handleStop}
              className="t-badge-up px-2.5 py-1 rounded-md text-[11px] flex items-center gap-1"
            >
              <Square className="w-3 h-3" />
              <span>停止分析</span>
            </button>
          ) : (
            <button
              type="button"
              onClick={handleRunAiAnalysis}
              className="t-btn-primary px-2.5 py-1 rounded-md text-[11px] flex items-center gap-1"
            >
              <Sparkles className="w-3 h-3" />
              <span>{aiReport ? "重新研判" : "AI 深度研判"}</span>
            </button>
          )}
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="text-[11px] t-muted hover:t-strong flex items-center gap-0.5 px-1"
          >
            <span>{expanded ? "收起" : "展开"}</span>
            {expanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
          </button>
        </div>
      </div>

      {expanded && (
        <div className="mt-2.5 pt-2.5 t-hl-t space-y-2.5 text-xs">
          {aiReport ? (
            <div className="t-card overflow-hidden">
              <div className="px-3 py-1.5 t-hl-b flex items-center justify-between gap-2 text-[11px]">
                <span className="t-muted">大盘情绪分析师 · 研判报告</span>
                <button
                  type="button"
                  onClick={() => setFullHeight((v) => !v)}
                  className="t-btn-soft px-2 py-0.5 text-[11px] inline-flex items-center gap-1"
                >
                  {fullHeight ? <Minimize2 className="w-3 h-3" /> : <Maximize2 className="w-3 h-3" />}
                  <span>{fullHeight ? "紧凑高度" : "展开全文"}</span>
                </button>
              </div>
              <div className={`p-3.5 ${fullHeight ? "" : "max-h-[420px] overflow-y-auto"}`}>
                <MarkdownRenderer content={aiReport} />
                {truncated && (
                  <div className="mt-3 t-badge-warn px-2.5 py-1.5 rounded-md text-[11px] flex items-center gap-1.5">
                    <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                    <span>模型输出达到长度上限，尾部内容可能不完整；可点击「重新研判」或前往「AI 对话」追问细节。</span>
                  </div>
                )}
              </div>
            </div>
          ) : running ? (
            <div className="t-card p-3 text-xs t-muted animate-pulse">
              大盘情绪分析师正在读取盘面、连板与资金流数据并生成研判...
            </div>
          ) : null}

          <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
            <div className="t-subtle px-3 py-2 space-y-1.5">
              <div className="flex items-center justify-between text-[11px] t-muted">
                <span>领涨主线</span>
                {sectorStatus?.trade_date && <span className="mono">{sectorStatus.trade_date}</span>}
              </div>
              {topSectors.length ? (
                <ul className="space-y-1">
                  {topSectors.map((s) => (
                    <li key={s.sector_code} className="flex items-center justify-between gap-2">
                      <span className="t-strong truncate">{s.name}</span>
                      <span className="mono t-up shrink-0">
                        {formatPct(s.change_pct)} {s.leader_name ? `· ${s.leader_name}` : ""}
                      </span>
                    </li>
                  ))}
                </ul>
              ) : (
                <span className="t-muted">暂无板块数据</span>
              )}
            </div>

            <div className="t-subtle px-3 py-2 space-y-1.5">
              <div className="flex items-center justify-between text-[11px] t-muted">
                <span>领跌承压</span>
                <span className="mono">弱势方向</span>
              </div>
              {weakSectors.length ? (
                <ul className="space-y-1">
                  {weakSectors.map((s) => (
                    <li key={s.sector_code} className="flex items-center justify-between gap-2">
                      <span className="t-strong truncate">{s.name}</span>
                      <span className="mono t-down shrink-0">{formatPct(s.change_pct)}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <span className="t-muted">暂无板块数据</span>
              )}
            </div>

            <div className="t-subtle px-3 py-2 space-y-1.5">
              <div className="flex items-center justify-between text-[11px] t-muted">
                <span>主力资金动向</span>
                {sectorFlows.length > 0 ? (
                  <span className="mono">
                    <span className="t-up">流入 {inflowSectors.length}</span>
                    <span className="mx-1">/</span>
                    <span className="t-down">流出 {outflowSectors.length}</span>
                  </span>
                ) : (
                  <span className="mono">
                    {maxBoard != null ? `连板高度 ${maxBoard}板` : "资金监测"}
                  </span>
                )}
              </div>
              {sectorFlows.length > 0 ? (
                <ul className="space-y-1">
                  {topInflows.map((f) => (
                    <li key={`in-${f.name}`} className="flex items-center justify-between gap-2">
                      <span className="t-strong truncate">{f.name}</span>
                      <span className="mono t-up shrink-0">+{formatYuan(f.net_inflow)}</span>
                    </li>
                  ))}
                  {topOutflows.map((f) => (
                    <li key={`out-${f.name}`} className="flex items-center justify-between gap-2">
                      <span className="t-muted truncate">{f.name}</span>
                      <span className="mono t-down shrink-0">{formatYuan(f.net_inflow)}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <div className="text-[11px] t-muted py-1">
                  行业主力净流数据更新中，可在「资金与 ETF」查看完整流向。
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
