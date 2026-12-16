import React, { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, Maximize2, MessageSquarePlus, Send, Sparkles, Square, Users, X } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { wsClient } from "../../shared/api/wsClient";
import { useUiStore } from "../../shared/store/useUiStore";
import type { AgentProfile, ChatMessage, ChatSession, ToolTraceItem } from "../../shared/types/domain";
import { ChatMessageStream } from "./ChatMessageStream";
import { MultiStylePanelModal } from "../agents/MultiStylePanelModal";
import { styleAgentDisplayLabel, useSessionStyle } from "./useSessionStyle";

export const FloatingCopilot: React.FC = () => {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const open = useUiStore((s) => s.copilotOpen);
  const setOpen = useUiStore((s) => s.setCopilotOpen);
  const copilotSeedPrompt = useUiStore((s) => s.copilotSeedPrompt);
  const clearCopilotSeedPrompt = useUiStore((s) => s.clearCopilotSeedPrompt);
  const activeSessionId = useUiStore((s) => s.activeChatSessionId);
  const setActiveSessionId = useUiStore((s) => s.setActiveChatSessionId);
  const activeStockCode = useUiStore((s) => s.activeStockCode);
  const activeStockName = useUiStore((s) => s.activeStockName);
  const pageTitle = useUiStore((s) => s.pageTitle);
  const showToast = useUiStore((s) => s.showToast);

  const [historyDropdown, setHistoryDropdown] = useState(false);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [pendingUserMsg, setPendingUserMsg] = useState<string | null>(null);
  const [streamingText, setStreamingText] = useState("");
  const [streamingTools, setStreamingTools] = useState<ToolTraceItem[]>([]);
  const [panelOpen, setPanelOpen] = useState(false);
  const activeRunRef = useRef<string | null>(null);

  const agentsQuery = useQuery({
    queryKey: ["agents"],
    queryFn: () => apiRequest<{ items: AgentProfile[] }>("/api/agents"),
    enabled: open,
  });
  const agents = agentsQuery.data?.items ?? [];

  const sessionsQuery = useQuery({
    queryKey: ["chat", "sessions", "copilot"],
    queryFn: () => apiRequest<{ items: ChatSession[] }>("/api/chat/sessions?limit=20"),
    enabled: open,
  });

  const sessions = sessionsQuery.data?.items ?? [];

  useEffect(() => {
    if (open && !activeSessionId && sessions.length > 0) {
      setActiveSessionId(sessions[0].session_id);
    }
  }, [open, activeSessionId, sessions, setActiveSessionId]);

  const detailQuery = useQuery({
    queryKey: ["chat", "session", activeSessionId],
    queryFn: () =>
      apiRequest<{ session: ChatSession; messages: ChatMessage[] }>(
        `/api/chat/sessions/${encodeURIComponent(activeSessionId!)}`
      ),
    enabled: Boolean(open && activeSessionId),
  });

  const currentSession = detailQuery.data?.session ?? sessions.find((s) => s.session_id === activeSessionId);

  const { selectedAgentId, selectedAgentIdRef, handleSwitchAgent } = useSessionStyle({
    activeSessionId,
    currentSession,
    showToast,
  });

  useEffect(() => {
    if (!open) setPanelOpen(false);
  }, [open]);

  useEffect(() => {
    if (open && copilotSeedPrompt) {
      setInput(copilotSeedPrompt);
      clearCopilotSeedPrompt();
    }
  }, [open, copilotSeedPrompt, clearCopilotSeedPrompt]);

  if (!open) return null;

  const invalidateSessions = () => {
    queryClient.invalidateQueries({ queryKey: ["chat", "sessions"] });
  };

  const handleNewSession = async () => {
    try {
      const created = await apiRequest<ChatSession>("/api/chat/sessions", {
        method: "POST",
        body: JSON.stringify({ title: "新投研会话", agent_id: selectedAgentIdRef.current }),
      });
      setActiveSessionId(created.session_id);
      setHistoryDropdown(false);
      invalidateSessions();
    } catch {
      showToast("创建会话失败");
    }
  };

  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault();
    const text = input.trim();
    if (!text || sending) return;

    const agentIdToUse = selectedAgentIdRef.current;
    let sid = activeSessionId;
    if (!sid) {
      try {
        const created = await apiRequest<ChatSession>("/api/chat/sessions", {
          method: "POST",
          body: JSON.stringify({ title: text.slice(0, 24), agent_id: agentIdToUse }),
        });
        sid = created.session_id;
        setActiveSessionId(sid);
        invalidateSessions();
      } catch {
        showToast("创建会话失败，请稍后重试");
        return;
      }
    }

    const runId = `run_cop_${Date.now().toString(36)}`;
    activeRunRef.current = runId;
    setInput("");
    setPendingUserMsg(text);
    setSending(true);
    setStreamingText("");
    setStreamingTools([]);

    const unsub = wsClient.subscribe("agent.stream", (msg) => {
      const p = msg.payload;
      if (p.run_id !== runId) return;
      if (msg.type === "delta" && p.kind === "text" && typeof p.chunk === "string") {
        setStreamingText((prev) => prev + p.chunk);
      } else if (msg.type === "tool_end") {
        setStreamingTools((prev) => [
          ...prev,
          {
            tool_name: String(p.tool_name || ""),
            latency_ms: Number(p.latency_ms || 0),
            summary_line: String(p.summary_line || ""),
          },
        ]);
      }
    });

    try {
      await apiRequest(`/api/chat/sessions/${encodeURIComponent(sid)}/messages`, {
        method: "POST",
        body: JSON.stringify({
          content: text,
          page_title: pageTitle,
          active_stock_code: activeStockCode,
          active_stock_name: activeStockName,
          agent_id: agentIdToUse,
          run_id: runId,
        }),
      });
      await detailQuery.refetch();
      invalidateSessions();
    } catch (err) {
      showToast(err instanceof Error ? err.message : "发送失败，请先配置大模型");
      setInput(text);
    } finally {
      unsub();
      activeRunRef.current = null;
      setPendingUserMsg(null);
      setSending(false);
      setStreamingText("");
      setStreamingTools([]);
    }
  };

  const handleStop = () => {
    const runId = activeRunRef.current;
    wsClient.cancel("chat", { run_id: runId ?? undefined, session_id: activeSessionId ?? undefined });
    if (activeSessionId) {
      apiRequest(`/api/chat/sessions/${encodeURIComponent(activeSessionId)}/cancel`, { method: "POST" }).catch(() => {});
    }
  };

  const displayedMessages: ChatMessage[] = pendingUserMsg
    ? [
        ...(detailQuery.data?.messages ?? []),
        {
          id: -1,
          session_id: activeSessionId || "pending",
          role: "user",
          content: pendingUserMsg,
          tool_trace: [],
          is_compacted: false,
          created_at: new Date().toISOString(),
        },
      ]
    : detailQuery.data?.messages ?? [];

  return (
    <>
      <aside
        aria-label="悬浮主 Agent 对话窗"
        className="fixed right-3 top-14 bottom-3 z-[60] w-[calc(100vw-1.5rem)] max-w-[430px] t-card flex flex-col overflow-hidden"
        style={{ boxShadow: "0 12px 36px rgba(0,0,0,0.42)" }}
      >
        {/* Header with Session History dropdown */}
        <div
          className="px-3 py-2.5 t-hl-b flex items-center justify-between gap-2 relative"
          style={{ background: "var(--t-surface)" }}
        >
          <div className="min-w-0 flex items-center gap-1.5">
            <Sparkles className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--t-accent)" }} />
            <button
              onClick={() => setHistoryDropdown((v) => !v)}
              className="text-xs font-semibold t-strong flex items-center gap-1 truncate max-w-[140px] hover:opacity-85"
            >
              <span className="truncate">{currentSession?.title || "主 Agent 对话"}</span>
              <ChevronDown className="w-3.5 h-3.5 t-muted shrink-0" />
            </button>
          </div>

          <div className="flex items-center gap-1 shrink-0">
            {agents.length > 0 && (
              <select
                aria-label="切换对话风格"
                value={selectedAgentId}
                onChange={(e) => handleSwitchAgent(e.target.value)}
                className="t-card px-1.5 py-1 text-[11px] max-w-[96px] focus:outline-none"
              >
                {agents.map((a) => (
                  <option key={a.agent_id} value={a.agent_id}>
                    {styleAgentDisplayLabel(a)}
                  </option>
                ))}
              </select>
            )}
            <button
              type="button"
              onClick={() => setPanelOpen(true)}
              className="t-badge-accent px-1.5 py-1 rounded text-[11px] flex items-center gap-0.5 hover:opacity-90"
              title="多风格并行会诊"
            >
              <Users className="w-3 h-3" />
              <span>会诊</span>
            </button>
            <button onClick={handleNewSession} className="t-btn-soft p-1" title="新建会话">
              <MessageSquarePlus className="w-3.5 h-3.5" />
            </button>
            <button
              onClick={() => {
                setOpen(false);
                navigate("/chat");
              }}
              className="t-btn-soft p-1"
              title="展开至完整 AI 对话页"
            >
              <Maximize2 className="w-3.5 h-3.5" />
            </button>
            <button onClick={() => setOpen(false)} className="t-btn-soft p-1" aria-label="收起对话窗">
              <X className="w-3.5 h-3.5" />
            </button>
          </div>

        {historyDropdown && (
          <div className="absolute left-2 right-2 top-full mt-1 z-50 t-card p-1.5 max-h-60 overflow-y-auto space-y-0.5">
            {sessions.length === 0 ? (
              <div className="p-2 text-[11px] t-muted text-center">暂无历史会话</div>
            ) : (
              sessions.map((s) => (
                <button
                  key={s.session_id}
                  onClick={() => {
                    setActiveSessionId(s.session_id);
                    setHistoryDropdown(false);
                  }}
                  className="w-full text-left px-2.5 py-1.5 rounded-md text-xs truncate hover:bg-white/[0.05] t-strong"
                >
                  {s.title}
                </button>
              ))
            )}
          </div>
        )}
      </div>

      {/* Automatic Page-Aware Context Pill */}
      <div className="px-3 py-1.5 t-hl-b flex items-center justify-between text-[11px]" style={{ background: "var(--t-elevated)" }}>
        <span className="t-muted truncate">
          {activeStockCode
            ? `当前聚焦：${activeStockName ? `${activeStockName} ` : ""}${activeStockCode}`
            : `当前页面：${pageTitle}`}
        </span>
        <span className="text-[10px] t-muted shrink-0">上下文自动感知</span>
      </div>

      <ChatMessageStream
        messages={displayedMessages}
        streamingText={streamingText}
        streamingTools={streamingTools}
        isSending={sending}
        emptyHint="无需重复报股票代码，直接就当前看到的盘面或标的追问即可。"
      />

      <form onSubmit={handleSend} className="p-2.5 t-hl-t flex items-end gap-1.5">
        <textarea
          rows={2}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              handleSend(e);
            }
          }}
          placeholder="追问当前标的或 @大盘情绪..."
          className="flex-1 t-subtle px-2.5 py-1.5 text-xs resize-none focus:outline-none"
        />
        {sending ? (
          <button
            type="button"
            onClick={handleStop}
            className="t-badge-up h-8 px-2.5 rounded-lg text-xs flex items-center gap-1"
          >
            <Square className="w-3 h-3" />
          </button>
        ) : (
          <button
            type="submit"
            disabled={!input.trim()}
            className="t-btn-primary h-8 px-3 text-xs flex items-center gap-1 disabled:opacity-50"
          >
            <Send className="w-3.5 h-3.5" />
          </button>
        )}
      </form>
    </aside>
    <div className="relative z-[70]">
      <MultiStylePanelModal
        open={panelOpen}
        onClose={() => setPanelOpen(false)}
        agents={agents}
        defaultTargetType={activeStockCode ? "stock" : "market"}
        defaultTsCode={activeStockCode ?? ""}
        sessionId={activeSessionId}
        onCompleted={() => {
          if (activeSessionId) {
            queryClient.invalidateQueries({ queryKey: ["chat", "session", activeSessionId] });
          }
          invalidateSessions();
        }}
      />
    </div>
  </>
  );
};
