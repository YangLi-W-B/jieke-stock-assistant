import React, { useEffect } from "react";
import { Users, X } from "lucide-react";
import type { AgentProfile, PanelAnalysisResult } from "../../shared/types/domain";
import { MultiStylePanelView } from "./MultiStylePanelView";

export interface MultiStylePanelModalProps {
  open: boolean;
  onClose: () => void;
  agents: AgentProfile[];
  defaultTargetType?: "stock" | "market";
  defaultTsCode?: string;
  sessionId?: string | null;
  onCompleted?: (res: PanelAnalysisResult) => void;
}

export const MultiStylePanelModal: React.FC<MultiStylePanelModalProps> = ({
  open,
  onClose,
  agents,
  defaultTargetType = "stock",
  defaultTsCode = "",
  sessionId = null,
  onCompleted,
}) => {
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      onClick={onClose}
      className="fixed inset-0 z-50 bg-black/55 flex items-center justify-center p-4"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label="多风格并行会诊"
        className="w-full max-w-5xl max-h-[90vh] flex flex-col t-card overflow-hidden"
      >
        <div
          className="px-4 py-3 t-hl-b flex items-center justify-between gap-2 shrink-0"
          style={{ background: "var(--t-surface)" }}
        >
          <div className="flex items-center gap-2">
            <Users className="w-4 h-4" style={{ color: "var(--t-accent)" }} />
            <div>
              <h2 className="text-sm font-semibold t-strong">多风格并行会诊</h2>
              <p className="text-[11px] t-muted">
                单次共享快照预取 + 2–4 个交易流派并行推理 + 投研主编终审裁决
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭多风格会诊"
            className="t-btn-soft p-1.5"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4">
          <MultiStylePanelView
            agents={agents}
            targetType={defaultTargetType}
            tsCode={defaultTsCode}
            sessionId={sessionId}
            allowTargetSwitch={true}
            onCompleted={onCompleted}
          />
        </div>
      </div>
    </div>
  );
};
