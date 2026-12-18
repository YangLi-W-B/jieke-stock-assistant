import React from "react";
import { BrowserRouter, Route, Routes, useNavigate } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AppShell } from "./app/shell/AppShell";
import { MarketOverviewPage } from "./features/market/MarketOverviewPage";
import { StockListPage } from "./features/stocks/StockListPage";
import { StockDetailDrawer } from "./features/stocks/StockDetailDrawer";
import { LhbPage } from "./features/lhb/LhbPage";
import { ScreenerPage } from "./features/screener/ScreenerPage";
import { BacktestPage } from "./features/backtest/BacktestPage";
import { TimeMachinePage } from "./features/timemachine/TimeMachinePage";
import { AgentStudioPage } from "./features/agents/AgentStudioPage";
import { WorkflowPage } from "./features/workflow/WorkflowPage";
import { SchedulerPage } from "./features/scheduler/SchedulerPage";
import { ChatPage } from "./features/chat/ChatPage";
import { FloatingCopilot } from "./features/chat/FloatingCopilot";
import { SettingsPage } from "./features/settings/SettingsPage";
import { ErrorBoundary } from "./shared/ui/ErrorBoundary";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      refetchOnWindowFocus: false,
    },
  },
});

const RoutedStockDrawer: React.FC = () => {
  const navigate = useNavigate();
  return <StockDetailDrawer onNavigate={(path) => navigate(path)} />;
};

export const App: React.FC = () => (
  <QueryClientProvider client={queryClient}>
    <BrowserRouter>
      <AppShell>
        <ErrorBoundary>
          <Routes>
            <Route path="/" element={<MarketOverviewPage />} />
            <Route path="/stocks" element={<StockListPage />} />
            <Route path="/lhb" element={<LhbPage />} />
            <Route path="/screener" element={<ScreenerPage />} />
            <Route path="/backtest" element={<BacktestPage />} />
            <Route path="/timemachine" element={<TimeMachinePage />} />
            <Route path="/chat" element={<ChatPage />} />
            <Route path="/agents" element={<AgentStudioPage />} />
            <Route path="/workflow" element={<WorkflowPage />} />
            <Route path="/scheduler" element={<SchedulerPage />} />
            <Route path="/settings" element={<SettingsPage />} />
          </Routes>
        </ErrorBoundary>
      </AppShell>
      <RoutedStockDrawer />
      <FloatingCopilot />
    </BrowserRouter>
  </QueryClientProvider>
);

export default App;
