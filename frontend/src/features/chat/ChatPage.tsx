import React, { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  Edit2,
  MessageSquarePlus,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Send,
  SlidersHorizontal,
  Square,
  Trash2,
  Users,
  X,
} from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { wsClient } from "../../shared/api/wsClient";
import { useUiStore } from "../../shared/store/useUiStore";
import type {
  AgentProfile,
  ChatDiagnostics,
  ChatMessage,
  ChatSession,
  ToolTraceItem,
} from "../../shared/types/domain";
import { ChatMessageStream } from "./ChatMessageStream";
import { ChatDebugDrawer } from "./ChatDebugDrawer";
import { MultiStylePanelModal } from "../agents/MultiStylePanelModal";
import {
  sortTradingStyleAgents,
  styleAgentDisplayLabel,
  useSessionStyle,
} from "./useSessionStyle";

const FALLBACK_QUICK_MENTIONS = ["@大盘情绪 ", "@板块轮动 ", "@龙虎榜游资 ", "@个股技术 ", "@基本面策略 "];

function formatRelTime(iso: string): string {
  if (!iso) return "";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso.slice(5, 16);
  const diffMin = Math.floor((Date.now() - dt.getTime()) / 60000);
  if (diffMin < 1) return "刚刚";
  if (diffMin < 60) return `${diffMin}分钟前`;
  if (diffMin < 1440) return `${Math.floor(diffMin / 60)}小时前`;
  return iso.slice(5, 10);
}

export const ChatPage: React.FC = () => {
  const queryClient = useQueryClient();
  const activeSessionId = useUiStore((s) => s.activeChatSessionId);
  const setActiveSessionId = useUiStore((s) => s.setActiveChatSessionId);
  const activeStockCode = useUiStore((s) => s.activeStockCode);
  const activeStockName = useUiStore((s) => s.activeStockName);
  const showToast = useUiStore((s) => s.showToast);

  const [historyOpen, setHistoryOpen] = useState(true);
  const [search, setSearch] = useState("");
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [pendingUserMsg, setPendingUserMsg] = useState<string | null>(null);
  const [streamingText, setStreamingText] = useState("");
  const [streamingTools, setStreamingTools] = useState<ToolTraceItem[]>([]);
  const [debugOpen, setDebugOpen] = useState(false);
  const [compacting, setCompacting] = useState(false);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameText, setRenameText] = useState("");
  const [panelOpen, setPanelOpen] = useState(false);
  const activeRunRef = useRef<string | null>(null);

  const agentsQuery = useQuery({
    queryKey: ["agents"],
    queryFn: () => apiRequest<{ items: AgentProfile[] }>("/api/agents"),
  });
  const agents = agentsQuery.data?.items ?? [];

  const sessionsQuery = useQuery({
    queryKey: ["chat", "sessions", search],
    queryFn: () =>
      apiRequest<{ items: ChatSession[] }>(
        `/api/chat/sessions?search=${encodeURIComponent(search.trim())}`
      ),
  });

  const sessions = sessionsQuery.data?.items ?? [];

  useEffect(() => {
    if (!activeSessionId && sessions.length > 0) {
      setActiveSessionId(sessions[0].session_id);
    }
  }, [activeSessionId, sessions, setActiveSessionId]);

  const detailQuery = useQuery({
    queryKey: ["chat", "session", activeSessionId],
    queryFn: () =>
      apiRequest<{ session: ChatSession; messages: ChatMessage[]; diagnostics: ChatDiagnostics }>(
        `/api/chat/sessions/${encodeURIComponent(activeSessionId!)}`
      ),
    enabled: Boolean(activeSessionId),
  });

  const currentSession = detailQuery.data?.session ?? sessions.find((s) => s.session_id === activeSessionId) ?? null;

  const { selectedAgentId, selectedAgentIdRef, handleSwitchAgent } = useSessionStyle({
    activeSessionId,
    currentSession,
    showToast,
  });

  const { primaryStyleAgents, secondaryStyleAgents, quickMentions } = useMemo(() => {
    if (agents.length === 0) {
      return {
        primaryStyleAgents: [] as AgentProfile[],
        secondaryStyleAgents: [] as AgentProfile[],
        quickMentions: FALLBACK_QUICK_MENTIONS,
      };
    }
    const masterList = agents.filter((a) => a.category === "master" || a.agent_id === "master");
    const tradingStyles = sortTradingStyleAgents(
      agents.filter((a) => a.category === "trading_style" && a.agent_id !== "master")
    );
    const primary = [...masterList, ...tradingStyles];
    const primaryIds = new Set(primary.map((a) => a.agent_id));
    const secondary = agents.filter((a) => !primaryIds.has(a.agent_id));

    const orderedForMentions = [
      ...tradingStyles,
      ...agents.filter((a) => a.category === "specialist"),
      ...agents.filter(
        (a) => a.category !== "master" && a.category !== "trading_style" && a.category !== "specialist" && a.agent_id !== "master"
      ),
    ];
    const mentionList: string[] = [];
    const seen = new Set<string>();
    for (const a of orderedForMentions) {
      const key = (a.mention_key || "").trim();
      if (!key) continue;
      const tag = `@${key} `;
      if (!seen.has(tag)) {
        seen.add(tag);
        mentionList.push(tag);
      }
      if (mentionList.length >= 12) break;
    }

    return {
      primaryStyleAgents: primary,
      secondaryStyleAgents: secondary,
      quickMentions: mentionList.length > 0 ? mentionList : FALLBACK_QUICK_MENTIONS,
    };
  }, [agents]);

  const invalidateSessions = () => {
    queryClient.invalidateQueries({ queryKey: ["chat", "sessions"] });
  };

  const handleNewSession = async (anchor = "", title = "新投研会话") => {
    try {
      const created = await apiRequest<ChatSession>("/api/chat/sessions", {
        method: "POST",
        body: JSON.stringify({
          title,
          agent_id: selectedAgentIdRef.current,
          compaction_anchor: anchor,
        }),
      });
      setActiveSessionId(created.session_id);
      invalidateSessions();
    } catch {
      showToast("新建会话失败");
    }
  };

  const handleRenameSubmit = async (sid: string) => {
    if (!renameText.trim()) {
      setRenamingId(null);
      return;
    }
    try {
      await apiRequest(`/api/chat/sessions/${encodeURIComponent(sid)}`, {
        method: "PATCH",
        body: JSON.stringify({ title: renameText.trim() }),
      });
      setRenamingId(null);
      invalidateSessions();
      queryClient.invalidateQueries({ queryKey: ["chat", "session", sid] });
    } catch {
      showToast("重命名失败");
    }
  };

  const handleDeleteSession = async (e: React.MouseEvent, sid: string) => {
    e.stopPropagation();
    try {
      await apiRequest(`/api/chat/sessions/${encodeURIComponent(sid)}`, { method: "DELETE" });
      if (activeSessionId === sid) setActiveSessionId(null);
      invalidateSessions();
    } catch {
      showToast("删除会话失败");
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
        showToast("自动创建会话失败，请稍后重试");
        return;
      }
    }

    const runId = `run_chat_${Date.now().toString(36)}`;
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
          page_title: "AI 对话工作区",
          active_stock_code: activeStockCode,
          active_stock_name: activeStockName,
          agent_id: agentIdToUse,
          run_id: runId,
        }),
      });
      await detailQuery.refetch();
      invalidateSessions();
    } catch (err) {
      showToast(err instanceof Error ? err.message : "发送失败，请检查大模型配置");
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

  const handleManualCompact = async () => {
    if (!activeSessionId) return;
    setCompacting(true);
    try {
      const res = await apiRequest<{ compacted: boolean; tokens_before?: number; tokens_after?: number }>(
        `/api/chat/sessions/${encodeURIComponent(activeSessionId)}/compact`,
        { method: "POST" }
      );
      showToast(
        res.compacted
          ? `已压缩上下文（${res.tokens_before} → ${res.tokens_after} tokens）`
          : "当前轮次较少，无需压缩"
      );
      detailQuery.refetch();
    } catch {
      showToast("压缩失败");
    } finally {
      setCompacting(false);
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
    <div className="h-[calc(100vh-5.2rem)] flex gap-3 min-h-[520px]">
      {/* Left Clean Session History Column */}
      {historyOpen && (
        <aside className="w-[216px] shrink-0 t-card flex flex-col overflow-hidden">
          <div className="p-2.5 t-hl-b flex items-center justify-between gap-2">
            <span className="text-xs font-semibold t-strong">对话历史</span>
            <button
              onClick={() => handleNewSession()}
              className="t-btn-primary px-2 py-1 text-[11px] flex items-center gap-1"
            >
              <MessageSquarePlus className="w-3.5 h-3.5" />
              <span>新会话</span>
            </button>
          </div>

          <div className="p-2 t-hl-b">
            <div className="relative">
              <Search className="w-3.5 h-3.5 t-muted absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="检索历史对话..."
                className="w-full t-subtle pl-7 pr-2 py-1 text-xs focus:outline-none"
              />
            </div>
          </div>

          <div className="flex-1 overflow-y-auto p-1.5 space-y-1">
            {sessions.length === 0 ? (
              <div className="p-4 text-center text-[11px] t-muted">暂无历史会话</div>
            ) : (
              sessions.map((s) => {
                const active = s.session_id === activeSessionId;
                const isRenaming = renamingId === s.session_id;
                return (
                  <div
                    key={s.session_id}
                    onClick={() => setActiveSessionId(s.session_id)}
                    className="group rounded-lg px-2.5 py-2 cursor-pointer flex items-center justify-between gap-1.5 transition border"
                    style={{
                      background: active ? "var(--t-accent-soft)" : "transparent",
                      borderColor: active ? "var(--t-accent-border)" : "transparent",
                    }}
                  >
                    {isRenaming ? (
                      <div className="flex items-center gap-1 flex-1 min-w-0" onClick={(e) => e.stopPropagation()}>
                        <input
                          value={renameText}
                          onChange={(e) => setRenameText(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") handleRenameSubmit(s.session_id);
                            if (e.key === "Escape") setRenamingId(null);
                          }}
                          autoFocus
                          className="flex-1 min-w-0 t-card px-1.5 py-0.5 text-xs focus:outline-none"
                        />
                        <button onClick={() => handleRenameSubmit(s.session_id)} className="p-0.5 t-down">
                          <Check className="w-3.5 h-3.5" />
                        </button>
                        <button onClick={() => setRenamingId(null)} className="p-0.5 t-muted">
                          <X className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    ) : (
                      <>
                        <div className="min-w-0">
                          <div className="text-xs font-medium t-strong truncate">{s.title}</div>
                          <div className="text-[10px] t-muted mt-0.5">{formatRelTime(s.updated_at)}</div>
                        </div>
                        <div className="opacity-0 group-hover:opacity-100 flex items-center gap-0.5 shrink-0">
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              setRenamingId(s.session_id);
                              setRenameText(s.title);
                            }}
                            className="p-1 rounded hover:bg-white/10 t-muted hover:t-strong"
                            title="重命名会话"
                          >
                            <Edit2 className="w-3 h-3" />
                          </button>
                          <button
                            onClick={(e) => handleDeleteSession(e, s.session_id)}
                            className="p-1 rounded hover:bg-white/10 t-muted hover:t-up"
                            title="删除会话"
                          >
                            <Trash2 className="w-3 h-3" />
                          </button>
                        </div>
                      </>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </aside>
      )}

      {/* Right Immersive Chat Stream Column */}
      <section className="flex-1 min-w-0 t-card flex flex-col overflow-hidden">
        <header className="px-3.5 py-2.5 t-hl-b space-y-2 shrink-0">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0">
              <button
                onClick={() => setHistoryOpen((v) => !v)}
                className="t-btn-soft p-1.5"
                title={historyOpen ? "收起历史列表" : "展开历史列表"}
              >
                {historyOpen ? <PanelLeftClose className="w-3.5 h-3.5" /> : <PanelLeftOpen className="w-3.5 h-3.5" />}
              </button>
              <div className="min-w-0">
                <h1 className="text-xs font-semibold t-strong truncate">
                  {currentSession?.title || "投研对话"}
                </h1>
                {activeStockCode && (
                  <div className="text-[10px] t-muted">
                    已关联当前关注标的：{activeStockName || ""} {activeStockCode}
                  </div>
                )}
              </div>
            </div>

            <div className="flex items-center gap-1.5 shrink-0">
              <button
                type="button"
                onClick={() => setPanelOpen(true)}
                title="多风格并行会诊"
                className="t-badge-accent px-2.5 py-1 rounded text-[11px] font-medium flex items-center gap-1 hover:opacity-90"
              >
                <Users className="w-3.5 h-3.5" />
                <span>多风格会诊</span>
              </button>
              <button
                onClick={() => setDebugOpen(true)}
                aria-label="调试详情"
                title="展开上下文水位与缓存调试详情"
                className="t-btn-soft px-2 py-1 text-[11px] flex items-center gap-1 t-muted hover:t-strong"
              >
                <SlidersHorizontal className="w-3.5 h-3.5" />
                <span className="hidden sm:inline">调试详情</span>
              </button>
            </div>
          </div>

          {primaryStyleAgents.length > 0 && (
            <div
              role="group"
              aria-label="对话风格切换"
              className="flex flex-wrap items-center gap-1.5"
            >
              <span className="text-[10px] t-muted mr-0.5">主控风格：</span>
              {primaryStyleAgents.map((a) => {
                const active = selectedAgentId === a.agent_id;
                return (
                  <button
                    key={a.agent_id}
                    type="button"
                    aria-pressed={active}
                    title={a.description || a.name}
                    onClick={() => handleSwitchAgent(a.agent_id)}
                    className={`px-2 py-0.5 rounded text-[11px] transition ${
                      active ? "t-btn-primary font-medium" : "t-btn-soft t-muted hover:t-strong"
                    }`}
                  >
                    {styleAgentDisplayLabel(a)}
                  </button>
                );
              })}
              {secondaryStyleAgents.length > 0 && (
                <select
                  aria-label="更多风格"
                  value={
                    secondaryStyleAgents.some((a) => a.agent_id === selectedAgentId)
                      ? selectedAgentId
                      : ""
                  }
                  onChange={(e) => {
                    if (e.target.value) handleSwitchAgent(e.target.value);
                  }}
                  className="t-card px-2 py-0.5 text-[11px] focus:outline-none"
                >
                  <option value="">更多专职/自定义...</option>
                  {secondaryStyleAgents.map((a) => (
                    <option key={a.agent_id} value={a.agent_id}>
                      {a.mention_key ? `${a.mention_key} · ${a.name}` : a.name}
                    </option>
                  ))}
                </select>
              )}
            </div>
          )}
        </header>

        <ChatMessageStream
          messages={displayedMessages}
          streamingText={streamingText}
          streamingTools={streamingTools}
          isSending={sending}
          emptyTitle={(() => {
            const activeAgent = agents.find((a) => a.agent_id === selectedAgentId);
            return activeAgent && activeAgent.agent_id !== "master"
              ? `${activeAgent.name} 就绪`
              : "Alpha·A 投研总管就绪";
          })()}
          emptyHint={(() => {
            const activeAgent = agents.find((a) => a.agent_id === selectedAgentId);
            if (activeAgent && activeAgent.agent_id !== "master" && activeAgent.description) {
              return `${activeAgent.description}（可直接在顶部切换流派，或使用 @ 召唤其他专职研究员）`;
            }
            return undefined;
          })()}
          onSelectPrompt={(prompt) => setInput(prompt)}
        />

        {/* Composer */}
        <form onSubmit={handleSend} className="p-3 t-hl-t space-y-2 shrink-0">
          <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5">
            {quickMentions.map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setInput((prev) => `${m}${prev}`)}
                className="t-btn-soft px-2 py-0.5 text-[11px] t-muted hover:t-strong whitespace-nowrap shrink-0"
              >
                {m.trim()}
              </button>
            ))}
          </div>
          <div className="flex items-end gap-2">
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
              placeholder="输入投研问题，Enter 发送 / Shift+Enter 换行..."
              className="flex-1 t-subtle px-3 py-2 text-xs resize-none focus:outline-none focus:border-white/25"
            />
            {sending ? (
              <button
                type="button"
                onClick={handleStop}
                className="t-badge-up h-9 px-3 rounded-lg text-xs flex items-center gap-1 shrink-0"
              >
                <Square className="w-3.5 h-3.5" />
                <span>停止</span>
              </button>
            ) : (
              <button
                type="submit"
                disabled={!input.trim()}
                className="t-btn-primary h-9 px-3.5 text-xs flex items-center gap-1 shrink-0 disabled:opacity-50"
              >
                <Send className="w-3.5 h-3.5" />
                <span>发送</span>
              </button>
            )}
          </div>
        </form>
      </section>

      <ChatDebugDrawer
        open={debugOpen}
        diagnostics={detailQuery.data?.diagnostics ?? null}
        compacting={compacting}
        onClose={() => setDebugOpen(false)}
        onManualCompact={handleManualCompact}
        onBranchWithSummary={() => {
          const anchor = detailQuery.data?.diagnostics?.compaction_anchor ?? "";
          handleNewSession(anchor, `${currentSession?.title || "投研"} (续)`);
          setDebugOpen(false);
        }}
      />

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
  );
};
