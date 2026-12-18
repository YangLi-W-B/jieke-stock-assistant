import React, { useState } from "react";
import { ChevronDown, ChevronUp, Sparkles, User, Wrench } from "lucide-react";
import { MarkdownRenderer } from "../../shared/ui/MarkdownRenderer";
import type { ChatMessage, ToolTraceItem } from "../../shared/types/domain";

interface Props {
  messages: ChatMessage[];
  streamingText: string;
  streamingTools: ToolTraceItem[];
  isSending: boolean;
  emptyTitle?: string;
  emptyHint?: string;
  onSelectPrompt?: (prompt: string) => void;
}

const STARTER_PROMPTS = [
  { title: "盘面情绪复盘", prompt: "复盘今日 A 股大盘情绪、涨跌停结构与核心资金主线" },
  { title: "轮动与资金方向", prompt: "梳理近 5 日强势轮动板块与主力资金净流入前排方向" },
  { title: "龙头连板接力", prompt: "@龙头接力 分析当前连板梯队高度、核心活口与接力胜率" },
  { title: "个股全维诊断", prompt: "从趋势结构、财务增速与龙虎榜席位全维诊断 300308.SZ" },
];

const ToolCapsule: React.FC<{ trace: ToolTraceItem[] }> = ({ trace }) => {
  const [open, setOpen] = useState(false);
  if (!trace || trace.length === 0) return null;
  return (
    <div className="mb-1.5">
      <button
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[11px] t-subtle t-muted hover:t-strong transition"
      >
        <Wrench className="w-3 h-3" style={{ color: "var(--t-accent)" }} />
        <span>已核验 {trace.length} 项市场数据</span>
        {open ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
      </button>
      {open && (
        <div className="mt-1.5 space-y-1 pl-1">
          {trace.map((t, idx) => (
            <div key={idx} className="t-subtle px-2.5 py-1 text-[11px] flex items-center justify-between gap-2">
              <span className="truncate t-strong">
                {t.summary_line || t.tool_name}
              </span>
              {typeof t.latency_ms === "number" && (
                <span className="mono text-[10px] t-muted shrink-0">{t.latency_ms}ms</span>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

export const ChatMessageStream: React.FC<Props> = ({
  messages,
  streamingText,
  streamingTools,
  isSending,
  emptyTitle = "Alpha·A 投研总管就绪",
  emptyHint = "可直接询问大盘情绪、板块轮动、龙虎榜席位或输入股票代码，也可以输入 @大盘情绪 / @龙虎榜游资 召唤专职分析师。",
  onSelectPrompt,
}) => {
  if (messages.length === 0 && !isSending) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center p-6 text-center space-y-4 overflow-y-auto">
        <div className="flex flex-col items-center space-y-2">
          <div
            className="w-10 h-10 rounded-xl flex items-center justify-center"
            style={{ background: "var(--t-accent-soft)", border: "1px solid var(--t-accent-border)" }}
          >
            <Sparkles className="w-5 h-5" style={{ color: "var(--t-accent)" }} />
          </div>
          <div className="text-sm font-semibold t-strong">{emptyTitle}</div>
          <p className="text-xs t-muted max-w-md leading-relaxed">{emptyHint}</p>
        </div>
        {onSelectPrompt && (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 max-w-xl w-full pt-1">
            {STARTER_PROMPTS.map((item) => (
              <button
                key={item.title}
                type="button"
                onClick={() => onSelectPrompt(item.prompt)}
                className="t-subtle p-2.5 text-left hover:border-white/25 transition space-y-0.5"
              >
                <div className="text-[11px] font-semibold t-strong">{item.title}</div>
                <div className="text-[11px] t-muted line-clamp-2 leading-snug">{item.prompt}</div>
              </button>
            ))}
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-y-auto px-4 py-3 space-y-3">
      {messages.map((m) => {
        const isUser = m.role === "user";
        return (
          <div key={m.id} className={`flex gap-2.5 ${isUser ? "justify-end" : "justify-start"}`}>
            {!isUser && (
              <div
                className="w-6 h-6 rounded-lg flex items-center justify-center shrink-0 mt-0.5"
                style={{ background: "var(--t-accent-soft)", border: "1px solid var(--t-accent-border)" }}
              >
                <Sparkles className="w-3.5 h-3.5" style={{ color: "var(--t-accent)" }} />
              </div>
            )}
            <div
              className={`max-w-[85%] rounded-xl px-3.5 py-2.5 text-xs leading-relaxed ${
                isUser ? "t-btn-primary" : "t-card t-strong"
              }`}
            >
              {!isUser && <ToolCapsule trace={m.tool_trace} />}
              {isUser ? (
                <div className="whitespace-pre-wrap break-words">{m.content}</div>
              ) : (
                <MarkdownRenderer content={m.content} />
              )}
            </div>
            {isUser && (
              <div className="w-6 h-6 rounded-lg t-subtle flex items-center justify-center shrink-0 mt-0.5">
                <User className="w-3.5 h-3.5 t-muted" />
              </div>
            )}
          </div>
        );
      })}

      {isSending && (
        <div className="flex gap-2.5 justify-start">
          <div
            className="w-6 h-6 rounded-lg flex items-center justify-center shrink-0 mt-0.5"
            style={{ background: "var(--t-accent-soft)", border: "1px solid var(--t-accent-border)" }}
          >
            <Sparkles className="w-3.5 h-3.5 animate-pulse" style={{ color: "var(--t-accent)" }} />
          </div>
          <div className="max-w-[85%] rounded-xl px-3.5 py-2.5 text-xs leading-relaxed t-card t-strong">
            <ToolCapsule trace={streamingTools} />
            {streamingText ? (
              <MarkdownRenderer content={streamingText} />
            ) : (
              <div className="t-muted animate-pulse">正在查询盘面数据并组织研判...</div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
