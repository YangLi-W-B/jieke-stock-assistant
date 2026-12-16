import React from "react";
import { AlertTriangle, CheckCircle2, Code2, Play, ShieldAlert } from "lucide-react";
import type { ValidationReport } from "../../shared/types/domain";

export const DEFAULT_PYTHON_TEMPLATE = `def select(ctx):
    """无状态选股契约：仅允许访问截至 ctx.as_of_date 的历史数据"""
    df = ctx.features_frame()
    if df.is_empty():
        return []
    sub = df.filter(
        (ctx.pl.col("is_st") == False)
        & (ctx.pl.col("breakout_20d_high") == True)
        & (ctx.pl.col("volume_ratio_5d") >= 1.5)
    ).sort("volume_ratio_5d", descending=True).head(30)
    return [
        {
            "ts_code": r["ts_code"],
            "score": float(r.get("volume_ratio_5d") or 0.0),
            "matched_reasons": ["放量突破20日新高"],
        }
        for r in sub.to_dicts()
    ]
`;

interface Props {
  code: string;
  aiDraftPendingReview: boolean;
  validation?: ValidationReport | null;
  running?: boolean;
  onChange: (nextCode: string) => void;
  onValidate: () => void;
  onConfirmAndRun: () => void;
}

export const PythonStrategyEditor: React.FC<Props> = ({
  code,
  aiDraftPendingReview,
  validation,
  running = false,
  onChange,
  onValidate,
  onConfirmAndRun,
}) => {
  return (
    <div className="space-y-2.5">
      {aiDraftPendingReview && (
        <div className="t-badge-warn rounded-lg px-3 py-2.5 text-xs flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-start gap-2">
            <ShieldAlert className="w-4 h-4 shrink-0 mt-0.5" />
            <div>
              <div className="font-semibold">AI 已生成脚本草稿，尚未自动执行</div>
              <div className="opacity-90">请仔细审阅下方选股逻辑，确认无误后再手动点击「确认代码并运行」。</div>
            </div>
          </div>
          <button
            type="button"
            disabled={running}
            onClick={onConfirmAndRun}
            className="t-btn-primary px-3 py-1.5 text-xs inline-flex items-center gap-1 disabled:opacity-50"
          >
            <Play className="w-3.5 h-3.5" />
            确认代码并运行
          </button>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-1.5 t-muted">
          <Code2 className="w-3.5 h-3.5" style={{ color: "var(--t-accent)" }} />
          <span>
            统一契约：<code className="mono t-strong">def select(ctx) -&gt; list[dict]</code>（隔离进程执行，仅读截至评估日历史切片）
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          {!code.trim() && (
            <button
              type="button"
              onClick={() => onChange(DEFAULT_PYTHON_TEMPLATE)}
              className="t-btn-soft px-2 py-1 text-xs"
            >
              填入标准模板
            </button>
          )}
          <button type="button" onClick={onValidate} className="t-btn-soft px-2.5 py-1 text-xs">
            静态安全与防前视校验
          </button>
        </div>
      </div>

      <textarea
        value={code}
        onChange={(e) => onChange(e.target.value)}
        rows={14}
        spellCheck={false}
        placeholder={DEFAULT_PYTHON_TEMPLATE}
        className="w-full rounded-lg p-3 text-xs mono leading-relaxed t-strong focus:outline-none"
        style={{
          background: "var(--t-bg)",
          border: "1px solid var(--t-border-strong)",
          resize: "vertical",
        }}
      />

      <div className="t-subtle px-3 py-2 text-[11px] t-muted flex flex-wrap gap-x-4 gap-y-1">
        <span>
          <code className="mono t-strong">ctx.as_of_date</code> 当前评估日期
        </span>
        <span>
          <code className="mono t-strong">ctx.features_frame()</code> 预计算技术/量价/龙虎榜特征表
        </span>
        <span>
          <code className="mono t-strong">ctx.daily_bars(120)</code> 历史日线
        </span>
        <span>
          <code className="mono t-strong">ctx.dragon_tiger(10)</code> 近期龙虎榜
        </span>
        <span>
          <code className="mono t-strong">ctx.pl</code> Polars 模块
        </span>
      </div>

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
          {validation.errors.length > 0 || validation.live_only ? (
            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          ) : (
            <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
          )}
          <div className="space-y-0.5">
            {validation.errors.length > 0 ? (
              <div>脚本校验失败：{validation.errors.join("；")}</div>
            ) : validation.live_only ? (
              <div>仅实盘模式（live_only）：{validation.live_only_reasons.join("；")}</div>
            ) : (
              <div>
                语法与防前视校验通过 · 支持历史仿真回测
                {validation.available_start_date && validation.available_end_date
                  ? `（${validation.available_start_date} ~ ${validation.available_end_date}）`
                  : ""}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
