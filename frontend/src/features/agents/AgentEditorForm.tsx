import React, { useMemo } from "react";
import { Play, RotateCcw, Save, Trash2 } from "lucide-react";
import type { AgentProfile, LlmProvider, ToolCatalogItem } from "../../shared/types/domain";

interface Props {
  draft: AgentProfile;
  isNew: boolean;
  toolsCatalog: ToolCatalogItem[];
  llmProviders: LlmProvider[];
  saving: boolean;
  resetting?: boolean;
  onChange: (next: AgentProfile) => void;
  onSave: () => void;
  onDelete?: () => void;
  onResetPreset?: () => void;
  onTestRun?: () => void;
}

export const AgentEditorForm: React.FC<Props> = ({
  draft,
  isNew,
  toolsCatalog,
  llmProviders,
  saving,
  resetting = false,
  onChange,
  onSave,
  onDelete,
  onResetPreset,
  onTestRun,
}) => {
  const groupedTools = useMemo(() => {
    const map = new Map<string, ToolCatalogItem[]>();
    for (const t of toolsCatalog) {
      if (!map.has(t.domain)) map.set(t.domain, []);
      map.get(t.domain)!.push(t);
    }
    return Array.from(map.entries());
  }, [toolsCatalog]);

  const toggleTool = (toolName: string) => {
    const exists = draft.tools.includes(toolName);
    const nextTools = exists
      ? draft.tools.filter((n) => n !== toolName)
      : [...draft.tools, toolName].sort();
    onChange({ ...draft, tools: nextTools });
  };

  return (
    <div className="t-card p-4 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 t-hl-b pb-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-semibold t-strong">
              {isNew ? "新建自定义投研 Agent" : draft.name}
            </h2>
            {draft.is_preset && (
              <span className="t-badge-accent px-1.5 py-0.2 rounded text-[10px]">预置专家</span>
            )}
            {draft.style_tag && (
              <span className="t-badge-accent px-1.5 py-0.2 rounded text-[10px]">{draft.style_tag}</span>
            )}
            {draft.is_preset && draft.is_customized && (
              <span className="t-badge-warn px-1.5 py-0.2 rounded text-[10px]">已自定义</span>
            )}
          </div>
          <p className="text-[11px] t-muted mt-0.5">
            配置提示词规范、授权只读投研工具与执行护栏（支持在 AI 对话中通过 @{draft.mention_key || draft.name} 直接召唤）
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {!isNew && draft.is_preset && onResetPreset && (
            <button
              type="button"
              onClick={onResetPreset}
              disabled={resetting || saving}
              title="恢复官方模板提示词与工具配置（保留已绑定大模型）"
              className="t-btn-soft px-3 py-1.5 text-xs flex items-center gap-1 disabled:opacity-50"
            >
              <RotateCcw className={`w-3.5 h-3.5 ${resetting ? "animate-spin" : ""}`} />
              <span>{resetting ? "恢复中..." : "恢复官方模板"}</span>
            </button>
          )}
          {!isNew && onTestRun && (
            <button
              type="button"
              onClick={onTestRun}
              className="t-btn-soft px-3 py-1.5 text-xs flex items-center gap-1"
            >
              <Play className="w-3.5 h-3.5" />
              <span>试运行测试</span>
            </button>
          )}
          {!isNew && !draft.is_preset && onDelete && (
            <button
              type="button"
              onClick={onDelete}
              className="t-btn-soft p-1.5 hover:t-up"
              title="删除自定义 Agent"
            >
              <Trash2 className="w-3.5 h-3.5" />
            </button>
          )}
          <button
            type="button"
            onClick={onSave}
            disabled={saving || resetting}
            className="t-btn-primary px-3.5 py-1.5 text-xs flex items-center gap-1 disabled:opacity-50"
          >
            <Save className="w-3.5 h-3.5" />
            <span>{saving ? "保存中..." : "保存配置"}</span>
          </button>
        </div>
      </div>

      {/* Basic identity & execution guardrails */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5 text-xs">
        <label className="space-y-1">
          <span className="text-[11px] t-muted">Agent 名称</span>
          <input
            value={draft.name}
            onChange={(e) => onChange({ ...draft, name: e.target.value })}
            className="w-full t-subtle px-2.5 py-1.5 focus:outline-none"
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] t-muted">@ 召唤简称</span>
          <input
            value={draft.mention_key}
            onChange={(e) => onChange({ ...draft, mention_key: e.target.value })}
            placeholder="例如：大盘情绪"
            className="w-full t-subtle px-2.5 py-1.5 focus:outline-none"
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] t-muted">绑定大模型源（可选）</span>
          <select
            value={draft.provider_id || ""}
            onChange={(e) => onChange({ ...draft, provider_id: e.target.value || null })}
            className="w-full t-subtle px-2 py-1.5"
          >
            <option value="">跟随系统场景默认路由</option>
            {llmProviders.map((p) => (
              <option key={p.provider_id} value={p.provider_id}>
                {p.name} ({p.default_model})
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-4 gap-2.5 text-xs">
        <label className="md:col-span-2 space-y-1">
          <span className="text-[11px] t-muted">职责简介</span>
          <input
            value={draft.description}
            onChange={(e) => onChange({ ...draft, description: e.target.value })}
            className="w-full t-subtle px-2.5 py-1.5 focus:outline-none"
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] t-muted">最大工具步数 (1–12)</span>
          <input
            type="number"
            min={1}
            max={12}
            value={draft.max_steps}
            onChange={(e) => onChange({ ...draft, max_steps: Number(e.target.value) || 6 })}
            className="w-full t-subtle px-2.5 py-1.5 mono"
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] t-muted">单次超时 (秒)</span>
          <input
            type="number"
            min={15}
            max={300}
            value={draft.timeout_seconds}
            onChange={(e) => onChange({ ...draft, timeout_seconds: Number(e.target.value) || 120 })}
            className="w-full t-subtle px-2.5 py-1.5 mono"
          />
        </label>
      </div>

      {/* Structured 5-part Prompt Editor */}
      <div className="space-y-2.5 text-xs">
        <div className="text-xs font-semibold t-strong">结构化投研提示词</div>
        {(
          [
            ["role_prompt", "① 角色边界", 4],
            ["rubric_prompt", "② A 股领域分析标尺", 5],
            ["tool_protocol_prompt", "③ 工具调用纪律", 4],
            ["falsification_prompt", "④ 证据溯源与风控证伪铁律", 4],
            ["output_contract_prompt", "⑤ 输出结构契约", 5],
          ] as const
        ).map(([field, label, rows]) => (
          <label key={field} className="block space-y-1">
            <span className="text-[11px] t-muted">{label}</span>
            <textarea
              rows={rows}
              value={draft[field]}
              onChange={(e) => onChange({ ...draft, [field]: e.target.value })}
              className="w-full t-subtle px-2.5 py-1.5 text-xs leading-relaxed focus:outline-none"
            />
          </label>
        ))}
      </div>

      {/* Categorized 18-tool selector */}
      <div className="space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-semibold t-strong">
            授权只读投研工具（已选 {draft.tools.length} / {toolsCatalog.length}）
          </span>
          <button
            type="button"
            onClick={() =>
              onChange({
                ...draft,
                tools:
                  draft.tools.length === toolsCatalog.length
                    ? []
                    : toolsCatalog.map((t) => t.name).sort(),
              })
            }
            className="text-[11px] underline t-muted hover:t-strong"
          >
            {draft.tools.length === toolsCatalog.length ? "清空工具" : "全选"}
          </button>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
          {groupedTools.map(([domain, list]) => (
            <div key={domain} className="t-subtle p-2.5 space-y-1.5">
              <div className="text-[11px] font-semibold t-strong">{domain}</div>
              <div className="space-y-1">
                {list.map((tool) => {
                  const checked = draft.tools.includes(tool.name);
                  return (
                    <label
                      key={tool.name}
                      className="flex items-start gap-2 text-xs cursor-pointer hover:bg-white/[0.03] p-1 rounded"
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleTool(tool.name)}
                        className="mt-0.5"
                      />
                      <span className="min-w-0">
                        <span className="font-medium t-strong">{tool.display_name}</span>
                        <span className="block text-[10px] t-muted leading-snug">{tool.description}</span>
                      </span>
                    </label>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
