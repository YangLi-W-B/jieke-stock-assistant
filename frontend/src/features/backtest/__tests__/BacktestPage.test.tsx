import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { BacktestPage } from "../BacktestPage";
import { BacktestTradesTable } from "../BacktestTradesTable";

vi.mock("../../../shared/api/wsClient", () => ({
  wsClient: {
    subscribe: vi.fn(() => () => {}),
    cancel: vi.fn(),
  },
}));

vi.mock("../../../shared/api/client", () => ({
  apiRequest: vi.fn(async (path: string, init?: RequestInit) => {
    if (path === "/api/screener/strategies") {
      return {
        items: [
          {
            strategy_id: "preset_vol_breakout_20d",
            name: "放量突破 20 日新高",
            description: "经典突破",
            strategy_type: "condition",
            is_preset: true,
            condition_group: { logic: "AND", rules: [], groups: [] },
            python_code: "",
            sort_spec: { field: "change_pct", direction: "desc" },
            max_candidates: 30,
            live_only: false,
            live_only_reasons: [],
            version: 1,
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
          {
            strategy_id: "preset_ma_bull_pullback",
            name: "均线多头回踩企稳",
            description: "趋势回踩",
            strategy_type: "condition",
            is_preset: true,
            condition_group: { logic: "AND", rules: [], groups: [] },
            python_code: "",
            sort_spec: { field: "change_pct", direction: "desc" },
            max_candidates: 30,
            live_only: false,
            live_only_reasons: [],
            version: 1,
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
          {
            strategy_id: "preset_hot_concept_momentum",
            name: "热点概念动量",
            description: "仅实盘",
            strategy_type: "condition",
            is_preset: true,
            condition_group: { logic: "AND", rules: [], groups: [] },
            python_code: "",
            sort_spec: { field: "change_pct", direction: "desc" },
            max_candidates: 30,
            live_only: true,
            live_only_reasons: ["静态概念不支持回测"],
            version: 1,
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
        ],
      };
    }
    if (path === "/api/screener/fields") {
      return {
        fields: [],
        coverage: { daily_bars: { rows: 500, min_date: "2025-01-02", max_date: "2026-01-30" } },
      };
    }
    if (path.startsWith("/api/backtest/runs") && (!init || !init.method || init.method === "GET")) {
      return {
        items: [
          {
            run_id: "bt_demo_1",
            strategy_id: "preset_vol_breakout_20d",
            strategy_name: "放量突破 20 日新高",
            status: "COMPLETED",
            progress_pct: 100,
            progress_message: "回测完成",
            benchmark_is_synthetic: false,
            config: {
              strategy_id: "preset_vol_breakout_20d",
              start_date: "2025-01-02",
              end_date: "2026-01-30",
              initial_cash: 1000000,
              rebalance_freq: "EVERY_N_DAYS",
              holding_days: 5,
              max_positions: 5,
              position_sizing: "EQUAL",
              stop_loss_pct: 0.08,
              take_profit_pct: 0.2,
              trailing_stop_pct: null,
              market_timing_enabled: true,
              market_timing_ma: 20,
              market_timing_action: "EMPTY",
              benchmark_code: "000300.SH",
              commission_rate: 0.00025,
              min_commission: 5,
              stamp_duty_rate: 0.0005,
              transfer_fee_rate: 0.00001,
              slippage_bps: 5,
            },
            metrics: {
              total_return_pct: 24.6,
              annual_return_pct: 22.1,
              benchmark_return_pct: 8.4,
              excess_alpha_pct: 16.2,
              max_drawdown_pct: -9.8,
              max_drawdown_start: "2025-04-02",
              max_drawdown_end: "2025-04-18",
              sharpe_ratio: 1.72,
              calmar_ratio: 2.25,
              win_rate_pct: 58.3,
              profit_loss_ratio: 1.85,
              turnover_rate_pct: 145.0,
              total_trades: 24,
              rejected_buys: 2,
              deferred_sells: 1,
              final_equity: 1246000,
            },
            equity_curve: [
              { trade_date: "2025-01-02", equity: 1.0, benchmark: 1.0, drawdown_pct: 0, exposure_pct: 0 },
              { trade_date: "2026-01-30", equity: 1.246, benchmark: 1.084, drawdown_pct: -1.2, exposure_pct: 80 },
            ],
            monthly_returns: [{ year: 2025, month: 1, return_pct: 4.5 }],
            trades: [
              {
                trade_date: "2025-01-03",
                ts_code: "300308.SZ",
                name: "中际旭创",
                side: "BUY",
                price: 120.5,
                shares: 1600,
                amount: 192800,
                fee: 48.2,
                pnl_pct: null,
                reason: "信号买入",
              },
            ],
            error: "",
            created_at: "2026-02-01T08:00:00Z",
          },
          {
            run_id: "bt_demo_2",
            strategy_id: "preset_ma_bull_pullback",
            strategy_name: "均线多头回踩企稳",
            status: "COMPLETED",
            progress_pct: 100,
            progress_message: "回测完成",
            benchmark_is_synthetic: false,
            config: {
              strategy_id: "preset_ma_bull_pullback",
              start_date: "2025-01-02",
              end_date: "2026-01-30",
              initial_cash: 1000000,
              rebalance_freq: "WEEKLY",
              holding_days: 5,
              max_positions: 5,
              position_sizing: "EQUAL",
              stop_loss_pct: 0.08,
              take_profit_pct: 0.2,
              trailing_stop_pct: null,
              market_timing_enabled: false,
              market_timing_ma: 20,
              market_timing_action: "EMPTY",
              benchmark_code: "000300.SH",
              commission_rate: 0.00025,
              min_commission: 5,
              stamp_duty_rate: 0.0005,
              transfer_fee_rate: 0.00001,
              slippage_bps: 5,
            },
            metrics: {
              total_return_pct: 15.2,
              annual_return_pct: 14.0,
              benchmark_return_pct: 8.4,
              excess_alpha_pct: 6.8,
              max_drawdown_pct: -6.1,
              sharpe_ratio: 1.45,
              calmar_ratio: 2.3,
              win_rate_pct: 61.0,
              profit_loss_ratio: 1.6,
              turnover_rate_pct: 95.0,
              total_trades: 18,
              rejected_buys: 0,
              deferred_sells: 0,
              final_equity: 1152000,
            },
            equity_curve: [
              { trade_date: "2025-01-02", equity: 1.0, benchmark: 1.0, drawdown_pct: 0, exposure_pct: 0 },
              { trade_date: "2026-01-30", equity: 1.152, benchmark: 1.084, drawdown_pct: -0.5, exposure_pct: 60 },
            ],
            monthly_returns: [{ year: 2025, month: 1, return_pct: 3.1 }],
            trades: [],
            error: "",
            created_at: "2026-02-02T08:00:00Z",
          },
        ],
      };
    }
    return {};
  }),
  formatPct: (v?: number | null) => (v == null ? "--" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`),
}));

describe("BacktestPage", () => {
  it("renders completed backtest KPIs, trades, and marks live_only strategies unavailable", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <BacktestPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const matches = await screen.findAllByText("+24.60%");
    expect(matches.length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("中际旭创")).toBeTruthy();
    expect(screen.getByText(/涨停拒买 2/)).toBeTruthy();
    const liveOnlyOption = screen.getByRole("option", { name: /热点概念动量/ }) as HTMLOptionElement;
    expect(liveOnlyOption.disabled).toBe(true);

    // Select 2 completed runs for side-by-side comparison
    const checkboxes = screen.getAllByRole("checkbox", { name: /选择对比/ });
    fireEvent.click(checkboxes[0]);
    fireEvent.click(checkboxes[1]);
    fireEvent.click(screen.getByRole("button", { name: /对比已选/ }));
    expect(await screen.findByText("多回测绩效并排对比")).toBeTruthy();
    expect(screen.getAllByText("+15.20%").length).toBeGreaterThanOrEqual(2);
  });

  it("allows changing strategy dropdown even when opened with ?strategy_id= query param", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/backtest?strategy_id=preset_vol_breakout_20d"]}>
          <BacktestPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const select = (await screen.findByLabelText("绑定选股策略")) as HTMLSelectElement;
    await waitFor(() => expect(select.value).toBe("preset_vol_breakout_20d"));
    fireEvent.change(select, { target: { value: "preset_ma_bull_pullback" } });
    await waitFor(() => expect(select.value).toBe("preset_ma_bull_pullback"));
  });

  it("BacktestTradesTable paginates trades at 30 rows per page", () => {
    const trades = Array.from({ length: 45 }, (_, idx) => ({
      trade_date: `2026-01-${String((idx % 28) + 1).padStart(2, "0")}`,
      ts_code: `300${String(100 + idx)}.SZ`,
      name: `测试股${idx + 1}`,
      side: (idx % 2 === 0 ? "BUY" : "SELL") as "BUY" | "SELL",
      price: 100 + idx,
      shares: 1000,
      amount: (100 + idx) * 1000,
      fee: 10,
      pnl_pct: idx % 2 === 1 ? 5.0 : null,
      reason: "测试触发",
    }));

    render(<BacktestTradesTable trades={trades} />);
    expect(screen.getByText("第 1 / 2 页 · 共 45 笔")).toBeTruthy();
    expect(screen.getByText("测试股1")).toBeTruthy();
    expect(screen.queryByText("测试股31")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    expect(screen.getByText("第 2 / 2 页 · 共 45 笔")).toBeTruthy();
    expect(screen.getByText("测试股31")).toBeTruthy();
    expect(screen.queryByText("测试股1")).toBeNull();
  });
});
