import React, { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronUp, Play, Square, Wrench, X } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { wsClient } from "../../shared/api/wsClient";
import { useUiStore } from "../../shared/store/useUiStore";
import { MarkdownRenderer } from "../../shared/ui/MarkdownRenderer";
import type { AgentProfile, ToolTraceItem } from "../../shared/types/domain";

interface Props {
  agent: AgentProfile | null;
  onClose: () => void;
}

interface RunMetrics {
  elapsedMs: number;
  stepsUsed: number;
  promptTokens: number;
  cachedTokens: number;
  cacheHitRate: number;
  degradedCount: number;
  status: string;
  truncated: boolean;
  error: string;
}

interface AgentRunApiResponse {
  run_id: string;
  agent_id: string;
  status: string;
  output: string;
  steps_used?: number;
  tool_trace?: ToolTraceItem[];
  usage?: {
    prompt_tokens?: number;
    cached_tokens?: number;
    completion_tokens?: number;
    cache_hit_rate?: number;
    ttft_ms?: number;
  };
  truncated?: boolean;
  error?: string;
}

function buildQuickPrompts(agent: AgentProfile, stockCode: string): Array<{ label: string; prompt: string }> {
  const code = stockCode.trim();
  const target = code || "当前目标标的";

  if (
    agent.scene === "market_analysis" ||
    agent.agent_id === "market_sentiment" ||
    agent.agent_id === "sector_rotation"
  ) {
    return [
      {
        label: "情绪周期与仓位",
        prompt: "请基于最新大盘情绪周期、连板晋级率与封板率给出当前周期定调与建议总仓位上限。",
      },
      {
        label: "主线 vs 电风扇",
        prompt: "请核验近 5 日板块轮动与领涨标杆，区分可持续主线与一日游电风扇行情。",
      },
      {
        label: "连板梯队风控",
        prompt: "请拆解当前涨跌停梯队高度、昨涨停溢价与核按钮占比，给出明日接力/防守风控红线。",
      },
    ];
  }

  if (agent.category === "trading_style") {
    return [
      {
        label: "流派作战卡",
        prompt: `请严格按本流派交易铁律评估 ${target} 是否达到买点，并输出完整「短线作战卡」。`,
      },
      {
        label: "关键点与共振",
        prompt: `请核查 ${target} 的关键枢轴位/VCP收缩、板块姐妹股共振及硬性止损线。`,
      },
      {
        label: "风报比与否决线",
        prompt: `请测算 ${target} 的预期风报比、首笔试仓比例，并列出明确的一票否决证伪条件。`,
      },
    ];
  }

  return [
    {
      label: "短线全景研判",
      prompt: code
        ? `请调取 ${code} 最新全景数据，给出简明实战研判、入场触发条件与硬性止损证伪线。`
        : "请基于最新盘面给出简明研判与风控证伪线。",
    },
    {
      label: "排雷与筹码体检",
      prompt: `请核查 ${target} 的估值分位、公告排雷红线与龙虎榜席位承接质量。`,
    },
    {
      label: "作战预案与仓位",
      prompt: `请结合当前大盘情绪周期，为 ${target} 制定可执行仓位上限与 2R/3R 止盈止损预案。`,
    },
  ];
}

export const AgentRunDrawer: React.FC<Props> = ({ agent, onClose }) => {
  const showToast = useUiStore((s) => s.showToast);
  const [prompt, setPrompt] = useState("请基于最新盘面给出简明研判与风控证伪线。");
  const [stockCode, setStockCode] = useState("");
  const [running, setRunning] = useState(false);
  const [output, setOutput] = useState("");
  const [trace, setTrace] = useState<ToolTraceItem[]>([]);
  const [metrics, setMetrics] = useState<RunMetrics | null>(null);
  const [showTrace, setShowTrace] = useState(true);
  const activeRunRef = useRef<string | null>(null);
  const unsubRef = useRef<(() => void) | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      unsubRef.current?.();
      unsubRef.current = null;
      activeRunRef.current = null;
    };
  }, []);

  useEffect(() => {
    unsubRef.current?.();
    unsubRef.current = null;
    setOutput("");
    setTrace([]);
    setMetrics(null);
    setRunning(false);
    activeRunRef.current = null;
  }, [agent?.agent_id]);

  const quickPrompts = useMemo(
    () => (agent ? buildQuickPrompts(agent, stockCode) : []),
    [agent, stockCode]
  );

  if (!agent) return null;

  const handleRun = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!prompt.trim() || running) return;

    unsubRef.current?.();
    unsubRef.current = null;

    const runId = `run_agt_${Date.now().toString(36)}`;
    activeRunRef.current = runId;
    const startedAt = typeof performance !== "undefined" ? performance.now() : Date.now();
    setRunning(true);
    setOutput("");
    setTrace([]);
    setMetrics(null);

    let streamedSteps = 0;
    let streamedUsage: AgentRunApiResponse["usage"] | undefined;
    const streamedTrace: ToolTraceItem[] = [];

    const unsub = wsClient.subscribe("agent.stream", (msg) => {
      if (!mountedRef.current || activeRunRef.current !== runId) return;
      const p = msg.payload ?? {};
      if (p.run_id !== runId) return;
      if (msg.type === "delta" && p.kind === "text" && typeof p.chunk === "string") {
        setOutput((prev) => prev + p.chunk);
      } else if (msg.type === "tool_end") {
        const item: ToolTraceItem = {
          tool_name: String(p.tool_name || ""),
          latency_ms: Number(p.latency_ms || 0),
          summary_line: String(p.summary_line || ""),
          is_degraded: Boolean(p.is_degraded),
          duplicate_blocked: Boolean(p.duplicate_blocked),
        };
        streamedTrace.push(item);
        setTrace((prev) => [...prev, item]);
      } else if (msg.type === "done") {
        streamedSteps = Number(p.steps_used || 0);
        streamedUsage = (p.usage as AgentRunApiResponse["usage"]) ?? undefined;
      }
    });
    unsubRef.current = unsub;

    try {
      const trimmedCode = stockCode.trim();
      const res = await apiRequest<AgentRunApiResponse>(
        `/api/agents/${encodeURIComponent(agent.agent_id)}/run`,
        {
          method: "POST",
          body: JSON.stringify({
            prompt: prompt.trim(),
            active_stock_code: trimmedCode || undefined,
            run_id: runId,
          }),
        }
      );
      if (mountedRef.current && activeRunRef.current === runId) {
        const elapsedMs = Math.max(
          0,
          Math.round((typeof performance !== "undefined" ? performance.now() : Date.now()) - startedAt)
        );
        const finalTrace = Array.isArray(res.tool_trace) ? res.tool_trace : streamedTrace;
        const usage = res.usage ?? streamedUsage ?? {};
        const promptTokens = Number(usage.prompt_tokens || 0);
        const cachedTokens = Number(usage.cached_tokens || 0);
        const cacheHitRate =
          usage.cache_hit_rate !== undefined
            ? Number(usage.cache_hit_rate)
            : promptTokens > 0
              ? Math.round(Math.min(100, (cachedTokens / promptTokens) * 100) * 10) / 10
              : 0;
        setOutput(res.output || "");
        setTrace(finalTrace);
        setMetrics({
          elapsedMs,
          stepsUsed: Number(res.steps_used ?? streamedSteps ?? 0),
          promptTokens,
          cachedTokens,
          cacheHitRate,
          degradedCount: finalTrace.filter((t) => Boolean(t.is_degraded)).length,
          status: res.status || "completed",
          truncated: Boolean(res.truncated),
          error: String(res.error || ""),
        });
      }
    } catch (err) {
      if (mountedRef.current && activeRunRef.current === runId) {
        showToast(err instanceof Error ? err.message : "试运行失败，请先在设置中配置大模型");
      }
    } finally {
      unsub();
      if (unsubRef.current === unsub) unsubRef.current = null;
      if (mountedRef.current && activeRunRef.current === runId) {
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
    <div
      className="fixed inset-0 z-50 flex justify-end"
      style={{ background: "rgba(0,0,0,0.48)" }}
      onClick={onClose}
    >
      <aside
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-[620px] h-full flex flex-col t-hl-l"
        style={{ background: "var(--t-bg)" }}
      >
        <div
          className="px-4 py-3 t-hl-b flex items-center justify-between"
          style={{ background: "var(--t-surface)" }}
        >
          <div>
            <h3 className="text-sm font-semibold t-strong">试运行 · {agent.name}</h3>
            <p className="text-[11px] t-muted">实时观测流式回答、只读工具查数轨迹与缓存耗时指标</p>
          </div>
          <button type="button" onClick={onClose} className="t-btn-soft p-1.5" aria-label="关闭试运行">
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleRun} className="p-4 t-hl-b space-y-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-1.5 text-xs">
              <span className="text-[11px] t-muted shrink-0">股票代码</span>
              <input
                type="text"
                aria-label="股票代码"
                value={stockCode}
                onChange={(e) => setStockCode(e.target.value)}
                placeholder="可选，如 300308.SZ"
                className="t-subtle px-2.5 py-1 text-xs mono w-40 focus:outline-none"
              />
            </label>
            <div className="flex flex-wrap items-center gap-1.5 flex-1">
              {quickPrompts.map((chip) => (
                <button
                  key={chip.label}
                  type="button"
                  onClick={() => setPrompt(chip.prompt)}
                  className="t-btn-soft px-2 py-0.5 text-[11px]"
                >
                  {chip.label}
                </button>
              ))}
            </div>
          </div>

          <textarea
            rows={3}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="输入测试指令，例如：分析 300308.SZ 最新财报与技术面..."
            className="w-full t-subtle px-3 py-2 text-xs focus:outline-none"
          />
          <div className="flex justify-end gap-2">
            {running ? (
              <button
                type="button"
                onClick={handleStop}
                className="t-badge-up px-3 py-1.5 rounded text-xs flex items-center gap-1"
              >
                <Square className="w-3 h-3" />
                <span>中止运行</span>
              </button>
            ) : (
              <button type="submit" className="t-btn-primary px-3.5 py-1.5 text-xs flex items-center gap-1">
                <Play className="w-3.5 h-3.5" />
                <span>开始试运行</span>
              </button>
            )}
          </div>
        </form>

        <div className="flex-1 overflow-y-auto p-4 space-y-3">
          {metrics && (
            <div
              className="t-subtle px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-[11px] mono"
              aria-label="试运行性能指标"
            >
              <div className="flex flex-wrap items-center gap-2.5 t-muted">
                <span>耗时 {metrics.elapsedMs}ms</span>
                <span>· {metrics.stepsUsed} 步</span>
                <span>· Prompt {metrics.promptTokens} tokens</span>
                <span>· 缓存命中 {metrics.cacheHitRate}%</span>
              </div>
              <div className="flex items-center gap-1.5">
                {metrics.truncated && (
                  <span className="t-badge-warn px-1.5 py-0.2 rounded text-[10px]">
                    输出已达长度上限
                  </span>
                )}
                <span
                  className={`px-1.5 py-0.2 rounded text-[10px] ${
                    metrics.degradedCount > 0 ? "t-badge-warn" : "t-badge-down"
                  }`}
                >
                  {metrics.degradedCount} 降级
                </span>
              </div>
            </div>
          )}

          {trace.length > 0 && (
            <div className="t-subtle p-2.5 space-y-1.5">
              <button
                type="button"
                onClick={() => setShowTrace((v) => !v)}
                className="w-full flex items-center justify-between text-xs font-medium t-strong"
              >
                <span className="flex items-center gap-1.5">
                  <Wrench className="w-3.5 h-3.5" style={{ color: "var(--t-accent)" }} />
                  <span>工具调用轨迹（{trace.length} 步）</span>
                </span>
                {showTrace ? <ChevronUp className="w-3.5 h-3.5 t-muted" /> : <ChevronDown className="w-3.5 h-3.5 t-muted" />}
              </button>
              {showTrace && (
                <div className="space-y-1 pt-1">
                  {trace.map((t, idx) => (
                    <div key={idx} className="t-card px-2.5 py-1.5 text-[11px] flex items-center justify-between gap-2">
                      <span className="t-strong truncate">
                        <span className="mono">{t.tool_name}</span> · {t.summary_line}
                      </span>
                      <span className="flex items-center gap-1.5 shrink-0">
                        {t.is_degraded && (
                          <span className="t-badge-warn px-1 rounded text-[10px]">降级</span>
                        )}
                        <span className="mono t-muted">{t.latency_ms ?? 0}ms</span>
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {running && !output ? (
            <div className="t-subtle p-6 text-center text-xs t-muted animate-pulse">
              Agent 正在查数与推理中...
            </div>
          ) : output ? (
            <div className="t-card p-3.5">
              <MarkdownRenderer content={output} />
            </div>
          ) : metrics?.error ? (
            <div className="t-badge-up p-3.5 rounded-lg text-xs">
              {metrics.error}
            </div>
          ) : (
            <div className="t-subtle p-6 text-center text-xs t-muted">
              点击「开始试运行」验证该 Agent 的工具调用与输出风格。
            </div>
          )}
        </div>
      </aside>
    </div>
  );
};
