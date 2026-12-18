import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi, beforeEach } from "vitest";
import { TimeMachinePage } from "../TimeMachinePage";
import { AnalogFanChart, buildAnalogFanOption } from "../AnalogFanChart";
import { StockKLineChart } from "../../stocks/StockKLineChart";
import { apiRequest } from "../../../shared/api/client";

vi.mock("../../../shared/ui/EChartBox", () => ({
  EChartBox: ({ height }: { height?: number }) => (
    <div data-testid="mock-echart" data-height={height ?? 300} />
  ),
}));

vi.mock("../../../shared/api/client", async () => {
  const actual = await vi.importActual<typeof import("../../../shared/api/client")>(
    "../../../shared/api/client"
  );
  return {
    ...actual,
    apiRequest: vi.fn(),
  };
});

const mockedApi = vi.mocked(apiRequest);

const MOCK_ANALOG_RESPONSE = {
  ts_code: "300308.SZ",
  stock_name: "中际旭创",
  industry: "光模块",
  concepts: ["CPO概念"],
  end_date: "2026-01-15",
  window_size: 20,
  horizon: 10,
  requested_scope: "concept",
  effective_scope: "industry",
  scope_note: "同题材本地有日线标的不足 5 只，已自动回退至同行业扫描。",
  resolved_concepts: ["CPO概念"],
  peer_total: 20,
  peer_with_bars: 3,
  scanned_stocks: 42,
  scanned_windows: 6820,
  query_bars: [
    { trade_date: "2026-01-14", open: 100, high: 105, low: 99, close: 104, volume: 100000, change_pct: 4.0 },
    { trade_date: "2026-01-15", open: 104, high: 109, low: 103, close: 108, volume: 180000, change_pct: 3.85 },
  ],
  match_window_start_idx: 0,
  fan: {
    steps: [0, 1, 2, 3, 4, 5],
    p25: [0, -1, 0, 1, 2, 3],
    p50: [0, 1, 2.5, 4, 5.5, 6.4],
    p75: [0, 3, 5, 7, 9, 11],
    min_vals: [0, -4, -5, -4, -3, -2],
    max_vals: [0, 6, 9, 12, 15, 18],
  },
  horizon_stats: {
    "5": { horizon: 5, sample_count: 10, win_rate: 60.0, strong_up_rate: 30, strong_down_rate: 10, median_return: 3.2, mean_return: 3.8, median_max_drawdown: -2.4, median_max_runup: 6.1, profit_loss_ratio: 1.8 },
    "10": { horizon: 10, sample_count: 10, win_rate: 70.0, strong_up_rate: 40, strong_down_rate: 10, median_return: 6.4, mean_return: 7.1, median_max_drawdown: -4.2, median_max_runup: 11.5, profit_loss_ratio: 2.15 },
    "20": { horizon: 20, sample_count: 10, win_rate: 65.0, strong_up_rate: 50, strong_down_rate: 20, median_return: 9.8, mean_return: 10.4, median_max_drawdown: -6.5, median_max_runup: 16.2, profit_loss_ratio: 2.0 },
  },
  cases: [
    {
      case_id: "300502.SZ:2024-03-01",
      ts_code: "300502.SZ",
      stock_name: "新易盛",
      industry: "光模块",
      start_date: "2024-02-01",
      end_date: "2024-03-01",
      forward_end_date: "2024-03-29",
      similarity: 92.4,
      shape_sim: 95.0,
      scale_sim: 88.0,
      volume_sim: 91.0,
      ma_sim: 90.0,
      window_path: [0, 5, 10],
      forward_path: [0, 2, 5, 8, 12, 14],
      return_5d: 8.5,
      return_10d: 14.2,
      return_20d: 21.0,
      max_drawdown_20d: -3.1,
      max_runup_20d: 24.5,
    },
  ],
};

function renderPage(initialEntry: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/timemachine" element={<TimeMachinePage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("AnalogCompareTab & StockKLineChart integration", () => {
  beforeEach(() => {
    mockedApi.mockReset();
    mockedApi.mockImplementation(async (path: string) => {
      if (path === "/api/timemachine/analog/scopes") {
        return {
          industries: ["光模块", "半导体"],
          concepts: ["CPO概念"],
          hot_concepts: ["AI算力"],
          watchlist_groups: ["核心主线"],
          local_stock_count: 120,
          local_bar_rows: 30000,
          max_trade_date: "2026-01-15",
        };
      }
      if (path === "/api/timemachine/analog/search") {
        return MOCK_ANALOG_RESPONSE;
      }
      if (path === "/api/timemachine/notes") {
        return { note_id: "note_1", title: "saved" };
      }
      if (path === "/api/timemachine/analog/explain") {
        return {
          agent_id: "livermore_trend",
          agent_name: "利弗莫尔",
          content: "放量突破有效，注意跌破 MA20 证伪。",
          prompt_tokens: 520,
          completion_tokens: 140,
          model: "deepseek-chat",
        };
      }
      return { total: 0, items: [] };
    });
  });

  it("auto-runs analog search from ?code= query param, bookmarks note, and calls AI only on click", async () => {
    renderPage("/timemachine?tab=analog&code=300308.SZ");

    await waitFor(() => {
      expect(screen.getByText(/中际旭创 \(300308\.SZ\)/)).toBeTruthy();
    });

    // KPIs, scope fallback note, and Top-K case list visible
    expect(screen.getByText("70.0%")).toBeTruthy();
    expect(screen.getAllByText("+6.40%").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/已自动回退至同行业扫描/)).toBeTruthy();
    expect(screen.getAllByText(/新易盛/).length).toBeGreaterThanOrEqual(1);

    // Zero LLM calls before clicking explain
    expect(mockedApi).not.toHaveBeenCalledWith("/api/timemachine/analog/explain", expect.anything());

    // Bookmark to review notes
    fireEvent.click(screen.getByText("收藏为复盘笔记"));
    await waitFor(() => {
      expect(mockedApi).toHaveBeenCalledWith(
        "/api/timemachine/notes",
        expect.objectContaining({ method: "POST" })
      );
    });

    // On-demand AI explain
    fireEvent.click(screen.getByRole("button", { name: "AI 拆解分身异同" }));
    await waitFor(() => {
      expect(screen.getByText(/放量突破有效/)).toBeTruthy();
    });
  });

  it("renders '找历史分身' button in StockKLineChart when onOpenTimeMachine is provided", () => {
    const onOpen = vi.fn();
    render(
      <StockKLineChart
        period="daily"
        onPeriodChange={vi.fn()}
        adjust="qfq"
        onAdjustChange={vi.fn()}
        bars={[]}
        intradayPoints={[]}
        onOpenTimeMachine={onOpen}
      />
    );
    const btn = screen.getByRole("button", { name: /找历史分身/ });
    fireEvent.click(btn);
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it("builds valid ECharts candlestick option with no null slots and distinct placeholder arrays", () => {
    const option = buildAnalogFanOption({
      queryBars: MOCK_ANALOG_RESPONSE.query_bars,
      matchWindowStartIdx: 0,
      fan: MOCK_ANALOG_RESPONSE.fan,
      cases: MOCK_ANALOG_RESPONSE.cases,
      horizon: 5,
      highlightedCaseId: MOCK_ANALOG_RESPONSE.cases[0].case_id,
      isLight: false,
    }) as {
      series: Array<{ type: string; data: unknown[] }>;
      tooltip: { formatter: (params: unknown) => string };
    };

    const candle = option.series.find((s) => s.type === "candlestick");
    expect(candle).toBeTruthy();
    expect(candle!.data.length).toBe(2 + 5);
    // Every candlestick item must be a distinct Array (never null; ECharts mutates arrays via unshift)
    const futureSlots = candle!.data.slice(2);
    for (const item of futureSlots) {
      expect(Array.isArray(item)).toBe(true);
      expect((item as unknown[]).length).toBe(4);
    }
    expect(futureSlots[0]).not.toBe(futureSlots[1]);

    const histTip = option.tooltip.formatter([{ dataIndex: 1, axisValueLabel: "2026-01-15" }]);
    expect(histTip).toContain("2026-01-15");
    expect(histTip).toContain("P50 中位");
    const futTip = option.tooltip.formatter([{ dataIndex: 4, axisValueLabel: "+3日" }]);
    expect(futTip).toContain("+3日");
    expect(futTip).toContain("新易盛");
  });

  it("shows loading state in AnalogFanChart while search is pending", () => {
    render(
      <AnalogFanChart
        queryBars={[]}
        matchWindowStartIdx={0}
        fan={{ steps: [], p25: [], p50: [], p75: [], min_vals: [], max_vals: [] }}
        cases={[]}
        horizon={10}
        highlightedCaseId={null}
        loading={true}
      />
    );
    expect(screen.getByText(/正在扫描本地历史 K 线/)).toBeTruthy();
    expect(screen.queryByText(/请选择标的并点击/)).toBeNull();
  });
});
