import React, { useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  Bot,
  CalendarClock,
  ChevronLeft,
  Filter,
  GitBranch,
  History,
  LayoutDashboard,
  List,
  MessageSquare,
  RotateCcw,
  Settings,
  Star,
} from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";

interface NavItem {
  path: string;
  label: string;
  icon: React.FC<{ className?: string }>;
  badge?: string;
}

const NAV_GROUPS: Array<{ title: string; items: NavItem[] }> = [
  {
    title: "盘面洞察",
    items: [
      { path: "/", label: "盘面驾驶舱", icon: LayoutDashboard },
      { path: "/stocks", label: "股票列表", icon: List },
      { path: "/lhb", label: "龙虎榜", icon: Star },
    ],
  },
  {
    title: "量化研究",
    items: [
      { path: "/screener", label: "策略选股", icon: Filter },
      { path: "/backtest", label: "回测中心", icon: RotateCcw },
      { path: "/timemachine", label: "K 线时光机", icon: History },
    ],
  },
  {
    title: "AI 投研与编排",
    items: [
      { path: "/chat", label: "AI 对话", icon: MessageSquare },
      { path: "/agents", label: "Agent 工作室", icon: Bot },
      { path: "/workflow", label: "工作流画布", icon: GitBranch },
      { path: "/scheduler", label: "定时任务", icon: CalendarClock },
    ],
  },
];

export const SidebarRail: React.FC = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const collapsed = useUiStore((s) => s.sidebarCollapsed);
  const toggleSidebar = useUiStore((s) => s.toggleSidebar);
  const [tooltip, setTooltip] = useState<{ label: string; top: number; left: number } | null>(null);
  const { data: health } = useQuery({
    queryKey: ["health"],
    queryFn: () => apiRequest<{ status: string }>("/api/health"),
    refetchInterval: 30000,
    retry: false,
  });

  const isActive = (path: string) =>
    path === "/" ? location.pathname === "/" : location.pathname.startsWith(path);

  const handleMouseEnter = (label: string, e: React.MouseEvent<HTMLButtonElement>) => {
    if (!collapsed) return;
    const rect = e.currentTarget.getBoundingClientRect();
    setTooltip({ label, top: rect.top + rect.height / 2 - 13, left: rect.right + 12 });
  };

  return (
    <div
      data-testid="sidebar-rail"
      data-collapsed={collapsed ? "true" : "false"}
      className="shrink-0 sticky top-12 h-[calc(100vh-3rem)] t-hl-r transition-[width] duration-200 ease-out"
      style={{
        width: collapsed ? 58 : 216,
        background: "var(--t-sidebar)",
      }}
    >
      {/* Right-edge collapse handle centered vertically so it never overlaps nav text or table headers */}
      <button
        data-testid="sidebar-edge-toggle"
        onClick={toggleSidebar}
        title={collapsed ? "展开左侧栏 (快捷键 [)" : "收起左侧栏 (快捷键 [)"}
        className="absolute -right-[11px] top-1/2 -translate-y-1/2 z-20 w-[22px] h-9 rounded-full flex items-center justify-center transition hover:scale-105"
        style={{
          background: "var(--t-surface)",
          border: "1px solid var(--t-border-strong)",
          color: "var(--t-muted)",
          boxShadow: "var(--t-shadow)",
        }}
      >
        <ChevronLeft
          className="w-3.5 h-3.5 transition-transform duration-200"
          style={{ transform: collapsed ? "rotate(180deg)" : "rotate(0deg)" }}
        />
      </button>

      <aside
        className={`h-full flex flex-col justify-between py-3 ${
          collapsed ? "px-2" : "pl-2.5 pr-4"
        } overflow-y-auto overflow-x-hidden`}
      >
        <div className="space-y-4">
          {NAV_GROUPS.map((group, gIdx) => (
            <div key={group.title} className="space-y-0.5">
              {gIdx > 0 && collapsed && (
                <div className="h-px my-2 mx-1.5" style={{ background: "var(--t-border)" }} />
              )}
              {!collapsed && (
                <div className="px-2 pb-1 text-xs t-muted select-none">{group.title}</div>
              )}
              {group.items.map((item) => {
                const Icon = item.icon;
                const active = isActive(item.path);
                return (
                  <button
                    key={item.path}
                    onClick={() => navigate(item.path)}
                    onMouseEnter={(e) => handleMouseEnter(item.label, e)}
                    onMouseLeave={() => setTooltip(null)}
                    className={`w-full rounded-lg text-xs font-medium flex items-center transition ${
                      collapsed ? "justify-center h-9 px-0" : "justify-between px-2.5 py-2"
                    }`}
                    style={{
                      background: active ? "var(--t-accent-soft)" : "transparent",
                      color: active ? "var(--t-fg-strong)" : "var(--t-muted)",
                      border: active ? "1px solid var(--t-accent-border)" : "1px solid transparent",
                    }}
                  >
                    <span className="flex items-center gap-2.5 min-w-0">
                      <Icon className="w-4 h-4 shrink-0" />
                      {!collapsed && <span className="truncate">{item.label}</span>}
                    </span>
                  </button>
                );
              })}
            </div>
          ))}
        </div>

        {/* Bottom pinned Settings */}
        <div className="pt-2.5 t-hl-t space-y-1.5">
          <button
            onClick={() => navigate("/settings")}
            onMouseEnter={(e) => handleMouseEnter("系统设置（数据源 · 大模型 · 外观）", e)}
            onMouseLeave={() => setTooltip(null)}
            className={`w-full rounded-lg text-xs font-medium flex items-center transition ${
              collapsed ? "justify-center h-9 px-0" : "justify-between px-2.5 py-2"
            }`}
            style={{
              background: isActive("/settings") ? "var(--t-accent-soft)" : "transparent",
              color: isActive("/settings") ? "var(--t-fg-strong)" : "var(--t-muted)",
              border: isActive("/settings") ? "1px solid var(--t-accent-border)" : "1px solid transparent",
            }}
          >
            <span className="flex items-center gap-2.5">
              <Settings className="w-4 h-4 shrink-0" />
              {!collapsed && <span>系统设置</span>}
            </span>
          </button>

          {!collapsed && (
            <div className="px-2.5 py-1 flex items-center gap-2 text-xs t-muted">
              <Activity className={`w-3.5 h-3.5 shrink-0 ${health ? "t-down" : "t-muted"}`} />
              <span className="truncate">{health ? "后端已连接" : "服务连接中"}</span>
            </div>
          )}
        </div>
      </aside>

      {tooltip && collapsed && (
        <div
          className="fixed z-50 px-2.5 py-1 rounded-md t-card text-xs font-medium whitespace-nowrap pointer-events-none"
          style={{ left: tooltip.left, top: tooltip.top }}
        >
          {tooltip.label}
        </div>
      )}
    </div>
  );
};
