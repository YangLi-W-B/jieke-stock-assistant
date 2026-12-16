import React, { useRef, useState } from "react";
import { AlertTriangle, ChevronDown, ChevronUp, Maximize2, Minimize2, Sparkles, Square } from "lucide-react";
import { apiRequest, formatPct, formatYuan } from "../../shared/api/client";
import { wsClient } from "../../shared/api/wsClient";
import { useUiStore } from "../../shared/store/useUiStore";
import { MarkdownRenderer } from "../../shared/ui/MarkdownRenderer";
import type { MarketDataStatus, MarketOverview, SectorQuote } from "../../shared/types/domain";
import { marketDataLabel } from "./marketDataStatus";

interface Props {
  overview: MarketOverview | null;
  sectors: SectorQuote[];
  sectorStatus?: MarketDataStatus | null;
}

export const AiRibbon: React.FC<Props> = ({ overview, sectors, sectorStatus }) => {
  const [expanded, setExpanded] = useState(false);
  const [fullHeight, setFullHeight] = useState(false);
  const [running, setRunning] = useState(false);
  const [aiReport, setAiReport] = useState<string>("");
  const [truncated, setTruncated] = useState(false);
  const activeRunRef = useRef<string | null>(null);
  const showToast = useUiStore((s) => s.showToast);

  const topSectors = sectors.slice(0, 3);
  const weakSectors = [...sectors].sort((a, b) => a.change_pct - b.change_pct).slice(0, 2);
  const sealedStatus = overview?.pool_status?.SEALED;
  const sealedCount = sealedStatus?.state === "missing" ? null : overview?.limit_up_count;
  const maxBoard = overview?.max_consecutive_boards;
  const breadthDate = overview?.breadth_status?.trade_date;
  const sectorLabel = marketDataLabel(sectorStatus);

  const sh = overview?.indices.find((i) => i.code === "000001.SH") ?? overview?.indices[0];
  const indexDate = sh?.trade_time?.slice(0, 10) ?? overview?.index_status?.trade_date;
  const headline = [
    overview && breadthDate
      ? `${breadthDate} 盘面情绪「${overview.sentiment_label}」（${overview.sentiment_score}）` : null,
    sh && indexDate ? `${indexDate} ${sh.name} ${formatPct(sh.change_pct)}` : null,
    topSectors.length && sectorLabel
      ? `板块（${sectorLabel}）${topSectors.map((s) => `${s.name} ${formatPct(s.change_pct)}`).join("、")}` : null,
  ].filter(Boolean).join("；") || "暂无可汇总的盘面数据";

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
    <div className="t-accent-box px-3.5 py-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0 flex-1">
          <Sparkles className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--t-accent)" }} />
          <span className="text-[11px] font-semibold shrink-0" style={{ color: "var(--t-accent)" }}>
            大盘 AI 脉搏
          </span>
          <p className="text-xs t-strong truncate">{headline}</p>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {running ? (
            <button
              onClick={handleStop}
              className="t-badge-up px-2 py-0.5 rounded text-[11px] flex items-center gap-1"
            >
              <Square className="w-3 h-3" />
              <span>停止分析</span>
            </button>
          ) : (
            <button
              onClick={handleRunAiAnalysis}
              className="t-btn-soft px-2 py-0.5 text-[11px] flex items-center gap-1"
            >
              <Sparkles className="w-3 h-3" style={{ color: "var(--t-accent)" }} />
              <span>{aiReport ? "重新分析" : "AI 深度研判"}</span>
            </button>
          )}
          <button
            onClick={() => setExpanded((v) => !v)}
            className="text-[11px] t-muted hover:t-strong flex items-center gap-0.5"
          >
            <span>{expanded ? "收起" : "展开"}</span>
            {expanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
          </button>
        </div>
      </div>

      {expanded && (
        <div className="mt-2.5 pt-2.5 t-hl-t space-y-3 text-xs">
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
                    <span>模型输出达到长度上限，尾部内容可能不完整；可点击右上角「重新分析」或前往「AI 对话」追问细节。</span>
                  </div>
                )}
              </div>
            </div>
          ) : running ? (
            <div className="t-card p-3 text-xs t-muted animate-pulse">
              大盘情绪分析师正在读取盘面、连板与资金流数据并生成研判...
            </div>
          ) : null}

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div>
              <div className="text-[11px] t-muted mb-1">板块表现 {sectorLabel}</div>
              {topSectors.length ? (
                <ul className="space-y-1">
                  {topSectors.map((s) => (
                    <li key={s.sector_code} className="flex items-center justify-between">
                      <span className="t-strong">{s.name}</span>
                      <span className="mono t-up">
                        {formatPct(s.change_pct)} {s.leader_name ? `· ${s.leader_name}` : ""}
                      </span>
                    </li>
                  ))}
                </ul>
              ) : (
                <span className="t-muted">暂无板块数据</span>
              )}
            </div>

            <div>
              <div className="text-[11px] t-muted mb-1">短线情绪与高度</div>
              <div className="space-y-1">
                <div className="flex justify-between">
                  <span className="t-muted">封板家数</span>
                  <span className="mono t-up">{sealedCount == null ? "暂无数据" : `${sealedCount} 家`}</span>
                </div>
                <div className="flex justify-between">
                  <span className="t-muted">最高连板高度</span>
                  <span className="mono t-strong">{maxBoard == null ? "未知" : `${maxBoard} 板`}</span>
                </div>
                <div className="flex justify-between">
                  <span className="t-muted">承压板块</span>
                  <span className="mono t-down">
                    {weakSectors.map((s) => s.name).join(" / ") || "--"}
                  </span>
                </div>
              </div>
            </div>

            <div>
              <div className="text-[11px] t-muted mb-1">研判数据范围</div>
              <p className="text-[11px] leading-relaxed t-muted">
                研判引用可用的指数、量能、连板梯队与快讯，并标明数据日期和缺口。
              </p>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
