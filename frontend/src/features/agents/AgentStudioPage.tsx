import React, { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Bot, Plus, RefreshCw, Users } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import type { AgentProfile, LlmProvider, ToolCatalogItem } from "../../shared/types/domain";
import { AgentEditorForm } from "./AgentEditorForm";
import { AgentRunDrawer } from "./AgentRunDrawer";
import { MultiStylePanelModal } from "./MultiStylePanelModal";

const BLANK_AGENT: AgentProfile = {
  agent_id: "",
  name: "自定义专职研究员",
  mention_key: "自定义",
  description: "面向特定行业或交易模式的自定义 A 股投研 Agent",
  is_preset: false,
  category: "custom",
  style_tag: "",
  scene: "master_chat",
  provider_id: null,
  model: null,
  role_prompt: "你是专注中国 A 股的自定义投研分析师。",
  rubric_prompt: "结合基本面、资金面与技术位置综合判断。",
  tool_protocol_prompt: "先查数再结论，严禁编造数据。",
  falsification_prompt: "每次分析必须附带反面风险与证伪条件。",
  output_contract_prompt: "用清晰精炼的中文 Markdown 输出。",
  tools: ["get_market_overview", "get_stock_profile", "get_stock_technical_summary"],
  max_steps: 5,
  timeout_seconds: 120,
  temperature: 0.2,
};

const ROSTER_GROUPS = [
  { key: "master", label: "投研总管" },
  { key: "trading_style", label: "经典交易流派" },
  { key: "specialist", label: "专职研究员" },
  { key: "custom", label: "自定义" },
] as const;

interface SyncPresetsResponse {
  inserted?: number;
  updated?: number;
  skipped_customized?: number;
  unchanged?: number;
}

export const AgentStudioPage: React.FC = () => {
  const showToast = useUiStore((s) => s.showToast);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [isNew, setIsNew] = useState(false);
  const [draft, setDraft] = useState<AgentProfile | null>(null);
  const [saving, setSaving] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [runTarget, setRunTarget] = useState<AgentProfile | null>(null);
  const [panelOpen, setPanelOpen] = useState(false);

  const agentsQuery = useQuery({
    queryKey: ["agents"],
    queryFn: () => apiRequest<{ items: AgentProfile[] }>("/api/agents"),
  });

  const toolsQuery = useQuery({
    queryKey: ["agents", "tools"],
    queryFn: () => apiRequest<{ items: ToolCatalogItem[] }>("/api/agents/tools"),
  });

  const llmQuery = useQuery({
    queryKey: ["llm", "providers"],
    queryFn: () => apiRequest<{ providers: LlmProvider[] }>("/api/llm/providers"),
  });

  const agents = agentsQuery.data?.items ?? [];
  const toolsCatalog = toolsQuery.data?.items ?? [];

  const groupedAgents = useMemo(() => {
    const buckets: Record<string, AgentProfile[]> = {
      master: [],
      trading_style: [],
      specialist: [],
      custom: [],
    };
    for (const a of agents) {
      const cat = a.category && a.category in buckets ? a.category : "custom";
      buckets[cat].push(a);
    }
    return ROSTER_GROUPS.map((g) => ({ ...g, items: buckets[g.key] })).filter(
      (g) => g.items.length > 0
    );
  }, [agents]);

  useEffect(() => {
    if (!isNew && agents.length > 0 && (!selectedId || !agents.some((a) => a.agent_id === selectedId))) {
      setSelectedId(agents[0].agent_id);
      setDraft(agents[0]);
    }
  }, [agents, selectedId, isNew]);

  const handleSelect = (a: AgentProfile) => {
    setIsNew(false);
    setSelectedId(a.agent_id);
    setDraft({ ...a });
  };

  const handleStartNew = () => {
    setIsNew(true);
    setSelectedId(null);
    setDraft({ ...BLANK_AGENT });
  };

  const handleSave = async () => {
    if (!draft || !draft.name.trim()) {
      showToast("请填写 Agent 名称");
      return;
    }
    setSaving(true);
    try {
      if (isNew) {
        const created = await apiRequest<AgentProfile>("/api/agents", {
          method: "POST",
          body: JSON.stringify(draft),
        });
        setIsNew(false);
        setSelectedId(created.agent_id);
        setDraft(created);
        showToast(`已创建 Agent：${created.name}`);
      } else {
        const updated = await apiRequest<AgentProfile>(`/api/agents/${encodeURIComponent(draft.agent_id)}`, {
          method: "PUT",
          body: JSON.stringify(draft),
        });
        setDraft(updated);
        showToast(`已保存 Agent：${updated.name}`);
      }
      agentsQuery.refetch();
    } catch (err) {
      showToast(`保存失败：${err instanceof Error ? err.message : "未知错误"}`);
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!draft || draft.is_preset) return;
    try {
      await apiRequest(`/api/agents/${encodeURIComponent(draft.agent_id)}`, { method: "DELETE" });
      showToast(`已删除：${draft.name}`);
      setSelectedId(null);
      setDraft(null);
      agentsQuery.refetch();
    } catch {
      showToast("删除失败");
    }
  };

  const handleResetPreset = async () => {
    if (!draft || !draft.is_preset || isNew || resetting) return;
    setResetting(true);
    try {
      const updated = await apiRequest<AgentProfile>(
        `/api/agents/${encodeURIComponent(draft.agent_id)}/reset-preset`,
        { method: "POST" }
      );
      setDraft((prev) =>
        prev && prev.agent_id === draft.agent_id ? { ...prev, ...updated } : updated
      );
      showToast(`已恢复官方模板（保留模型绑定）：${updated.name || draft.name}`);
      await agentsQuery.refetch();
    } catch (err) {
      showToast(`恢复失败：${err instanceof Error ? err.message : "未知错误"}`);
    } finally {
      setResetting(false);
    }
  };

  const handleSyncPresets = async () => {
    if (syncing) return;
    setSyncing(true);
    try {
      const res = await apiRequest<SyncPresetsResponse>("/api/agents/sync-presets", {
        method: "POST",
        body: JSON.stringify({ overwrite_customized: false }),
      });
      const refreshed = await agentsQuery.refetch();
      if (!isNew && selectedId) {
        const nextItem = refreshed.data?.items.find((a) => a.agent_id === selectedId);
        if (nextItem) setDraft({ ...nextItem });
      }
      showToast(
        `官方模板同步完成：新增 ${res.inserted ?? 0}，更新 ${res.updated ?? 0}，保留自定义 ${res.skipped_customized ?? 0}`
      );
    } catch (err) {
      showToast(`同步失败：${err instanceof Error ? err.message : "未知错误"}`);
    } finally {
      setSyncing(false);
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-[15px] font-semibold t-strong">Agent 工作室</h1>
          <p className="text-[11px] t-muted">
            管理预置投研总管、经典交易流派与专职研究员，自由编排提示词与 {toolsCatalog.length || 25} 个只读工具
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => setPanelOpen(true)}
            className="t-btn-soft px-3 py-1.5 text-xs flex items-center gap-1"
          >
            <Users className="w-3.5 h-3.5" />
            <span>多风格会诊</span>
          </button>
          <button
            type="button"
            onClick={handleSyncPresets}
            disabled={syncing}
            className="t-btn-soft px-3 py-1.5 text-xs flex items-center gap-1 disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${syncing ? "animate-spin" : ""}`} />
            <span>{syncing ? "同步中..." : "同步官方模板"}</span>
          </button>
          <button
            type="button"
            onClick={handleStartNew}
            className="t-btn-primary px-3 py-1.5 text-xs flex items-center gap-1"
          >
            <Plus className="w-3.5 h-3.5" />
            <span>新建 Agent</span>
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-12 gap-3 items-start">
        {/* Left grouped agent roster */}
        <div className="md:col-span-4 t-card p-2.5 space-y-3 max-h-[78vh] overflow-y-auto">
          {groupedAgents.map((group) => (
            <div key={group.key} className="space-y-1.5">
              <div className="px-1 flex items-center justify-between text-[11px] font-semibold t-muted">
                <span>{group.label}</span>
                <span className="mono text-[10px]">{group.items.length}</span>
              </div>
              {group.items.map((a) => {
                const active = !isNew && selectedId === a.agent_id;
                const toolCount = Array.isArray(a.tools) ? a.tools.length : 0;
                return (
                  <button
                    key={a.agent_id}
                    type="button"
                    onClick={() => handleSelect(a)}
                    className="w-full text-left rounded-lg p-2.5 transition border"
                    style={{
                      background: active ? "var(--t-accent-soft)" : "var(--t-elevated)",
                      borderColor: active ? "var(--t-accent-border)" : "var(--t-border)",
                    }}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold t-strong flex items-center gap-1.5 min-w-0">
                        <Bot className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--t-accent)" }} />
                        <span className="truncate">{a.name}</span>
                        {a.has_preset_update && (
                          <span
                            aria-label="有模板更新"
                            title="官方模板有新版本，可点击「同步官方模板」或「恢复官方模板」升级"
                            className="w-2 h-2 rounded-full shrink-0"
                            style={{ background: "var(--t-warn)" }}
                          />
                        )}
                      </span>
                      <div className="flex items-center gap-1.5 shrink-0">
                        {a.style_tag && (
                          <span className="t-badge-accent px-1.5 py-0.2 rounded text-[10px]">
                            {a.style_tag}
                          </span>
                        )}
                        <span className="mono text-[10px] t-muted">{toolCount} 工具</span>
                      </div>
                    </div>
                    <p className="text-[11px] t-muted mt-1 line-clamp-2 leading-relaxed">{a.description}</p>
                  </button>
                );
              })}
            </div>
          ))}
        </div>

        {/* Right editor */}
        <div className="md:col-span-8 min-w-0">
          {draft ? (
            <AgentEditorForm
              draft={draft}
              isNew={isNew}
              toolsCatalog={toolsCatalog}
              llmProviders={llmQuery.data?.providers ?? []}
              saving={saving}
              resetting={resetting}
              onChange={setDraft}
              onSave={handleSave}
              onDelete={handleDelete}
              onResetPreset={handleResetPreset}
              onTestRun={() => setRunTarget(draft)}
            />
          ) : (
            <div className="t-card p-8 text-center text-xs t-muted">请选择左侧 Agent 或新建自定义 Agent</div>
          )}
        </div>
      </div>

      <AgentRunDrawer agent={runTarget} onClose={() => setRunTarget(null)} />
      <MultiStylePanelModal
        open={panelOpen}
        onClose={() => setPanelOpen(false)}
        agents={agents}
        defaultTargetType="stock"
      />
    </div>
  );
};
