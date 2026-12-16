import React from "react";
import { CopyPlus, Minimize2, X } from "lucide-react";
import type { ChatDiagnostics } from "../../shared/types/domain";

interface Props {
  open: boolean;
  diagnostics: ChatDiagnostics | null;
  compacting: boolean;
  onClose: () => void;
  onManualCompact: () => void;
  onBranchWithSummary: () => void;
}

export const ChatDebugDrawer: React.FC<Props> = ({
  open,
  diagnostics,
  compacting,
  onClose,
  onManualCompact,
  onBranchWithSummary,
}) => {
  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end"
      style={{ background: "rgba(0,0,0,0.42)" }}
      onClick={onClose}
    >
      <aside
        onClick={(e) => e.stopPropagation()}
        className="w-full max-w-[400px] h-full flex flex-col t-hl-l"
        style={{ background: "var(--t-bg)" }}
      >
        <div
          className="px-4 py-3 t-hl-b flex items-center justify-between"
          style={{ background: "var(--t-surface)" }}
        >
          <div>
            <h3 className="text-sm font-semibold t-strong">会话调试详情</h3>
            <p className="text-[11px] t-muted">上下文水位、缓存命中率与滞后压缩管理</p>
          </div>
          <button onClick={onClose} className="t-btn-soft p-1" aria-label="关闭调试详情">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-4 text-xs">
          {!diagnostics ? (
            <div className="t-subtle p-4 text-center t-muted">请先选择或开始一个会话</div>
          ) : (
            <>
              {/* Context Watermark */}
              <div className="t-card p-3 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="t-muted">上下文水位</span>
                  <span className="mono font-semibold t-strong">
                    {diagnostics.estimated_tokens} / {diagnostics.high_watermark} ({diagnostics.watermark_pct}%)
                  </span>
                </div>
                <div className="h-2 rounded-full overflow-hidden" style={{ background: "var(--t-elevated)" }}>
                  <div
                    className="h-full transition-all"
                    style={{
                      width: `${Math.min(100, Math.max(2, diagnostics.watermark_pct))}%`,
                      background: diagnostics.watermark_pct >= 80 ? "var(--t-up)" : "var(--t-accent)",
                    }}
                  />
                </div>
                <div className="text-[10px] t-muted">
                  高水位自动触发批量压缩回落至 ~{diagnostics.low_watermark} tokens，日常多轮纯追加以维持高缓存命中率。
                </div>
              </div>

              {/* Cache & TTFT Metrics */}
              <div className="grid grid-cols-2 gap-2.5">
                <div className="t-subtle p-3">
                  <div className="text-[11px] t-muted">Prompt Cache 命中率</div>
                  <div className="mono text-base font-semibold t-down mt-1">
                    {diagnostics.last_cache_hit_rate}%
                  </div>
                  <div className="mono text-[10px] t-muted mt-0.5">
                    {diagnostics.last_cached_tokens} / {diagnostics.last_prompt_tokens} tok
                  </div>
                </div>
                <div className="t-subtle p-3">
                  <div className="text-[11px] t-muted">最近首字延迟 (TTFT)</div>
                  <div className="mono text-base font-semibold t-strong mt-1">
                    {diagnostics.last_ttft_ms} ms
                  </div>
                  <div className="mono text-[10px] t-muted mt-0.5">
                    已归档轮次：{diagnostics.compacted_count} 条
                  </div>
                </div>
              </div>

              {/* Actions */}
              <div className="flex flex-col gap-2">
                <button
                  onClick={onManualCompact}
                  disabled={compacting}
                  className="t-btn-soft px-3 py-2 text-xs flex items-center justify-center gap-1.5 disabled:opacity-50"
                >
                  <Minimize2 className="w-3.5 h-3.5" />
                  <span>{compacting ? "正在整理摘要..." : "手动压缩整理上下文"}</span>
                </button>
                <button
                  onClick={onBranchWithSummary}
                  className="t-btn-soft px-3 py-2 text-xs flex items-center justify-center gap-1.5"
                >
                  <CopyPlus className="w-3.5 h-3.5" />
                  <span>携带当前摘要新开会话</span>
                </button>
              </div>

              {/* Compaction Anchor Preview */}
              <div className="t-card p-3 space-y-1.5">
                <div className="font-semibold t-strong">当前压缩摘要锚点</div>
                {diagnostics.compaction_anchor ? (
                  <div className="text-[11px] leading-relaxed whitespace-pre-wrap t-muted">
                    {diagnostics.compaction_anchor}
                  </div>
                ) : (
                  <div className="text-[11px] t-muted">当前会话尚未触发压缩，保留全部原始历史轮次。</div>
                )}
              </div>
            </>
          )}
        </div>
      </aside>
    </div>
  );
};
