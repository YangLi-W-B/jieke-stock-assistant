import React from "react";
import { AlertTriangle, CheckCircle2, Plus, Trash2 } from "lucide-react";
import type {
  ConditionGroup,
  ConditionOp,
  ConditionRule,
  ScreenerFieldMeta,
  SortSpec,
  ValidationReport,
} from "../../shared/types/domain";

interface Props {
  fields: ScreenerFieldMeta[];
  group: ConditionGroup;
  sortSpec: SortSpec;
  maxCandidates: number;
  validation?: ValidationReport | null;
  onChangeGroup: (next: ConditionGroup) => void;
  onChangeSort: (next: SortSpec) => void;
  onChangeMaxCandidates: (n: number) => void;
}

const CATEGORY_LABELS: Record<ScreenerFieldMeta["category"], string> = {
  momentum: "动量与涨跌",
  volume: "量能与换手",
  technical: "技术形态",
  valuation: "历史估值",
  lhb: "龙虎榜与资金",
  snapshot: "实时静态快照（仅实盘）",
};

const NUM_OPS: Array<{ value: ConditionOp; label: string }> = [
  { value: ">=", label: ">=" },
  { value: ">", label: ">" },
  { value: "<=", label: "<=" },
  { value: "<", label: "<" },
  { value: "==", label: "=" },
  { value: "!=", label: "!=" },
];

const STR_OPS: Array<{ value: ConditionOp; label: string }> = [
  { value: "contains", label: "包含" },
  { value: "==", label: "等于" },
  { value: "!=", label: "不等于" },
];

export const ConditionBuilder: React.FC<Props> = ({
  fields,
  group,
  sortSpec,
  maxCandidates,
  validation,
  onChangeGroup,
  onChangeSort,
  onChangeMaxCandidates,
}) => {
  const fieldMap = React.useMemo(() => new Map(fields.map((f) => [f.name, f])), [fields]);

  const groupedFields = React.useMemo(() => {
    const out: Record<string, ScreenerFieldMeta[]> = {};
    for (const f of fields) {
      (out[f.category] ||= []).push(f);
    }
    return out;
  }, [fields]);

  const handleAddRule = () => {
    const def = fields[0];
    if (!def) return;
    const nextRule: ConditionRule = {
      field: def.name,
      op: def.default_op,
      value: def.default_value,
    };
    onChangeGroup({ ...group, rules: [...group.rules, nextRule] });
  };

  const handleUpdateRule = (idx: number, patch: Partial<ConditionRule>) => {
    const next = group.rules.map((r, i) => (i === idx ? { ...r, ...patch } : r));
    onChangeGroup({ ...group, rules: next });
  };

  const handleFieldSwitch = (idx: number, nextField: string) => {
    const meta = fieldMap.get(nextField);
    if (!meta) return;
    handleUpdateRule(idx, {
      field: meta.name,
      op: meta.default_op,
      value: meta.default_value,
    });
  };

  const handleRemoveRule = (idx: number) => {
    onChangeGroup({ ...group, rules: group.rules.filter((_, i) => i !== idx) });
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs">
          <span className="t-muted">条件组合逻辑</span>
          <div className="inline-flex rounded-md overflow-hidden" style={{ border: "1px solid var(--t-border)" }}>
            {(["AND", "OR"] as const).map((op) => (
              <button
                key={op}
                type="button"
                onClick={() => onChangeGroup({ ...group, logic: op })}
                className="px-2.5 py-1 text-xs font-medium transition-colors"
                style={{
                  background: group.logic === op ? "var(--t-accent-soft)" : "transparent",
                  color: group.logic === op ? "var(--t-accent)" : "var(--t-muted)",
                }}
              >
                {op === "AND" ? "全部满足 (且)" : "任一满足 (或)"}
              </button>
            ))}
          </div>
        </div>

        <button
          type="button"
          onClick={handleAddRule}
          className="t-btn-soft px-2.5 py-1 text-xs inline-flex items-center gap-1"
        >
          <Plus className="w-3.5 h-3.5" />
          添加条件
        </button>
      </div>

      <div className="space-y-2">
        {group.rules.length === 0 && (
          <div className="t-subtle px-3 py-4 text-xs t-muted text-center">
            暂无筛选条件，点击右上角「添加条件」或使用上方 AI 自然语言生成条件。
          </div>
        )}
        {group.rules.map((rule, idx) => {
          const meta = fieldMap.get(rule.field);
          const vtype = meta?.value_type ?? "number";
          const ops = vtype === "bool" ? [{ value: "==" as ConditionOp, label: "为" }] : vtype === "string" ? STR_OPS : NUM_OPS;

          return (
            <div key={idx} className="t-subtle px-2.5 py-2 flex flex-wrap items-center gap-2 text-xs">
              <select
                value={rule.field}
                onChange={(e) => handleFieldSwitch(idx, e.target.value)}
                className="bg-transparent rounded px-2 py-1 text-xs t-strong"
                style={{ border: "1px solid var(--t-border)", background: "var(--t-surface)" }}
              >
                {Object.entries(groupedFields).map(([cat, list]) => (
                  <optgroup key={cat} label={CATEGORY_LABELS[cat as ScreenerFieldMeta["category"]] ?? cat}>
                    {list.map((f) => (
                      <option key={f.name} value={f.name}>
                        {f.label} {f.backtest_supported ? "[可回测]" : "[仅实盘]"}
                      </option>
                    ))}
                  </optgroup>
                ))}
              </select>

              <select
                value={rule.op}
                onChange={(e) => handleUpdateRule(idx, { op: e.target.value as ConditionOp })}
                className="rounded px-2 py-1 text-xs mono"
                style={{ border: "1px solid var(--t-border)", background: "var(--t-surface)" }}
              >
                {ops.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>

              {vtype === "bool" ? (
                <select
                  value={String(Boolean(rule.value))}
                  onChange={(e) => handleUpdateRule(idx, { value: e.target.value === "true" })}
                  className="rounded px-2 py-1 text-xs"
                  style={{ border: "1px solid var(--t-border)", background: "var(--t-surface)" }}
                >
                  <option value="true">是</option>
                  <option value="false">否</option>
                </select>
              ) : meta?.choices && meta.choices.length > 0 ? (
                <select
                  value={String(rule.value)}
                  onChange={(e) => handleUpdateRule(idx, { value: e.target.value })}
                  className="rounded px-2 py-1 text-xs"
                  style={{ border: "1px solid var(--t-border)", background: "var(--t-surface)" }}
                >
                  {meta.choices.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  type={vtype === "number" ? "number" : "text"}
                  step={vtype === "number" ? "any" : undefined}
                  value={String(rule.value ?? "")}
                  onChange={(e) =>
                    handleUpdateRule(idx, {
                      value: vtype === "number" ? Number(e.target.value) : e.target.value,
                    })
                  }
                  className="w-28 rounded px-2 py-1 text-xs mono"
                  style={{ border: "1px solid var(--t-border)", background: "var(--t-surface)" }}
                />
              )}

              {meta?.unit && <span className="t-muted">{meta.unit}</span>}

              <span
                className={`px-1.5 py-0.5 rounded text-[11px] ${
                  meta?.backtest_supported === false ? "t-badge-warn" : "t-badge-accent"
                }`}
              >
                {meta?.backtest_supported === false ? "仅实盘快照" : "支持历史回测"}
              </span>

              <button
                type="button"
                aria-label="删除条件"
                onClick={() => handleRemoveRule(idx)}
                className="ml-auto p-1 rounded hover:opacity-80 t-muted"
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </div>
          );
        })}
      </div>

      {/* Sort & limit controls */}
      <div className="flex flex-wrap items-center gap-3 pt-1 text-xs">
        <label className="inline-flex items-center gap-1.5 t-muted">
          排序指标
          <select
            value={sortSpec.field}
            onChange={(e) => onChangeSort({ ...sortSpec, field: e.target.value })}
            className="rounded px-2 py-1 text-xs t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-surface)" }}
          >
            {fields
              .filter((f) => f.value_type === "number")
              .map((f) => (
                <option key={f.name} value={f.name}>
                  {f.label}
                </option>
              ))}
          </select>
        </label>

        <label className="inline-flex items-center gap-1.5 t-muted">
          方向
          <select
            value={sortSpec.direction}
            onChange={(e) => onChangeSort({ ...sortSpec, direction: e.target.value as "asc" | "desc" })}
            className="rounded px-2 py-1 text-xs t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-surface)" }}
          >
            <option value="desc">从高到低</option>
            <option value="asc">从低到高</option>
          </select>
        </label>

        <label className="inline-flex items-center gap-1.5 t-muted">
          候选上限
          <input
            type="number"
            min={5}
            max={200}
            value={maxCandidates}
            onChange={(e) => onChangeMaxCandidates(Math.max(5, Math.min(200, Number(e.target.value) || 30)))}
            className="w-16 rounded px-2 py-1 text-xs mono t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-surface)" }}
          />
        </label>
      </div>

      {/* Anti-lookahead validation feedback */}
      {validation && (
        <div
          className={`rounded-lg px-3 py-2 text-xs flex items-start gap-2 ${
            validation.errors.length > 0
              ? "t-badge-up"
              : validation.live_only
                ? "t-badge-warn"
                : "t-badge-down"
          }`}
        >
          {validation.live_only || validation.errors.length > 0 ? (
            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          ) : (
            <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
          )}
          <div className="space-y-0.5">
            {validation.errors.length > 0 ? (
              <div>校验未通过：{validation.errors.join("；")}</div>
            ) : validation.live_only ? (
              <>
                <div className="font-medium">当前策略标记为「仅实盘快照（live_only）」，禁止历史穿越回测</div>
                <div>{validation.live_only_reasons.join("；")}</div>
              </>
            ) : (
              <div>
                防前视校验通过 · 支持历史仿真回测
                {validation.available_start_date && validation.available_end_date
                  ? `（有效历史窗口：${validation.available_start_date} ~ ${validation.available_end_date}）`
                  : ""}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
