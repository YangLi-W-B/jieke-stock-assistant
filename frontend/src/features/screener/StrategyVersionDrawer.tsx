import React from "react";
import { useQuery } from "@tanstack/react-query";
import { History, RotateCcw, X } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import type { StrategyVersionRecord } from "../../shared/types/domain";

interface Props {
  open: boolean;
  strategyId: string | null;
  strategyName: string;
  onClose: () => void;
  onRestore: (v: StrategyVersionRecord) => void;
}

export const StrategyVersionDrawer: React.FC<Props> = ({
  open,
  strategyId,
  strategyName,
  onClose,
  onRestore,
}) => {
  const { data, isLoading } = useQuery({
    queryKey: ["screener", "versions", strategyId],
    queryFn: () =>
      apiRequest<{ items: StrategyVersionRecord[] }>(
        `/api/screener/strategies/${encodeURIComponent(strategyId!)}/versions`,
      ),
    enabled: Boolean(open && strategyId),
  });

  if (!open || !strategyId) return null;

  const versions = data?.items ?? [];

  return (
    <div onClick={onClose} className="fixed inset-0 z-50 bg-black/50 flex justify-end">
      <div
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-md h-full flex flex-col t-card rounded-none rounded-l-xl overflow-hidden"
      >
        <div className="px-4 py-3 t-hl-b flex items-center justify-between">
          <div className="flex items-center gap-2 text-sm font-semibold t-strong">
            <History className="w-4 h-4" style={{ color: "var(--t-accent)" }} />
            <span>版本历史 · {strategyName}</span>
          </div>
          <button type="button" onClick={onClose} className="p-1 t-muted hover:t-strong">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-3 space-y-2.5 text-xs">
          {isLoading && <div className="t-muted p-4 text-center">加载版本历史...</div>}
          {!isLoading && versions.length === 0 && <div className="t-muted p-4 text-center">暂无历史版本</div>}
          {versions.map((v) => (
            <div key={v.version_id} className="t-subtle p-3 space-y-2">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-1.5">
                  <span className="t-badge-accent px-1.5 py-0.5 rounded mono font-medium">v{v.version}</span>
                  <span className="t-strong font-medium">{v.strategy_type === "python" ? "Python 脚本" : "条件组合"}</span>
                </div>
                <span className="t-muted mono text-[11px]">{v.created_at.slice(0, 16).replace("T", " ")}</span>
              </div>
              {v.note && <div className="t-muted">{v.note}</div>}
              {v.strategy_type === "python" ? (
                <pre
                  className="p-2 rounded text-[11px] mono overflow-x-auto max-h-28 t-muted"
                  style={{ background: "var(--t-bg)" }}
                >
                  {v.python_code.slice(0, 320)}
                </pre>
              ) : (
                <div className="t-muted">
                  条件逻辑 {v.condition_group.logic} · {v.condition_group.rules.length} 条筛选规则
                </div>
              )}
              <div className="flex justify-end">
                <button
                  type="button"
                  onClick={() => {
                    onRestore(v);
                    onClose();
                  }}
                  className="t-btn-soft px-2.5 py-1 text-xs inline-flex items-center gap-1"
                >
                  <RotateCcw className="w-3 h-3" />
                  恢复此版本到编辑器
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
