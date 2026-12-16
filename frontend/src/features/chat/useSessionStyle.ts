import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "../../shared/api/client";
import type { AgentProfile, ChatSession } from "../../shared/types/domain";

export const CANONICAL_TRADING_STYLE_ORDER: Record<string, number> = {
  livermore_trend: 0,
  vcp_momentum: 1,
  emotion_relay: 2,
};

export function sortTradingStyleAgents(list: AgentProfile[]): AgentProfile[] {
  return [...list].sort((a, b) => {
    const oa = CANONICAL_TRADING_STYLE_ORDER[a.agent_id] ?? 99;
    const ob = CANONICAL_TRADING_STYLE_ORDER[b.agent_id] ?? 99;
    if (oa !== ob) return oa - ob;
    return a.agent_id.localeCompare(b.agent_id);
  });
}

export function styleAgentDisplayLabel(agent: AgentProfile): string {
  if (agent.agent_id === "master" || agent.category === "master") return "主总管";
  return agent.mention_key || agent.name;
}

export function useSessionStyle({
  activeSessionId,
  currentSession,
  showToast,
}: {
  activeSessionId: string | null;
  currentSession: ChatSession | null | undefined;
  showToast: (msg: string) => void;
}) {
  const queryClient = useQueryClient();
  const [selectedAgentId, setSelectedAgentId] = useState("master");

  const activeSessionIdRef = useRef<string | null>(activeSessionId);
  activeSessionIdRef.current = activeSessionId;

  const selectedAgentIdRef = useRef(selectedAgentId);
  selectedAgentIdRef.current = selectedAgentId;

  const committedAgentIdRef = useRef("master");
  const switchSeqRef = useRef(0);

  // Invalidate any in-flight PATCH callbacks whenever the active session changes
  useEffect(() => {
    switchSeqRef.current += 1;
  }, [activeSessionId]);

  useEffect(() => {
    if (currentSession?.agent_id && currentSession.session_id === activeSessionId) {
      committedAgentIdRef.current = currentSession.agent_id;
      selectedAgentIdRef.current = currentSession.agent_id;
      setSelectedAgentId(currentSession.agent_id);
    }
  }, [activeSessionId, currentSession?.session_id, currentSession?.agent_id]);

  const handleSwitchAgent = async (nextAgentId: string) => {
    if (!nextAgentId || nextAgentId === selectedAgentIdRef.current) return;

    const targetSessionId = activeSessionIdRef.current;
    const seq = ++switchSeqRef.current;

    selectedAgentIdRef.current = nextAgentId;
    setSelectedAgentId(nextAgentId);

    if (!targetSessionId) {
      committedAgentIdRef.current = nextAgentId;
      return;
    }

    try {
      await queryClient.cancelQueries({ queryKey: ["chat", "session", targetSessionId] });
      if (switchSeqRef.current !== seq || activeSessionIdRef.current !== targetSessionId) {
        return;
      }

      const updated = await apiRequest<ChatSession>(
        `/api/chat/sessions/${encodeURIComponent(targetSessionId)}`,
        {
          method: "PATCH",
          body: JSON.stringify({ agent_id: nextAgentId }),
        }
      );

      if (switchSeqRef.current !== seq || activeSessionIdRef.current !== targetSessionId) {
        return;
      }

      committedAgentIdRef.current = updated?.agent_id || nextAgentId;
      queryClient.setQueryData(
        ["chat", "session", targetSessionId],
        (old: { session: ChatSession } | undefined) =>
          old
            ? {
                ...old,
                session: {
                  ...old.session,
                  ...(updated && updated.session_id ? updated : {}),
                  agent_id: updated?.agent_id || nextAgentId,
                },
              }
            : old
      );
      queryClient.invalidateQueries({ queryKey: ["chat", "session", targetSessionId] });
      queryClient.invalidateQueries({ queryKey: ["chat", "sessions"] });
    } catch {
      if (switchSeqRef.current !== seq || activeSessionIdRef.current !== targetSessionId) {
        return;
      }
      const rollbackId = committedAgentIdRef.current;
      selectedAgentIdRef.current = rollbackId;
      setSelectedAgentId(rollbackId);
      showToast("切换对话风格失败");
    }
  };

  return {
    selectedAgentId,
    selectedAgentIdRef,
    handleSwitchAgent,
  };
}
