import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi, beforeEach } from "vitest";
import { BlindDrillTab } from "../BlindDrillTab";
import { apiRequest } from "../../../shared/api/client";

vi.mock("../../../shared/ui/EChartBox", () => ({
  EChartBox: () => <div data-testid="mock-drill-chart" />,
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

const PENDING_DRILL = {
  drill_id: "drill_a9f2",
  status: "pending",
  mode: "classic",
  blind_mode: true,
  counts_for_stats: true,
  is_repeat: false,
  display_name: "盲测标的 #A9F2",
  ts_code: null,
  stock_name: null,
  industry: "",
  as_of_date: null,
  window_size: 20,
  price_scaled: true,
  bars: [
    { display_date: "T-1", trade_date: null, open: 96, high: 99, low: 95, close: 98, volume: 120000, change_pct: 2.0 },
    { display_date: "T0", trade_date: null, open: 98, high: 101, low: 97, close: 100, volume: 220000, change_pct: 2.04 },
  ],
  context: {
    market_breadth: {
      up_count: 3200,
      down_count: 1800,
      flat_count: 100,
      limit_up_est: 78,
      limit_down_est: 5,
      median_change_pct: 1.4,
      sample_stocks: 5100,
      low_coverage_note: "",
    },
    indices: [
      { index_code: "000001.SH", name: "上证指数", change_1d: 1.2, change_20d: 4.5, above_ma20: true, ma20_bias_pct: 2.1 },
    ],
    announcements: [
      {
        news_id: "ann_1",
        title: "【标的】【某年】半年度业绩预增公告",
        source: "巨潮资讯",
        display_date: "T-1",
        relative_day: "T-1",
        pin_trade_date: null,
        pin_display_date: "T-1",
        url: "",
      },
    ],
    announcements_status: "ok",
    lhb_records: [],
    financial_summary: null,
    local_news: [],
    campaign_card: {
      title: "政策催化后的放量反转临界点",
      body: "前期缩量筑底，今日放量突破阻力位。",
    },
  },
  future_bars: null,
  prediction: null,
  horizon: null,
  rationale: "",
  setup_tags: [],
  actual_returns: null,
  actual_return_pct: null,
  actual_direction: null,
  is_correct: null,
  max_drawdown_pct: null,
  max_runup_pct: null,
  analog_summary: null,
  revealed_scenario: null,
  note_id: null,
  ai_critique: "",
};

const REVEALED_DRILL = {
  ...PENDING_DRILL,
  status: "revealed",
  display_name: "东方财富 (300059.SZ)",
  ts_code: "300059.SZ",
  stock_name: "东方财富",
  as_of_date: "2024-09-25",
  price_scaled: false,
  future_bars: [
    { display_date: "2024-09-26", trade_date: "2024-09-26", open: 13.0, high: 14.5, low: 12.8, close: 14.2, volume: 500000, change_pct: 10.0 },
  ],
  prediction: "BULLISH",
  horizon: 10,
  rationale: "放量突破",
  setup_tags: ["放量突破"],
  actual_returns: { "5": 15.2, "10": 28.4, "20": 35.1 },
  actual_return_pct: 28.4,
  actual_direction: "BULLISH",
  is_correct: true,
  max_drawdown_pct: -2.1,
  max_runup_pct: 32.0,
  analog_summary: {
    available: true,
    horizon: 10,
    sample_count: 10,
    win_rate: 70.0,
    median_return: 8.2,
    consensus_direction: "BULLISH",
  },
  revealed_scenario: {
    title: "东方财富 · 9·24 政策反转行情启动窗口",
    body: "2024年9月下旬政策组合拳落地。",
  },
  note_id: "note_drill_1",
};

function renderTab() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <BlindDrillTab />
    </QueryClientProvider>
  );
}

describe("BlindDrillTab", () => {
  beforeEach(() => {
    mockedApi.mockReset();
    mockedApi.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/api/timemachine/drills/scenarios") {
        return {
          items: [
            {
              scenario_id: "classic_policy_reversal",
              blind_title: "政策催化后的放量反转临界点",
              difficulty: "easy",
              archetype_tags: ["政策反转"],
              blind_background: "前期缩量筑底。",
              completed: false,
            },
          ],
        };
      }
      if (path.startsWith("/api/timemachine/stats")) {
        return {
          blind_only: true,
          total_drills: 4,
          win_count: 3,
          win_rate: 75.0,
          recent_20_win_rate: 75.0,
          current_streak: 2,
          max_streak: 3,
          by_direction: [],
          by_horizon: [],
          setup_tag_stats: [],
          accuracy_trend: [],
        };
      }
      if (path === "/api/timemachine/drills/start") {
        const body = init?.body ? JSON.parse(String(init.body)) : {};
        if (body.mode === "custom") {
          return { ...PENDING_DRILL, mode: "custom", counts_for_stats: false };
        }
        return PENDING_DRILL;
      }
      if (path === "/api/timemachine/drills/drill_a9f2/reveal") {
        return REVEALED_DRILL;
      }
      if (path === "/api/timemachine/drills/drill_a9f2/explain") {
        return {
          agent_id: "livermore_trend",
          agent_name: "利弗莫尔",
          content: "关键点突破确认，逻辑与盘面共振。",
          prompt_tokens: 480,
          completion_tokens: 130,
          model: "deepseek-chat",
        };
      }
      return {};
    });
  });

  it("starts blind drill, updates horizon thresholds, reveals 3-way verdict, and runs AI coach only on click", async () => {
    renderTab();

    await waitFor(() => {
      expect(screen.getByText(/75\.0%/)).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: /开始新题/ }));

    await waitFor(() => {
      expect(screen.getByText("盲测标的 #A9F2")).toBeTruthy();
    });
    expect(screen.getByText(/【标的】【某年】半年度业绩预增公告/)).toBeTruthy();

    // Horizon switches button threshold labels: 5日 ±2%, 10日 ±3%, 20日 ±5%
    expect(screen.getByRole("button", { name: "看涨 ≥+3%" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "5 日" }));
    expect(screen.getByRole("button", { name: "看涨 ≥+2%" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "20 日" }));
    expect(screen.getByRole("button", { name: "看涨 ≥+5%" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "10 日" }));

    fireEvent.click(screen.getByRole("button", { name: "看涨 ≥+3%" }));
    fireEvent.click(screen.getByRole("button", { name: "放量突破" }));
    fireEvent.click(screen.getByRole("button", { name: "提交并揭晓走势" }));

    await waitFor(() => {
      expect(screen.getByText(/判断命中/)).toBeTruthy();
    });
    expect(screen.getAllByText(/东方财富 \(300059\.SZ\)/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/胜率 70%/)).toBeTruthy();
    expect(screen.getAllByText("+28.40%").length).toBeGreaterThanOrEqual(1);

    // Zero LLM explain calls until clicked
    expect(mockedApi).not.toHaveBeenCalledWith(
      "/api/timemachine/drills/drill_a9f2/explain",
      expect.anything()
    );

    fireEvent.click(screen.getByRole("button", { name: "AI 教练点评这题" }));
    await waitFor(() => {
      expect(screen.getByText(/关键点突破确认/)).toBeTruthy();
    });
  });

  it("displays '练习模式（不计入盲测胜率）' badge when counts_for_stats is false", async () => {
    renderTab();
    fireEvent.click(screen.getByRole("button", { name: "自选历史" }));
    fireEvent.click(screen.getByRole("button", { name: /开始新题/ }));

    await waitFor(() => {
      expect(screen.getByText(/练习模式（不计入盲测胜率）/)).toBeTruthy();
    });
  });

  it("renders announcement fallback status only once and hides empty index badges", async () => {
    mockedApi.mockImplementation(async (path: string) => {
      if (path === "/api/timemachine/drills/scenarios") return { items: [] };
      if (path.startsWith("/api/timemachine/stats")) {
        return {
          blind_only: true,
          total_drills: 0,
          win_count: 0,
          win_rate: 0,
          recent_20_win_rate: 0,
          current_streak: 0,
          max_streak: 0,
          by_direction: [],
          by_horizon: [],
          setup_tag_stats: [],
          accuracy_trend: [],
        };
      }
      if (path === "/api/timemachine/drills/start") {
        return {
          ...PENDING_DRILL,
          context: {
            ...PENDING_DRILL.context,
            indices: [
              { index_code: "000001.SH", name: "上证指数", change_1d: null, change_20d: null, above_ma20: null, ma20_bias_pct: null },
            ],
            announcements: [],
            announcements_status: "历史公告暂不可用，不影响 K 线与大盘复盘",
          },
        };
      }
      return {};
    });

    renderTab();
    fireEvent.click(screen.getByRole("button", { name: /开始新题/ }));

    await waitFor(() => {
      expect(screen.getByText("盲测标的 #A9F2")).toBeTruthy();
    });
    expect(screen.getAllByText("历史公告暂不可用，不影响 K 线与大盘复盘")).toHaveLength(1);
    expect(screen.queryByText(/上证指数: 20日 --/)).toBeNull();
  });
});
