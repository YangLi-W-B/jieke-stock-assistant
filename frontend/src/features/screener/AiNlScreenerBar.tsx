import React, { useState } from "react";
import { Loader2, Sparkles } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import type { NlTranslateResult, StrategyType } from "../../shared/types/domain";

interface Props {
  targetMode: StrategyType;
  onTranslated: (result: NlTranslateResult) => void;
}

const EXAMPLES = [
  "找放量突破20日新高且非ST的股票",
  "筛选均线多头排列、MACD红柱、近20日涨幅大于5%的标的",
  "近5日龙虎榜机构净买大于0.3亿的创业板个股",
];

export const AiNlScreenerBar: React.FC<Props> = ({ targetMode, onTranslated }) => {
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [explanation, setExplanation] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = query.trim();
    if (!trimmed || loading) return;
    setLoading(true);
    setError(null);
    try {
      const res = await apiRequest<NlTranslateResult>("/api/screener/nl-translate", {
        method: "POST",
        body: JSON.stringify({ query: trimmed, target_mode: targetMode }),
      });
      setExplanation(res.explanation);
      onTranslated(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "自然语言翻译失败");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="t-accent-box p-3 space-y-2">
      <form onSubmit={handleSubmit} className="flex flex-wrap items-center gap-2">
        <div className="flex items-center gap-1.5 text-xs font-medium shrink-0" style={{ color: "var(--t-accent)" }}>
          <Sparkles className="w-4 h-4" />
          <span>AI 自然语言选股</span>
        </div>
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={
            targetMode === "python"
              ? "描述选股逻辑，AI 将生成可审阅的 Python 脚本草稿（不会自动运行）..."
              : "用大白话描述选股思路，AI 将翻译为可微调的结构化条件..."
          }
          className="flex-1 min-w-[220px] rounded-md px-2.5 py-1.5 text-xs t-strong"
          style={{ border: "1px solid var(--t-border)", background: "var(--t-surface)" }}
        />
        <button
          type="submit"
          disabled={loading || !query.trim()}
          className="t-btn-primary px-3 py-1.5 text-xs inline-flex items-center gap-1.5 disabled:opacity-50"
        >
          {loading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
          {targetMode === "python" ? "生成脚本草稿" : "翻译为条件"}
        </button>
      </form>

      <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
        <span className="t-muted">试试：</span>
        {EXAMPLES.map((ex) => (
          <button
            key={ex}
            type="button"
            onClick={() => setQuery(ex)}
            className="t-btn-soft px-2 py-0.5 text-[11px] t-muted hover:t-strong"
          >
            {ex}
          </button>
        ))}
      </div>

      {explanation && (
        <div className="text-xs px-2.5 py-1.5 rounded-md t-subtle t-strong">{explanation}</div>
      )}
      {error && <div className="text-xs t-up">{error}</div>}
    </div>
  );
};
