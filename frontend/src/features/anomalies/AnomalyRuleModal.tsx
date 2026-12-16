import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plus, Trash2, X } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import type { AnomalyRule } from "../../shared/types/domain";

interface Props {
  open: boolean;
  onClose: () => void;
}

const RULE_TYPE_LABELS: Record<AnomalyRule["rule_type"], string> = {
  price_above: "价格突破 ≥",
  price_below: "价格跌破 ≤",
  change_pct_above: "涨幅超过 ≥ (%)",
  change_pct_below: "跌幅超过 ≤ (%)",
  volume_ratio_above: "量比放大 ≥",
};

export const AnomalyRuleModal: React.FC<Props> = ({ open, onClose }) => {
  const showToast = useUiStore((s) => s.showToast);
  const [name, setName] = useState("");
  const [tsCode, setTsCode] = useState("");
  const [ruleType, setRuleType] = useState<AnomalyRule["rule_type"]>("price_above");
  const [threshold, setThreshold] = useState("");
  const [severity, setSeverity] = useState<AnomalyRule["severity"]>("HIGH");
  const [submitting, setSubmitting] = useState(false);

  const rulesQuery = useQuery({
    queryKey: ["anomalies", "rules"],
    queryFn: () => apiRequest<{ items: AnomalyRule[] }>("/api/anomalies/rules"),
    enabled: open,
  });

  if (!open) return null;

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    const num = Number(threshold);
    if (!name.trim() || !threshold.trim() || Number.isNaN(num)) {
      showToast("请填写规则名称与有效数值阈值");
      return;
    }
    setSubmitting(true);
    try {
      await apiRequest("/api/anomalies/rules", {
        method: "POST",
        body: JSON.stringify({
          name: name.trim(),
          ts_code: tsCode.trim() || null,
          rule_type: ruleType,
          threshold: num,
          severity,
          enabled: true,
        }),
      });
      setName("");
      setTsCode("");
      setThreshold("");
      showToast("自定义异动规则已添加");
      rulesQuery.refetch();
    } catch (err) {
      showToast(`添加失败：${err instanceof Error ? err.message : "请检查股票代码"}`);
    } finally {
      setSubmitting(false);
    }
  };

  const handleToggle = async (rule: AnomalyRule) => {
    try {
      await apiRequest(`/api/anomalies/rules/${rule.rule_id}`, {
        method: "PUT",
        body: JSON.stringify({ enabled: !rule.enabled }),
      });
      rulesQuery.refetch();
    } catch {
      showToast("更新规则状态失败");
    }
  };

  const handleDelete = async (ruleId: string) => {
    try {
      await apiRequest(`/api/anomalies/rules/${ruleId}`, { method: "DELETE" });
      rulesQuery.refetch();
    } catch {
      showToast("删除规则失败");
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ background: "rgba(0,0,0,0.55)" }}
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="t-card w-full max-w-xl p-4 space-y-4 max-h-[85vh] overflow-y-auto"
      >
        <div className="flex items-center justify-between">
          <div>
            <h3 className="text-sm font-semibold t-strong">自定义盘中异动规则</h3>
            <p className="text-[11px] t-muted mt-0.5">
              内置规则（5分钟急拉/急跌、封板/炸板、量比异动）已自动开启，可在此补充个股目标价或阈值提醒
            </p>
          </div>
          <button onClick={onClose} className="t-btn-soft p-1" aria-label="关闭规则弹窗">
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleCreate} className="t-subtle p-3 space-y-2.5">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="规则名称，如：中际突破170"
              className="t-card px-2.5 py-1.5 text-xs focus:outline-none"
            />
            <input
              value={tsCode}
              onChange={(e) => setTsCode(e.target.value)}
              placeholder="股票代码（留空监控全部关注股）"
              className="t-card px-2.5 py-1.5 text-xs mono focus:outline-none"
            />
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
            <select
              value={ruleType}
              onChange={(e) => setRuleType(e.target.value as AnomalyRule["rule_type"])}
              className="t-card px-2 py-1.5 text-xs"
            >
              {(Object.entries(RULE_TYPE_LABELS) as Array<[AnomalyRule["rule_type"], string]>).map(([k, lbl]) => (
                <option key={k} value={k}>
                  {lbl}
                </option>
              ))}
            </select>
            <input
              type="number"
              step="any"
              value={threshold}
              onChange={(e) => setThreshold(e.target.value)}
              placeholder="触发阈值"
              className="t-card px-2.5 py-1.5 text-xs mono focus:outline-none"
            />
            <select
              value={severity}
              onChange={(e) => setSeverity(e.target.value as AnomalyRule["severity"])}
              className="t-card px-2 py-1.5 text-xs"
            >
              <option value="HIGH">高优先级 (HIGH)</option>
              <option value="WARN">中优先级 (WARN)</option>
              <option value="INFO">提示 (INFO)</option>
            </select>
          </div>
          <div className="flex justify-end">
            <button
              type="submit"
              disabled={submitting}
              className="t-btn-primary px-3 py-1.5 text-xs flex items-center gap-1 disabled:opacity-50"
            >
              <Plus className="w-3.5 h-3.5" />
              <span>新增规则</span>
            </button>
          </div>
        </form>

        <div className="space-y-1.5">
          {(rulesQuery.data?.items ?? []).length === 0 ? (
            <div className="text-center text-xs t-muted py-4">暂无自定义规则</div>
          ) : (
            (rulesQuery.data?.items ?? []).map((rule) => (
              <div
                key={rule.rule_id}
                className="t-subtle px-3 py-2 flex items-center justify-between gap-2 text-xs"
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <span className="font-medium t-strong">{rule.name}</span>
                    <span className="mono text-[10px] t-muted">{rule.ts_code || "全部监控池"}</span>
                    <span className="t-badge-accent px-1.5 py-0.2 rounded text-[10px]">
                      {RULE_TYPE_LABELS[rule.rule_type]} {rule.threshold}
                    </span>
                  </div>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    onClick={() => handleToggle(rule)}
                    className={`px-2 py-0.5 rounded text-[11px] ${
                      rule.enabled ? "t-btn-primary" : "t-btn-soft t-muted"
                    }`}
                  >
                    {rule.enabled ? "启用" : "停用"}
                  </button>
                  <button
                    onClick={() => handleDelete(rule.rule_id)}
                    className="p-1 rounded hover:bg-white/10 t-muted hover:t-up"
                    title="删除规则"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
};
