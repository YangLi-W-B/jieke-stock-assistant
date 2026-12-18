import React from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { BellRing, MessageSquare, Search } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { apiRequest } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import type { LayoutMode, ThemeMode } from "../../shared/types/domain";

const THEME_OPTIONS: Array<{ id: ThemeMode; label: string }> = [
  { id: "graphite", label: "暗夜石墨" },
  { id: "charcoal", label: "暖炭护眼" },
  { id: "paper", label: "雾白纸感" },
];

const LAYOUT_OPTIONS: Array<{ id: LayoutMode; label: string }> = [
  { id: "compact", label: "紧凑盯盘" },
  { id: "editorial", label: "舒展阅读" },
];

const SESSION_LABELS: Record<string, string> = {
  PRE: "盘前",
  AUCTION: "竞价",
  INTRADAY: "盘中",
  NOON_BREAK: "午休",
  POST: "盘后",
  CLOSED: "休市",
};

export const TopBar: React.FC = () => {
  const navigate = useNavigate();
  const location = useLocation();
  const theme = useUiStore((s) => s.theme);
  const layout = useUiStore((s) => s.layout);
  const setTheme = useUiStore((s) => s.setTheme);
  const setLayout = useUiStore((s) => s.setLayout);
  const setCmdOpen = useUiStore((s) => s.setCmdOpen);
  const toggleCopilot = useUiStore((s) => s.toggleCopilot);
  const unreadAnomalies = useUiStore((s) => s.unreadAnomalies);
  const clearUnreadAnomalies = useUiStore((s) => s.clearUnreadAnomalies);

  const { data: health } = useQuery({
    queryKey: ["health"],
    queryFn: () => apiRequest<{ status: string; session: string; timestamp: string }>("/api/health"),
    refetchInterval: 30000,
    retry: false,
  });

  const sessionLabel = health?.session ? SESSION_LABELS[health.session] || health.session : "连接中";
  const timeStr = health?.timestamp ? health.timestamp.slice(11, 16) : "--:--";

  return (
    <header
      className="sticky top-0 z-30 h-12 px-4 flex items-center justify-between gap-3 t-hl-b"
      style={{ background: "var(--t-sidebar)" }}
    >
      <div className="flex items-center gap-3 min-w-0">
        <button
          onClick={() => navigate("/")}
          className="flex items-center gap-2 shrink-0 hover:opacity-90"
        >
          <div
            className="w-6 h-6 rounded-md flex items-center justify-center text-xs font-bold"
            style={{
              background: "var(--t-accent-soft)",
              color: "var(--t-accent)",
              border: "1px solid var(--t-accent-border)",
            }}
          >
            A
          </div>
          <span className="font-semibold text-sm tracking-tight t-strong">
            ALPHA<span style={{ color: "var(--t-accent)" }}>·</span>A
          </span>
        </button>

        <button
          onClick={() => setCmdOpen(true)}
          className="h-8 px-3 rounded-lg t-subtle flex items-center justify-between gap-3 text-xs t-muted w-44 sm:w-64 lg:w-80 hover:opacity-90"
        >
          <span className="flex items-center gap-2 truncate">
            <Search className="w-3.5 h-3.5 shrink-0" />
            <span className="truncate">搜索股票、财报、新闻或页面...</span>
          </span>
          <kbd
            className="hidden sm:inline px-1.5 py-0.5 rounded text-xs mono"
            style={{ background: "var(--t-surface)", border: "1px solid var(--t-border)" }}
          >
            ⌘K
          </kbd>
        </button>
      </div>

      <div className="flex items-center gap-2 shrink-0">
        {/* 3 Low-Glare Themes */}
        <div className="hidden md:inline-flex items-center p-0.5 rounded-lg t-subtle text-xs">
          {THEME_OPTIONS.map((opt) => {
            const on = theme === opt.id;
            return (
              <button
                key={opt.id}
                onClick={() => setTheme(opt.id)}
                className="px-2 py-1 rounded-md transition"
                style={{
                  background: on ? "var(--t-surface)" : "transparent",
                  color: on ? "var(--t-fg-strong)" : "var(--t-muted)",
                  fontWeight: on ? 600 : 400,
                }}
              >
                {opt.label}
              </button>
            );
          })}
        </div>

        {/* Layout Density */}
        <div className="hidden xl:inline-flex items-center p-0.5 rounded-lg t-subtle text-xs">
          {LAYOUT_OPTIONS.map((opt) => {
            const on = layout === opt.id;
            return (
              <button
                key={opt.id}
                onClick={() => setLayout(opt.id)}
                className="px-2 py-1 rounded-md transition"
                style={{
                  background: on ? "var(--t-surface)" : "transparent",
                  color: on ? "var(--t-fg-strong)" : "var(--t-muted)",
                  fontWeight: on ? 600 : 400,
                }}
              >
                {opt.label}
              </button>
            );
          })}
        </div>

        {/* Market Session */}
        <button
          onClick={() => navigate("/settings")}
          className="hidden sm:flex items-center gap-1.5 h-8 px-2.5 t-btn-soft text-xs"
          title="查看数据源状态"
        >
          <span
            className="w-1.5 h-1.5 rounded-full"
            style={{ background: health ? "var(--t-down)" : "var(--t-warn)" }}
          />
          <span className="mono">{timeStr}</span>
          <span className="t-muted">{sessionLabel}</span>
        </button>

        {/* Unread Intraday Anomaly Badge */}
        {unreadAnomalies > 0 && (
          <button
            onClick={() => {
              clearUnreadAnomalies();
              navigate("/");
            }}
            className="h-8 px-2.5 t-badge-up rounded-lg text-xs flex items-center gap-1"
            title="查看盘中异动提醒"
          >
            <BellRing className="w-3.5 h-3.5" />
            <span className="mono font-semibold">{unreadAnomalies}</span>
          </button>
        )}

        {/* Non-overlapping TopBar Floating Copilot Entry (hidden when already in full /chat workspace) */}
        {location.pathname !== "/chat" && (
          <button
            onClick={() => toggleCopilot()}
            className="h-8 px-3 t-btn-primary text-xs flex items-center gap-1.5 whitespace-nowrap"
            title="打开右侧悬浮 AI 副驾"
          >
            <MessageSquare className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">AI 副驾</span>
          </button>
        )}
      </div>
    </header>
  );
};
