import React from "react";
import { useSearchParams } from "react-router-dom";
import { BookOpen, History, Target } from "lucide-react";
import { AnalogCompareTab } from "./AnalogCompareTab";

export type TimeMachineTabId = "analog" | "drill" | "notes";

const TABS: Array<{ id: TimeMachineTabId; label: string; desc: string; icon: React.FC<{ className?: string }> }> = [
  { id: "analog", label: "历史分身比对", desc: "全市场/同题材概率扇形", icon: History },
  { id: "drill", label: "盲测复盘训练", desc: "带真实公告与大盘背景", icon: Target },
  { id: "notes", label: "复盘笔记与胜率", desc: "标签红黑榜与 Markdown 导出", icon: BookOpen },
];

export const TimeMachinePage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const rawTab = searchParams.get("tab");
  const activeTab: TimeMachineTabId =
    rawTab === "drill" || rawTab === "notes" || rawTab === "analog" ? rawTab : "analog";
  const initialCode = searchParams.get("code");

  const handleTabChange = (tab: TimeMachineTabId) => {
    const next = new URLSearchParams(searchParams);
    next.set("tab", tab);
    if (tab !== "analog") next.delete("code");
    setSearchParams(next, { replace: true });
  };

  return (
    <div className="space-y-3">
      {/* Header + 3-Tab Switcher */}
      <div className="t-card p-3 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold t-strong flex items-center gap-2">
            <History className="w-4 h-4" style={{ color: "var(--t-accent)" }} />
            <span>K 线时光机</span>
            <span className="t-badge text-[11px] font-normal">本地 0 Token 驱动</span>
          </h2>
          <p className="text-xs t-muted mt-0.5">
            多维历史 K 线分身与概率扇形 · 严格防泄题历史公告盲测训练 · 胜率沉淀与 Obsidian 导出
          </p>
        </div>

        <div
          className="flex flex-wrap items-center gap-1 p-1 rounded-xl"
          style={{ background: "var(--t-elevated)" }}
        >
          {TABS.map((t) => {
            const Icon = t.icon;
            const active = activeTab === t.id;
            return (
              <button
                key={t.id}
                onClick={() => handleTabChange(t.id)}
                className={`px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition ${
                  active ? "t-btn-primary" : "t-muted hover:t-strong"
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                <span>{t.label}</span>
              </button>
            );
          })}
        </div>
      </div>

      {activeTab === "analog" && <AnalogCompareTab initialCode={initialCode} />}
      {activeTab === "drill" && (
        <div className="t-card p-6 text-center text-xs t-muted">盲测复盘训练加载中...</div>
      )}
      {activeTab === "notes" && (
        <div className="t-card p-6 text-center text-xs t-muted">复盘笔记与胜率加载中...</div>
      )}
    </div>
  );
};
