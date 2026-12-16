import React, { useMemo, useState } from "react";
import { Sparkles } from "lucide-react";
import type { NewsItem } from "../../shared/types/domain";

interface Props {
  items: NewsItem[];
  loading?: boolean;
  onAskAi?: () => void;
}

type NewsFilter = "ALL" | "FLASH" | "NOTICE" | "REPORT";

const FILTER_LABELS: Array<[NewsFilter, string]> = [
  ["ALL", "全部"],
  ["FLASH", "快讯"],
  ["NOTICE", "公告"],
  ["REPORT", "研报"],
];

const TYPE_BADGE: Record<string, string> = {
  FLASH: "快讯",
  NOTICE: "公告",
  REPORT: "研报",
};

const SENTIMENT_META: Record<string, { label: string; cls: string }> = {
  BULL: { label: "利好", cls: "t-badge-up" },
  RISK: { label: "风险", cls: "t-badge-down" },
  NEUTRAL: { label: "中性", cls: "t-subtle t-muted" },
};

export const StockNewsTab: React.FC<Props> = ({ items, loading = false, onAskAi }) => {
  const [filter, setFilter] = useState<NewsFilter>("ALL");
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const filtered = useMemo(
    () => (filter === "ALL" ? items : items.filter((n) => n.news_type === filter)),
    [items, filter]
  );

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {FILTER_LABELS.map(([key, label]) => (
            <button
              key={key}
              onClick={() => setFilter(key)}
              className={`px-2.5 py-1 rounded-lg text-xs transition ${
                filter === key ? "t-btn-primary" : "t-btn-soft t-muted"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        {onAskAi && (
          <button onClick={onAskAi} className="t-btn-soft px-2.5 py-1 text-[11px] flex items-center gap-1">
            <Sparkles className="w-3 h-3" style={{ color: "var(--t-accent)" }} />
            <span>AI 提炼利好与风险</span>
          </button>
        )}
      </div>

      {loading && items.length === 0 ? (
        <div className="t-subtle p-6 text-center text-xs t-muted animate-pulse">正在拉取个股资讯与公告...</div>
      ) : filtered.length === 0 ? (
        <div className="t-subtle p-6 text-center text-xs t-muted">当前分类暂无相关资讯</div>
      ) : (
        <div className="space-y-2">
          {filtered.map((n) => {
            const sentiment = n.sentiment_hint ? SENTIMENT_META[n.sentiment_hint] : null;
            const isExpanded = expandedId === n.news_id;
            const tsText = n.published_at ? n.published_at.replace("T", " ").slice(0, 16) : "";

            return (
              <div
                key={n.news_id}
                onClick={() => setExpandedId(isExpanded ? null : n.news_id)}
                className="t-subtle p-3 cursor-pointer hover:border-white/20 transition space-y-1.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                  <div className="flex items-center gap-1.5">
                    <span className="t-badge-accent px-1.5 py-0.5 rounded text-[10px]">
                      {TYPE_BADGE[n.news_type] ?? n.news_type}
                    </span>
                    {sentiment && (
                      <span className={`px-1.5 py-0.5 rounded text-[10px] ${sentiment.cls}`}>
                        {sentiment.label}
                      </span>
                    )}
                    <span className="t-muted">{n.source}</span>
                  </div>
                  <span className="mono t-muted">{tsText}</span>
                </div>

                <div className="text-xs font-medium t-strong leading-snug">{n.title}</div>

                {n.content && (
                  <p className={`text-[11px] t-muted leading-relaxed ${isExpanded ? "" : "line-clamp-2"}`}>
                    {n.content}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
