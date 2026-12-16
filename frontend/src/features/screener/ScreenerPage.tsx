import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Code2, Filter, History, LineChart, Loader2, Play, Plus, Save, SlidersHorizontal, Trash2 } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import type {
  ConditionGroup,
  NlTranslateResult,
  ScreenerFieldMeta,
  ScreenerRunResult,
  SortSpec,
  StrategyRecord,
  StrategyType,
  StrategyVersionRecord,
  ValidationReport,
} from "../../shared/types/domain";
import { AiNlScreenerBar } from "./AiNlScreenerBar";
import { ConditionBuilder } from "./ConditionBuilder";
import { DEFAULT_PYTHON_TEMPLATE, PythonStrategyEditor } from "./PythonStrategyEditor";
import { ScreenerResultsTable } from "./ScreenerResultsTable";
import { StrategyVersionDrawer } from "./StrategyVersionDrawer";

const DEFAULT_GROUP: ConditionGroup = {
  logic: "AND",
  rules: [{ field: "is_st", op: "==", value: false }],
  groups: [],
};

export const ScreenerPage: React.FC = () => {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const showToast = useUiStore((s) => s.showToast);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [name, setName] = useState("新策略");
  const [description, setDescription] = useState("");
  const [strategyType, setStrategyType] = useState<StrategyType>("condition");
  const [conditionGroup, setConditionGroup] = useState<ConditionGroup>(DEFAULT_GROUP);
  const [pythonCode, setPythonCode] = useState("");
  const [sortSpec, setSortSpec] = useState<SortSpec>({ field: "change_pct", direction: "desc" });
  const [maxCandidates, setMaxCandidates] = useState(30);
  const [validation, setValidation] = useState<ValidationReport | null>(null);
  const [runResult, setRunResult] = useState<ScreenerRunResult | null>(null);
  const [running, setRunning] = useState(false);
  const [saving, setSaving] = useState(false);
  const [aiDraftPendingReview, setAiDraftPendingReview] = useState(false);
  const [versionDrawerOpen, setVersionDrawerOpen] = useState(false);

  const fieldsQuery = useQuery({
    queryKey: ["screener", "fields"],
    queryFn: () => apiRequest<{ fields: ScreenerFieldMeta[]; coverage: Record<string, unknown> }>("/api/screener/fields"),
  });

  const strategiesQuery = useQuery({
    queryKey: ["screener", "strategies"],
    queryFn: () => apiRequest<{ items: StrategyRecord[] }>("/api/screener/strategies"),
  });

  const fields = fieldsQuery.data?.fields ?? [];
  const strategies = strategiesQuery.data?.items ?? [];

  const loadStrategy = (s: StrategyRecord) => {
    setSelectedId(s.strategy_id);
    setName(s.name);
    setDescription(s.description);
    setStrategyType(s.strategy_type);
    setConditionGroup(s.condition_group);
    setPythonCode(s.python_code);
    setSortSpec(s.sort_spec);
    setMaxCandidates(s.max_candidates);
    setAiDraftPendingReview(false);
    setValidation({
      live_only: s.live_only,
      live_only_reasons: s.live_only_reasons,
      required_tables: ["stocks", "daily_bars"],
      warnings: [],
      errors: [],
    });
    void validateCurrent(s.strategy_type, s.condition_group, s.python_code);
  };

  useEffect(() => {
    if (!selectedId && strategies.length > 0) {
      loadStrategy(strategies[0]);
    }
  }, [selectedId, strategies]);

  const validateCurrent = async (
    nextType: StrategyType = strategyType,
    nextGroup: ConditionGroup = conditionGroup,
    nextCode: string = pythonCode,
  ) => {
    try {
      const rep = await apiRequest<ValidationReport>("/api/screener/validate", {
        method: "POST",
        body: JSON.stringify({
          strategy_type: nextType,
          condition_group: nextGroup,
          python_code: nextCode,
        }),
      });
      setValidation(rep);
      return rep;
    } catch {
      return null;
    }
  };

  const handleGroupChange = (next: ConditionGroup) => {
    setConditionGroup(next);
    void validateCurrent("condition", next, pythonCode);
  };

  const handleNewStrategy = () => {
    setSelectedId(null);
    setName("自定义策略");
    setDescription("");
    setStrategyType("condition");
    setConditionGroup(DEFAULT_GROUP);
    setPythonCode("");
    setSortSpec({ field: "change_pct", direction: "desc" });
    setMaxCandidates(30);
    setRunResult(null);
    setAiDraftPendingReview(false);
    void validateCurrent("condition", DEFAULT_GROUP, "");
  };

  const handleModeSwitch = (nextType: StrategyType) => {
    setStrategyType(nextType);
    if (nextType === "python" && !pythonCode.trim()) {
      setPythonCode(DEFAULT_PYTHON_TEMPLATE);
      void validateCurrent("python", conditionGroup, DEFAULT_PYTHON_TEMPLATE);
    } else {
      void validateCurrent(nextType, conditionGroup, pythonCode);
    }
  };

  const handleRun = async () => {
    if (running) return;
    setAiDraftPendingReview(false);
    setRunning(true);
    try {
      const res = await apiRequest<ScreenerRunResult>("/api/screener/run", {
        method: "POST",
        body: JSON.stringify({
          draft: {
            strategy_id: selectedId,
            name,
            strategy_type: strategyType,
            condition_group: conditionGroup,
            python_code: pythonCode,
            sort_spec: sortSpec,
            max_candidates: maxCandidates,
          },
        }),
      });
      setRunResult(res);
      setValidation(res.validation);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "选股执行失败");
    } finally {
      setRunning(false);
    }
  };

  const handleSave = async () => {
    if (saving || !name.trim()) return;
    setSaving(true);
    try {
      const res = await apiRequest<{ strategy: StrategyRecord; validation: ValidationReport }>(
        "/api/screener/strategies",
        {
          method: "POST",
          body: JSON.stringify({
            strategy_id: selectedId,
            name: name.trim(),
            description,
            strategy_type: strategyType,
            condition_group: conditionGroup,
            python_code: pythonCode,
            sort_spec: sortSpec,
            max_candidates: maxCandidates,
          }),
        },
      );
      setSelectedId(res.strategy.strategy_id);
      setValidation(res.validation);
      queryClient.invalidateQueries({ queryKey: ["screener", "strategies"] });
      showToast(`策略「${res.strategy.name}」已保存（v${res.strategy.version}）`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "保存策略失败");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (sid: string) => {
    try {
      await apiRequest(`/api/screener/strategies/${encodeURIComponent(sid)}`, { method: "DELETE" });
      if (selectedId === sid) {
        setSelectedId(null);
      }
      queryClient.invalidateQueries({ queryKey: ["screener", "strategies"] });
      showToast("已删除自定义策略");
    } catch {
      showToast("预设模板不可删除");
    }
  };

  const handleTranslated = (res: NlTranslateResult) => {
    setName(res.name);
    setDescription(res.explanation);
    setSortSpec(res.sort_spec);
    setValidation(res.validation);
    if (res.target_mode === "condition" && res.condition_group) {
      setStrategyType("condition");
      setConditionGroup(res.condition_group);
      setAiDraftPendingReview(false);
    } else if (res.target_mode === "python" && res.python_code) {
      setStrategyType("python");
      setPythonCode(res.python_code);
      // Human review gate: AI-generated Python scripts NEVER auto-execute
      setAiDraftPendingReview(true);
    }
  };

  const handleRestoreVersion = (v: StrategyVersionRecord) => {
    setStrategyType(v.strategy_type);
    setConditionGroup(v.condition_group);
    setPythonCode(v.python_code);
    setAiDraftPendingReview(false);
    void validateCurrent(v.strategy_type, v.condition_group, v.python_code);
    showToast(`已恢复 v${v.version} 到编辑器，请确认后保存或运行`);
  };

  const isLiveOnly = Boolean(validation?.live_only);
  const canBacktest = Boolean(selectedId) && !isLiveOnly && (validation?.errors?.length ?? 0) === 0;

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
      {/* Left column: strategy library */}
      <aside className="lg:col-span-3 t-card p-3 space-y-2.5 self-start">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-sm font-semibold t-strong">
            <Filter className="w-4 h-4" style={{ color: "var(--t-accent)" }} />
            <span>策略库</span>
          </div>
          <button
            type="button"
            onClick={handleNewStrategy}
            className="t-btn-soft px-2 py-1 text-xs inline-flex items-center gap-1"
          >
            <Plus className="w-3.5 h-3.5" />
            新建
          </button>
        </div>

        <div className="space-y-1.5 max-h-[68vh] overflow-y-auto pr-0.5">
          {strategies.map((s) => {
            const active = s.strategy_id === selectedId;
            return (
              <div
                key={s.strategy_id}
                onClick={() => loadStrategy(s)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => e.key === "Enter" && loadStrategy(s)}
                className="w-full text-left p-2.5 rounded-lg cursor-pointer transition-colors"
                style={{
                  background: active ? "var(--t-accent-soft)" : "var(--t-elevated)",
                  border: active ? "1px solid var(--t-accent-border)" : "1px solid var(--t-border)",
                }}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="text-xs font-medium t-strong truncate">{s.name}</span>
                  {!s.is_preset && (
                    <button
                      type="button"
                      aria-label="删除策略"
                      onClick={(e) => {
                        e.stopPropagation();
                        void handleDelete(s.strategy_id);
                      }}
                      className="p-0.5 t-muted hover:t-up"
                    >
                      <Trash2 className="w-3 h-3" />
                    </button>
                  )}
                </div>
                <div className="mt-1 flex items-center gap-1.5 text-[10px]">
                  <span className={s.live_only ? "t-badge-warn px-1.5 py-0.5 rounded" : "t-badge-down px-1.5 py-0.5 rounded"}>
                    {s.live_only ? "仅实盘" : "可回测"}
                  </span>
                  <span className="t-muted mono">
                    {s.strategy_type === "python" ? "Python" : "条件"} · v{s.version}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </aside>

      {/* Right column: NL bar + condition editor + results */}
      <section className="lg:col-span-9 space-y-3 min-w-0">
        <AiNlScreenerBar targetMode={strategyType} onTranslated={handleTranslated} />

        <div className="t-card p-3.5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 t-hl-b pb-2.5">
            <div className="flex flex-wrap items-center gap-2 flex-1 min-w-[200px]">
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="策略名称"
                className="rounded px-2.5 py-1 text-sm font-semibold t-strong min-w-[180px]"
                style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
              />
              <input
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="策略思路备注（可选）"
                className="flex-1 min-w-[180px] rounded px-2.5 py-1 text-xs t-muted"
                style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
              />
            </div>

            <div className="flex items-center gap-1.5">
              <div className="inline-flex rounded-md overflow-hidden mr-1" style={{ border: "1px solid var(--t-border)" }}>
                <button
                  type="button"
                  onClick={() => handleModeSwitch("condition")}
                  className="px-2 py-1 text-xs inline-flex items-center gap-1"
                  style={{
                    background: strategyType === "condition" ? "var(--t-accent-soft)" : "transparent",
                    color: strategyType === "condition" ? "var(--t-accent)" : "var(--t-muted)",
                  }}
                >
                  <SlidersHorizontal className="w-3 h-3" />
                  条件组合
                </button>
                <button
                  type="button"
                  onClick={() => handleModeSwitch("python")}
                  className="px-2 py-1 text-xs inline-flex items-center gap-1"
                  style={{
                    background: strategyType === "python" ? "var(--t-accent-soft)" : "transparent",
                    color: strategyType === "python" ? "var(--t-accent)" : "var(--t-muted)",
                  }}
                >
                  <Code2 className="w-3 h-3" />
                  Python 脚本
                </button>
              </div>
              {selectedId && (
                <button
                  type="button"
                  onClick={() => setVersionDrawerOpen(true)}
                  className="t-btn-soft px-2 py-1.5 text-xs inline-flex items-center gap-1"
                >
                  <History className="w-3.5 h-3.5" />
                  版本
                </button>
              )}
              <button
                type="button"
                onClick={handleSave}
                disabled={saving}
                className="t-btn-soft px-2.5 py-1.5 text-xs inline-flex items-center gap-1 disabled:opacity-50"
              >
                <Save className="w-3.5 h-3.5" />
                保存策略
              </button>
              <button
                type="button"
                disabled={!canBacktest}
                title={
                  isLiveOnly
                    ? `不可回测：${validation?.live_only_reasons.join("；")}`
                    : !selectedId
                      ? "请先保存策略再发起回测"
                      : "前往回测中心验证历史表现"
                }
                onClick={() => selectedId && navigate(`/backtest?strategy_id=${encodeURIComponent(selectedId)}`)}
                className="t-btn-soft px-2.5 py-1.5 text-xs inline-flex items-center gap-1 disabled:opacity-40 disabled:cursor-not-allowed"
              >
                <LineChart className="w-3.5 h-3.5" />
                去回测
              </button>
              <button
                type="button"
                onClick={handleRun}
                disabled={running || (strategyType === "python" && aiDraftPendingReview)}
                title={strategyType === "python" && aiDraftPendingReview ? "请先审阅 AI 脚本草稿并点击确认运行" : undefined}
                className="t-btn-primary px-3 py-1.5 text-xs inline-flex items-center gap-1 disabled:opacity-50"
              >
                {running ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
                立即选股
              </button>
            </div>
          </div>

          {strategyType === "condition" ? (
            <ConditionBuilder
              fields={fields}
              group={conditionGroup}
              sortSpec={sortSpec}
              maxCandidates={maxCandidates}
              validation={validation}
              onChangeGroup={handleGroupChange}
              onChangeSort={setSortSpec}
              onChangeMaxCandidates={setMaxCandidates}
            />
          ) : (
            <PythonStrategyEditor
              code={pythonCode}
              aiDraftPendingReview={aiDraftPendingReview}
              validation={validation}
              running={running}
              onChange={(nextCode) => setPythonCode(nextCode)}
              onValidate={() => void validateCurrent("python", conditionGroup, pythonCode)}
              onConfirmAndRun={() => void handleRun()}
            />
          )}
        </div>

        <ScreenerResultsTable result={runResult} fields={fields} />
      </section>

      <StrategyVersionDrawer
        open={versionDrawerOpen}
        strategyId={selectedId}
        strategyName={name}
        onClose={() => setVersionDrawerOpen(false)}
        onRestore={handleRestoreVersion}
      />
    </div>
  );
};
