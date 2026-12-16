import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ScreenerPage } from "../ScreenerPage";

vi.mock("../../../shared/api/client", () => ({
  apiRequest: vi.fn(async (path: string, init?: RequestInit) => {
    if (path === "/api/screener/fields") {
      return {
        fields: [
          {
            name: "change_pct",
            label: "当日涨跌幅",
            category: "momentum",
            value_type: "number",
            unit: "%",
            backtest_supported: true,
            required_table: "daily_bars",
            default_op: ">=",
            default_value: 2.0,
            choices: [],
          },
          {
            name: "concepts",
            label: "当前概念题材（快照）",
            category: "snapshot",
            value_type: "string",
            unit: "",
            backtest_supported: false,
            required_table: "stocks_static",
            live_only_reason: "静态概念快照仅支持实盘",
            default_op: "contains",
            default_value: "算力",
            choices: [],
          },
        ],
        coverage: { daily_bars: { rows: 100, min_date: "2025-01-02", max_date: "2026-01-30" } },
      };
    }
    if (path === "/api/screener/strategies") {
      return {
        items: [
          {
            strategy_id: "preset_vol_breakout_20d",
            name: "放量突破 20 日新高",
            description: "经典趋势突破",
            strategy_type: "condition",
            is_preset: true,
            condition_group: { logic: "AND", rules: [{ field: "change_pct", op: ">=", value: 2.0 }], groups: [] },
            python_code: "",
            sort_spec: { field: "change_pct", direction: "desc" },
            max_candidates: 50,
            live_only: false,
            live_only_reasons: [],
            version: 1,
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
          {
            strategy_id: "preset_hot_concept_momentum",
            name: "热点概念动量",
            description: "依赖实时概念标签",
            strategy_type: "condition",
            is_preset: true,
            condition_group: { logic: "AND", rules: [{ field: "concepts", op: "contains", value: "算力" }], groups: [] },
            python_code: "",
            sort_spec: { field: "change_pct", direction: "desc" },
            max_candidates: 50,
            live_only: true,
            live_only_reasons: ["静态概念快照仅支持实盘"],
            version: 1,
            created_at: "2026-01-01T00:00:00Z",
            updated_at: "2026-01-01T00:00:00Z",
          },
        ],
      };
    }
    if (path === "/api/screener/validate" && init?.method === "POST") {
      const body = JSON.parse(String(init.body || "{}"));
      const hasConcepts = JSON.stringify(body).includes("concepts");
      return {
        live_only: hasConcepts,
        live_only_reasons: hasConcepts ? ["静态概念快照仅支持实盘"] : [],
        required_tables: ["stocks", "daily_bars"],
        available_start_date: "2025-01-02",
        available_end_date: "2026-01-30",
        warnings: [],
        errors: [],
      };
    }
    if (path === "/api/screener/run" && init?.method === "POST") {
      return {
        strategy_id: "preset_vol_breakout_20d",
        strategy_name: "放量突破 20 日新高",
        as_of_date: "2026-01-30",
        elapsed_ms: 42,
        total_scanned: 19,
        coverage: {
          current_catalog_total: 5582,
          daily_bar_date: "2026-01-30",
          daily_bar_count: 19,
          historical_request: false,
          fields: { change_pct: 19 },
          dependencies_known: true,
          incomplete: true,
        },
        validation: {
          live_only: false,
          live_only_reasons: [],
          required_tables: ["daily_bars"],
          available_start_date: "2025-01-02",
          available_end_date: "2026-01-30",
          warnings: [],
          errors: [],
        },
        candidates: [
          {
            ts_code: "300308.SZ",
            name: "中际旭创",
            board: "CHINEXT",
            industry: "光模块",
            close: 162.8,
            change_pct: 6.4,
            score: 88.5,
            rank: 1,
            weight: 1.0,
            matched_reasons: ["当日涨跌幅 6.40% (>= 2%)"],
            metrics: { volume_ratio_5d: 2.3, return_20d: 18.4, rsi14: 61.2 },
          },
        ],
      };
    }
    return {};
  }),
  formatPct: (v?: number | null) => (v == null ? "--" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`),
}));

describe("ScreenerPage", () => {
  it("renders presets, enforces live_only backtest gate, and runs screening", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <ScreenerPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("放量突破 20 日新高")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /立即选股/ }));
    expect(await screen.findByText("中际旭创")).toBeTruthy();
    expect(screen.getByText(/有效日线 19 只.*当前名录 5,582 只/)).toBeTruthy();
    expect(screen.getByText("数据覆盖不足，结果仅代表已扫描范围。")).toBeTruthy();

    // Switching to live_only preset disables backtest CTA and shows reason
    fireEvent.click(screen.getByText("热点概念动量"));
    expect(await screen.findByText(/静态概念快照仅支持实盘/)).toBeTruthy();
    const btBtn = screen.getByRole("button", { name: /去回测/ });
    expect((btBtn as HTMLButtonElement).disabled).toBe(true);
  });
});
