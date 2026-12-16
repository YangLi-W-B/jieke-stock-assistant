import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Play,
  Sparkles,
  Square,
  Wrench,
} from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { wsClient } from "../../shared/api/wsClient";
import { useUiStore } from "../../shared/store/useUiStore";
import { MarkdownRenderer } from "../../shared/ui/MarkdownRenderer";
import type {
  AgentProfile,
  PanelAnalysisResult,
  PanelMemberResult,
  PanelTotalUsage,
  PanelUsageStats,
  PanelVerdictResult,
  ToolTraceItem,
} from "../../shared/types/domain";

export interface MultiStylePanelViewProps {
  agents: AgentProfile[];
  targetType: "stock" | "market";
  tsCode?: string;
  sessionId?: string | null;
  initialSelectedIds?: string[];
  compact?: boolean;
  allowTargetSwitch?: boolean;
  onCompleted?: (res: PanelAnalysisResult) => void;
}

const DEFAULT_PANEL_STYLE_IDS = ["livermore_trend", "vcp_momentum", "emotion_relay"];

const CATEGORY_ORDER: Record<string, number> = {
  trading_style: 0,
  specialist: 1,
  master: 2,
  custom: 3,
};

const EMPTY_USAGE: PanelUsageStats = {
  prompt_tokens: 0,
  cached_tokens: 0,
  completion_tokens: 0,
  cache_hit_rate: 0,
  ttft_ms: 0,
};

type PanelStage = "idle" | "prefetching" | "reasoning" | "verdict" | "done" | "aborted" | "error";

interface SnapshotMeta {
  trace: ToolTraceItem[];
  latencyMs: number;
  degradedCount: number;
  chars: number;
  stockName?: string | null;
}

function pickDefaultSelectedIds(selectable: AgentProfile[], initial?: string[]): string[] {
  if (initial && initial.length > 0) return initial.slice(0, 4);
  if (selectable.length === 0) return [...DEFAULT_PANEL_STYLE_IDS];
  const available = new Set(selectable.map((a) => a.agent_id));
  const defaultsPresent = DEFAULT_PANEL_STYLE_IDS.filter((id) => available.has(id));
  if (defaultsPresent.length >= 2) return defaultsPresent;
  const merged = [...defaultsPresent];
  for (const a of selectable) {
    if (!merged.includes(a.agent_id)) merged.push(a.agent_id);
    if (merged.length >= 3) break;
  }
  return merged;
}

function normalizeUsage(raw: unknown): PanelUsageStats {
  if (!raw || typeof raw !== "object") return { ...EMPTY_USAGE };
  const obj = raw as Record<string, unknown>;
  return {
    prompt_tokens: Number(obj.prompt_tokens || 0),
    cached_tokens: Number(obj.cached_tokens || 0),
    completion_tokens: Number(obj.completion_tokens || 0),
    cache_hit_rate: Number(obj.cache_hit_rate || 0),
    ttft_ms: Number(obj.ttft_ms || 0),
  };
}

function statusBadge(status: string): { label: string; className: string } {
  switch (status) {
    case "completed":
      return { label: "已完成", className: "t-badge-down" };
    case "running":
      return { label: "推演中", className: "t-badge-accent" };
    case "aborted":
      return { label: "已中止", className: "t-badge-warn" };
    case "error":
      return { label: "失败", className: "t-badge-up" };
    default:
      return { label: "等待中", className: "t-subtle t-muted" };
  }
}

export const MultiStylePanelView: React.FC<MultiStylePanelViewProps> = ({
  agents,
  targetType,
  tsCode = "",
  sessionId = null,
  initialSelectedIds,
  compact = false,
  allowTargetSwitch = false,
  onCompleted,
}) => {
  const showToast = useUiStore((s) => s.showToast);

  const selectableAgents = useMemo(() => {
    const pool = agents.filter((a) => a.agent_id !== "chief_editor");
    const list = pool.length >= 2 ? pool : agents;
    return [...list].sort((a, b) => {
      const oa = CATEGORY_ORDER[a.category ?? "custom"] ?? 3;
      const ob = CATEGORY_ORDER[b.category ?? "custom"] ?? 3;
      return oa - ob;
    });
  }, [agents]);

  const editorAgent = useMemo(
    () =>
      agents.find((a) => a.agent_id === "chief_editor") ??
      agents.find((a) => a.agent_id === "master") ??
      null,
    [agents]
  );

  const [currentTarget, setCurrentTarget] = useState<"stock" | "market">(targetType);
  const [stockCode, setStockCode] = useState(tsCode);
  const [question, setQuestion] = useState("");
  const [selectedIds, setSelectedIds] = useState<string[]>(() =>
    pickDefaultSelectedIds(selectableAgents, initialSelectedIds)
  );
  const [running, setRunning] = useState(false);
  const [stage, setStage] = useState<PanelStage>("idle");
  const [snapshotMeta, setSnapshotMeta] = useState<SnapshotMeta | null>(null);
  const [showSnapshotTrace, setShowSnapshotTrace] = useState(false);
  const [members, setMembers] = useState<PanelMemberResult[]>([]);
  const [verdict, setVerdict] = useState<PanelVerdictResult | null>(null);
  const [totalUsage, setTotalUsage] = useState<PanelTotalUsage | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [collapsedIds, setCollapsedIds] = useState<Record<string, boolean>>({});

  const hasUserToggledRef = useRef(false);
  const activeRunRef = useRef<string | null>(null);
  const unsubRef = useRef<(() => void) | null>(null);
  const mountedRef = useRef(true);
  const runningRef = useRef(false);
  runningRef.current = running;
  const prevTargetPropRef = useRef(targetType);
  const prevTsCodePropRef = useRef(tsCode);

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
    if (prevTargetPropRef.current === targetType) return;
    prevTargetPropRef.current = targetType;
    if (!runningRef.current) setCurrentTarget(targetType);
  }, [targetType]);

  useEffect(() => {
    if (prevTsCodePropRef.current === tsCode) return;
    prevTsCodePropRef.current = tsCode;
    if (!runningRef.current && tsCode !== undefined) setStockCode(tsCode);
  }, [tsCode]);

  useEffect(() => {
    if (hasUserToggledRef.current) return;
    if (initialSelectedIds && initialSelectedIds.length > 0) return;
    if (selectableAgents.length === 0) return;
    setSelectedIds(pickDefaultSelectedIds(selectableAgents));
  }, [selectableAgents, initialSelectedIds]);

  const toggleStyle = (agentId: string) => {
    if (running) return;
    hasUserToggledRef.current = true;
    setSelectedIds((prev) => {
      if (prev.includes(agentId)) {
        return prev.filter((id) => id !== agentId);
      }
      if (prev.length >= 4) {
        showToast("最多同时选择 4 个参会交易流派");
        return prev;
      }
      return [...prev, agentId];
    });
  };

  const toggleMemberCollapse = (agentId: string) => {
    setCollapsedIds((prev) => ({ ...prev, [agentId]: !prev[agentId] }));
  };

  const applyFinalPayload = (payload: PanelAnalysisResult) => {
    setMembers(Array.isArray(payload.members) ? payload.members : []);
    setVerdict(payload.verdict ?? null);
    setTotalUsage(payload.total_usage ?? null);
    const trace = Array.isArray(payload.snapshot_trace) ? payload.snapshot_trace : [];
    setSnapshotMeta((prev) => ({
      trace,
      latencyMs: Number(payload.snapshot_latency_ms ?? prev?.latencyMs ?? 0),
      degradedCount: trace.filter((t) => Boolean(t.is_degraded)).length,
      chars: prev?.chars ?? 0,
      stockName: payload.stock_name ?? prev?.stockName ?? null,
    }));
    setStage(
      payload.status === "aborted"
        ? "aborted"
        : payload.status === "error"
          ? "error"
          : "done"
    );
  };

  const handleStart = async (e: React.FormEvent) => {
    e.preventDefault();
    if (running) return;
    if (selectedIds.length < 2 || selectedIds.length > 4) {
      showToast("请选择 2 到 4 个交易流派");
      return;
    }
    const trimmedCode = stockCode.trim();
    if (currentTarget === "stock" && !trimmedCode) {
      showToast("请输入目标股票代码（如 300308.SZ）");
      return;
    }

    unsubRef.current?.();
    unsubRef.current = null;

    const runId = `run_panel_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
    activeRunRef.current = runId;
    setRunning(true);
    setStage("prefetching");
    setErrorMsg(null);
    setSnapshotMeta(null);
    setTotalUsage(null);
    setCollapsedIds({});
    setMembers(
      selectedIds.map((aid) => {
        const ag = agents.find((a) => a.agent_id === aid);
        return {
          agent_id: aid,
          agent_name: ag?.name || aid,
          style_tag: ag?.style_tag || "",
          status: "pending",
          output: "",
          usage: { ...EMPTY_USAGE },
          latency_ms: 0,
          error: "",
        };
      })
    );
    setVerdict({
      agent_id: editorAgent?.agent_id || "chief_editor",
      agent_name: editorAgent?.name || "投研决策主编与风控官",
      status: "pending",
      output: "",
      usage: { ...EMPTY_USAGE },
      latency_ms: 0,
      error: "",
    });

    const unsub = wsClient.subscribe("agent.stream", (msg) => {
      if (!mountedRef.current || activeRunRef.current !== runId) return;
      const p = msg.payload ?? {};
      if (p.run_id !== runId) return;

      if (msg.type === "panel_started") {
        setStage("prefetching");
      } else if (msg.type === "panel_snapshot_ready") {
        const trace = Array.isArray(p.snapshot_trace) ? (p.snapshot_trace as ToolTraceItem[]) : [];
        setStage("reasoning");
        setSnapshotMeta({
          trace,
          latencyMs: Number(p.snapshot_latency_ms || 0),
          degradedCount: Number(p.degraded_count ?? trace.filter((t) => Boolean(t.is_degraded)).length),
          chars: Number(p.snapshot_chars || 0),
          stockName: typeof p.stock_name === "string" ? p.stock_name : null,
        });
      } else if (msg.type === "panel_member_started") {
        const aid = String(p.member_agent_id || "");
        if (!aid) return;
        setMembers((prev) => {
          const exists = prev.some((m) => m.agent_id === aid);
          if (exists) {
            return prev.map((m) => (m.agent_id === aid ? { ...m, status: "running" } : m));
          }
          return [
            ...prev,
            {
              agent_id: aid,
              agent_name: String(p.agent_name || aid),
              style_tag: String(p.style_tag || ""),
              status: "running",
              output: "",
              usage: { ...EMPTY_USAGE },
              latency_ms: 0,
              error: "",
            },
          ];
        });
      } else if (msg.type === "panel_member_delta") {
        const aid = String(p.member_agent_id || "");
        if (!aid || p.kind !== "text" || typeof p.chunk !== "string") return;
        const chunk = p.chunk;
        setMembers((prev) => {
          const exists = prev.some((m) => m.agent_id === aid);
          if (!exists) {
            const ag = agents.find((a) => a.agent_id === aid);
            return [
              ...prev,
              {
                agent_id: aid,
                agent_name: ag?.name || aid,
                style_tag: ag?.style_tag || "",
                status: "running",
                output: chunk,
                usage: { ...EMPTY_USAGE },
                latency_ms: 0,
                error: "",
              },
            ];
          }
          return prev.map((m) =>
            m.agent_id === aid ? { ...m, status: "running", output: m.output + chunk } : m
          );
        });
      } else if (msg.type === "panel_member_done") {
        const aid = String(p.member_agent_id || "");
        if (!aid) return;
        setMembers((prev) =>
          prev.map((m) =>
            m.agent_id === aid
              ? {
                  ...m,
                  agent_name: String(p.agent_name || m.agent_name),
                  style_tag: String(p.style_tag ?? m.style_tag),
                  status: String(p.status || "completed"),
                  output: typeof p.output === "string" && p.output ? p.output : m.output,
                  usage: normalizeUsage(p.usage),
                  latency_ms: Number(p.latency_ms || 0),
                  truncated: Boolean(p.truncated),
                  error: String(p.error || ""),
                }
              : m
          )
        );
      } else if (msg.type === "panel_verdict_delta") {
        setStage("verdict");
        if (p.kind !== "text" || typeof p.chunk !== "string") return;
        const chunk = p.chunk;
        setVerdict((prev) => ({
          agent_id: String(p.agent_id || prev?.agent_id || "chief_editor"),
          agent_name: prev?.agent_name || editorAgent?.name || "投研决策主编与风控官",
          status: "running",
          output: (prev?.output || "") + chunk,
          usage: prev?.usage || { ...EMPTY_USAGE },
          latency_ms: prev?.latency_ms || 0,
          error: "",
        }));
      } else if (msg.type === "panel_done" || msg.type === "panel_aborted") {
        applyFinalPayload(p as unknown as PanelAnalysisResult);
      }
    });
    unsubRef.current = unsub;

    try {
      const res = await apiRequest<PanelAnalysisResult>("/api/ai/panel-analysis", {
        method: "POST",
        body: JSON.stringify({
          target_type: currentTarget,
          ts_code: currentTarget === "stock" ? trimmedCode : undefined,
          question: question.trim(),
          style_agent_ids: selectedIds,
          include_verdict: true,
          session_id: sessionId ?? undefined,
          run_id: runId,
        }),
      });
      if (mountedRef.current && activeRunRef.current === runId) {
        applyFinalPayload(res);
        onCompleted?.(res);
      }
    } catch (err) {
      if (mountedRef.current && activeRunRef.current === runId) {
        const msg = err instanceof Error ? err.message : "多风格会诊失败，请检查大模型网关配置";
        setErrorMsg(msg);
        setStage("error");
        setMembers((prev) => {
          const hasAnyOutput = prev.some((m) => Boolean(m.output) || m.status === "completed");
          if (!hasAnyOutput) return [];
          return prev.map((m) =>
            m.status === "pending" || m.status === "running"
              ? { ...m, status: "error", error: m.error || msg }
              : m
          );
        });
        setVerdict((prev) => {
          if (!prev || (!prev.output && prev.status !== "completed")) return null;
          if (prev.status === "pending" || prev.status === "running") {
            return { ...prev, status: "error", error: prev.error || msg };
          }
          return prev;
        });
        showToast(msg);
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

  const handleCancel = () => {
    const runId = activeRunRef.current;
    if (!runId) return;
    wsClient.cancel("panel", { run_id: runId });
    apiRequest(`/api/agents/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" }).catch(
      () => {}
    );
  };

  const stageLabel = useMemo(() => {
    switch (stage) {
      case "prefetching":
        return "阶段 1/3 · 单次确定性快照预取中...";
      case "reasoning":
        return "阶段 2/3 · 多交易流派并行推演中...";
      case "verdict":
        return "阶段 3/3 · 投研主编终审裁决中...";
      case "done":
        return snapshotMeta?.stockName
          ? `会诊完成 · ${snapshotMeta.stockName}`
          : "会诊完成";
      case "aborted":
        return "会诊已中止";
      case "error":
        return "会诊异常";
      default:
        return "";
    }
  }, [stage, snapshotMeta?.stockName]);

  const showVerdictCard =
    verdict !== null &&
    (Boolean(verdict.output) ||
      verdict.status !== "pending" ||
      stage === "verdict" ||
      stage === "done");

  return (
    <div className="space-y-3">
      <form onSubmit={handleStart} className="t-subtle p-3 space-y-2.5">
        <div className="flex flex-wrap items-center gap-2">
          {allowTargetSwitch && (
            <div className="flex items-center gap-1 rounded-lg p-0.5 t-card">
              <button
                type="button"
                disabled={running}
                onClick={() => setCurrentTarget("stock")}
                aria-pressed={currentTarget === "stock"}
                className={`px-2.5 py-1 rounded text-xs transition ${
                  currentTarget === "stock" ? "t-btn-primary" : "t-muted hover:t-strong"
                }`}
              >
                个股会诊
              </button>
              <button
                type="button"
                disabled={running}
                onClick={() => setCurrentTarget("market")}
                aria-pressed={currentTarget === "market"}
                className={`px-2.5 py-1 rounded text-xs transition ${
                  currentTarget === "market" ? "t-btn-primary" : "t-muted hover:t-strong"
                }`}
              >
                大盘会诊
              </button>
            </div>
          )}

          {currentTarget === "stock" && (
            <input
              type="text"
              aria-label="会诊股票代码"
              value={stockCode}
              disabled={running}
              onChange={(e) => setStockCode(e.target.value)}
              placeholder="输入股票代码，如 300308.SZ"
              className="t-card px-2.5 py-1.5 text-xs mono w-44 focus:outline-none"
            />
          )}

          <input
            type="text"
            aria-label="聚焦问题"
            value={question}
            disabled={running}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="可选聚焦问题，如：当前位置能否试仓？止损设在哪里？"
            className="flex-1 min-w-[200px] t-card px-2.5 py-1.5 text-xs focus:outline-none"
          />

          {running ? (
            <button
              type="button"
              onClick={handleCancel}
              className="t-badge-up px-3 py-1.5 rounded-lg text-xs flex items-center gap-1 shrink-0"
            >
              <Square className="w-3 h-3" />
              <span>中止会诊</span>
            </button>
          ) : (
            <button
              type="submit"
              disabled={selectedIds.length < 2 || selectedIds.length > 4}
              className="t-btn-primary px-3.5 py-1.5 text-xs flex items-center gap-1 shrink-0 disabled:opacity-50"
            >
              <Play className="w-3.5 h-3.5" />
              <span>开始多风格会诊</span>
            </button>
          )}
        </div>

        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
            <span className="t-muted">
              参会交易流派（已选 {selectedIds.length}/4，支持 2–4 个）
            </span>
            {selectedIds.length < 2 && (
              <span className="t-up font-medium">请至少选择 2 个流派</span>
            )}
          </div>
          <div className="flex flex-wrap gap-1.5">
            {selectableAgents.map((a) => {
              const selected = selectedIds.includes(a.agent_id);
              const primaryLabel = a.mention_key || a.name;
              const secondaryTag =
                a.style_tag && a.style_tag !== primaryLabel ? a.style_tag : "";
              return (
                <button
                  key={a.agent_id}
                  type="button"
                  disabled={running}
                  aria-pressed={selected}
                  title={a.name}
                  onClick={() => toggleStyle(a.agent_id)}
                  className={`px-2.5 py-1 rounded-md text-[11px] border transition flex items-center gap-1.5 ${
                    selected
                      ? "t-badge-accent font-medium"
                      : "t-card t-muted hover:t-strong"
                  }`}
                >
                  <span>{primaryLabel}</span>
                  {secondaryTag && (
                    <span className="text-[10px] opacity-80">· {secondaryTag}</span>
                  )}
                </button>
              );
            })}
          </div>
        </div>
      </form>

      {errorMsg && (
        <div className="t-badge-up px-3 py-2 rounded-lg text-xs flex items-center gap-1.5">
          <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      {stage !== "idle" && (
        <div className="t-card px-3 py-2 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`px-2 py-0.5 rounded font-medium ${
                  stage === "aborted"
                    ? "t-badge-warn"
                    : stage === "error"
                      ? "t-badge-up"
                      : stage === "done"
                        ? "t-badge-down"
                        : "t-badge-accent"
                }`}
              >
                {stageLabel}
              </span>
              {snapshotMeta && (
                <span className="mono t-muted">
                  快照 {snapshotMeta.latencyMs}ms · {snapshotMeta.trace.length} 项工具
                  {snapshotMeta.degradedCount > 0 && (
                    <span className="t-badge-warn px-1.5 py-0.2 rounded ml-1.5">
                      {snapshotMeta.degradedCount} 降级
                    </span>
                  )}
                </span>
              )}
              {totalUsage && (
                <span className="mono t-muted">
                  总耗时 {totalUsage.total_latency_ms}ms · Prompt {totalUsage.prompt_tokens} · 缓存{" "}
                  {totalUsage.cache_hit_rate}%
                </span>
              )}
            </div>
            {snapshotMeta && snapshotMeta.trace.length > 0 && (
              <button
                type="button"
                onClick={() => setShowSnapshotTrace((v) => !v)}
                className="t-btn-soft px-2 py-0.5 text-[11px] flex items-center gap-1"
              >
                <Wrench className="w-3 h-3" />
                <span>{showSnapshotTrace ? "收起快照轨迹" : "查看快照轨迹"}</span>
              </button>
            )}
          </div>

          {showSnapshotTrace && snapshotMeta && snapshotMeta.trace.length > 0 && (
            <div className="space-y-1 pt-1 t-hl-t">
              {snapshotMeta.trace.map((t, idx) => (
                <div
                  key={`${t.tool_name}-${idx}`}
                  className="t-subtle px-2.5 py-1 text-[11px] flex items-center justify-between gap-2"
                >
                  <span className="t-strong truncate">
                    <span className="mono">{t.tool_name}</span>
                    {t.summary_line ? ` · ${t.summary_line}` : ""}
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

      {showVerdictCard && verdict && (
        <section className="t-accent-box p-3.5 space-y-2" aria-label="投研主编综合裁决">
          <div className="flex flex-wrap items-center justify-between gap-2 t-hl-b pb-2">
            <div className="flex items-center gap-2">
              <Sparkles className="w-4 h-4 shrink-0" style={{ color: "var(--t-accent)" }} />
              <span className="text-xs font-semibold t-strong">
                ★ {verdict.agent_name} · 综合裁决
              </span>
              <span className={`px-1.5 py-0.2 rounded text-[10px] ${statusBadge(verdict.status).className}`}>
                {statusBadge(verdict.status).label}
              </span>
              {verdict.truncated && (
                <span className="t-badge-warn px-1.5 py-0.2 rounded text-[10px]">
                  输出已达长度上限
                </span>
              )}
            </div>
            {verdict.latency_ms > 0 && (
              <span className="mono text-[10px] t-muted">
                {verdict.latency_ms}ms · Prompt {verdict.usage.prompt_tokens} · 缓存{" "}
                {verdict.usage.cache_hit_rate}%
              </span>
            )}
          </div>

          {verdict.output ? (
            <MarkdownRenderer content={verdict.output} />
          ) : verdict.status === "error" ? (
            <div className="text-xs t-up">{verdict.error || "主编裁决阶段异常"}</div>
          ) : running ? (
            <div className="text-xs t-muted animate-pulse">
              正在综合各流派独立研判与排雷一票否决线...
            </div>
          ) : (
            <div className="text-xs t-muted">暂无终审裁决内容</div>
          )}
        </section>
      )}

      {members.length > 0 && (
        <div
          className={
            compact
              ? "grid grid-cols-1 gap-2.5"
              : "grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3"
          }
        >
          {members.map((m) => {
            const collapsed = Boolean(collapsedIds[m.agent_id]);
            const badge = statusBadge(m.status);
            return (
              <article key={m.agent_id} className="t-card p-3 space-y-2 flex flex-col">
                <button
                  type="button"
                  onClick={() => toggleMemberCollapse(m.agent_id)}
                  aria-expanded={!collapsed}
                  className="w-full flex items-center justify-between gap-2 text-left t-hl-b pb-2"
                >
                  <div className="min-w-0 flex flex-wrap items-center gap-1.5">
                    <span className="text-xs font-semibold t-strong truncate">{m.agent_name}</span>
                    {m.style_tag && (
                      <span className="t-badge-accent px-1.5 py-0.2 rounded text-[10px] shrink-0">
                        {m.style_tag}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <span className={`px-1.5 py-0.2 rounded text-[10px] ${badge.className}`}>
                      {badge.label}
                    </span>
                    {m.truncated && (
                      <span className="t-badge-warn px-1.5 py-0.2 rounded text-[10px]">
                        输出已截断
                      </span>
                    )}
                    {m.latency_ms > 0 && (
                      <span className="mono text-[10px] t-muted">{m.latency_ms}ms</span>
                    )}
                    {collapsed ? (
                      <ChevronDown className="w-3.5 h-3.5 t-muted" />
                    ) : (
                      <ChevronUp className="w-3.5 h-3.5 t-muted" />
                    )}
                  </div>
                </button>

                {!collapsed && (
                  <>
                    <div className="flex-1 min-w-0">
                      {m.output ? (
                        <MarkdownRenderer content={m.output} />
                      ) : m.status === "error" ? (
                        <div className="text-xs t-up">{m.error || "该流派推理失败"}</div>
                      ) : m.status === "aborted" ? (
                        <div className="text-xs t-muted">已中止</div>
                      ) : running ? (
                        <div className="text-xs t-muted animate-pulse">
                          正在基于共享事实快照独立推演...
                        </div>
                      ) : (
                        <div className="text-xs t-muted">暂无流派输出</div>
                      )}
                    </div>

                    {m.status === "completed" && m.usage.prompt_tokens > 0 && (
                      <div className="pt-1.5 t-hl-t mono text-[10px] t-muted flex items-center justify-between">
                        <span>Prompt {m.usage.prompt_tokens}</span>
                        <span>缓存 {m.usage.cache_hit_rate}%</span>
                      </div>
                    )}
                  </>
                )}
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
};
