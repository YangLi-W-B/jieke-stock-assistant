import React, { useEffect } from "react";
import { useLocation } from "react-router-dom";
import { wsClient } from "../../shared/api/wsClient";
import { useUiStore } from "../../shared/store/useUiStore";
import { ToastHost } from "../../shared/ui/ToastHost";
import { CommandPalette } from "./CommandPalette";
import { SidebarRail } from "./SidebarRail";
import { TopBar } from "./TopBar";

interface Props {
  children: React.ReactNode;
}

const ROUTE_TITLES: Record<string, string> = {
  "/": "盘面驾驶舱",
  "/stocks": "股票列表",
  "/lhb": "龙虎榜",
  "/screener": "策略选股",
  "/backtest": "回测中心",
  "/timemachine": "K 线时光机",
  "/chat": "AI 对话",
  "/agents": "Agent 工作室",
  "/workflow": "工作流画布",
  "/scheduler": "定时任务",
  "/settings": "系统设置",
};

export const AppShell: React.FC<Props> = ({ children }) => {
  const location = useLocation();
  const toggleSidebar = useUiStore((s) => s.toggleSidebar);
  const setCmdOpen = useUiStore((s) => s.setCmdOpen);
  const closeStockDrawer = useUiStore((s) => s.closeStockDrawer);
  const setCopilotOpen = useUiStore((s) => s.setCopilotOpen);
  const setPageTitle = useUiStore((s) => s.setPageTitle);
  const incrementUnreadAnomalies = useUiStore((s) => s.incrementUnreadAnomalies);
  const clearUnreadAnomalies = useUiStore((s) => s.clearUnreadAnomalies);
  const hydratePreferences = useUiStore((s) => s.hydratePreferences);

  useEffect(() => {
    setPageTitle(ROUTE_TITLES[location.pathname] ?? "投研工作台");
    if (location.pathname === "/chat") {
      setCopilotOpen(false);
    }
    if (location.pathname === "/") {
      clearUnreadAnomalies();
    }
  }, [location.pathname, setPageTitle, setCopilotOpen, clearUnreadAnomalies]);

  useEffect(() => {
    const unsub = wsClient.subscribe("anomaly.alert", (msg) => {
      if (msg.type === "anomaly_event" && window.location.pathname !== "/") {
        incrementUnreadAnomalies();
      }
    });
    return () => unsub();
  }, [incrementUnreadAnomalies]);

  useEffect(() => {
    hydratePreferences();
  }, [hydratePreferences]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdOpen(true);
      } else if (
        e.key === "[" &&
        !["INPUT", "TEXTAREA", "SELECT"].includes((document.activeElement?.tagName || "").toUpperCase())
      ) {
        toggleSidebar();
      } else if (e.key === "Escape") {
        if (useUiStore.getState().cmdOpen) {
          setCmdOpen(false);
        } else if (useUiStore.getState().copilotOpen) {
          setCopilotOpen(false);
        } else if (useUiStore.getState().stockDrawerOpen) {
          closeStockDrawer();
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggleSidebar, setCmdOpen, setCopilotOpen, closeStockDrawer]);

  return (
    <div className="min-h-screen flex flex-col">
      <TopBar />
      <div className="flex-1 flex min-h-0">
        <SidebarRail />
        {/* Safe left padding (pl-5 sm:pl-6) ensures right-edge sidebar handle never overlaps table headers */}
        <main className="flex-1 min-w-0 py-3 pr-3 sm:pr-4 pl-5 sm:pl-6 overflow-y-auto space-y-3">
          {children}
        </main>
      </div>
      <CommandPalette />
      <ToastHost />
    </div>
  );
};
