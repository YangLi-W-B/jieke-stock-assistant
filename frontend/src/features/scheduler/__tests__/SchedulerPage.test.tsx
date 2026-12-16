import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { SchedulerPage } from "../SchedulerPage";

const mockApi = vi.fn(async (path: string, init?: RequestInit) => {
  if (path === "/api/scheduler/calendar-status") {
    return {
      current_time: "2026-10-01T08:50:00+08:00",
      today: "2026-10-01",
      is_trading_day: false,
      market_session: "CLOSED",
      next_trading_day: "2026-10-08",
      scheduler_running: true,
    };
  }
  if (path === "/api/scheduler/jobs") {
    return {
      items: [
        {
          job_id: "job_post_screener_scan",
          name: "收盘策略选股巡检",
          description: "收盘跑选股并沉淀每日快照",
          job_type: "SCREENER_SCAN",
          cron_expr: "30 15 * * 1-5",
          calendar_mode: "TRADING_DAY_ONLY",
          config: { strategy_id: "preset_vol_breakout_20d" },
          enabled: true,
          is_preset: true,
          max_retries: 1,
          next_run_at: "2026-10-08T15:30:00+08:00",
          last_run_at: null,
          last_status: null,
          last_summary: "",
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        },
      ],
    };
  }
  if (path.startsWith("/api/scheduler/runs")) return { items: [] };
  if (path.startsWith("/api/scheduler/screener-snapshots")) {
    return {
      items: [
        {
          snapshot_id: "snap_1",
          trade_date: "2026-09-30",
          strategy_id: "preset_vol_breakout_20d",
          strategy_name: "放量突破 20 日新高",
          candidate_count: 1,
          candidates: [{ ts_code: "300308.SZ", name: "中际旭创", close: 162.8, change_pct: 5.4 }],
          created_at: "2026-09-30T07:30:00Z",
        },
      ],
    };
  }
  if (path === "/api/workflows") return { items: [] };
  if (path === "/api/screener/strategies") return { items: [] };
  if (path === "/api/scheduler/jobs/job_post_screener_scan/run" && init?.method === "POST") {
    return { run_id: "srun_1", status: "COMPLETED", summary: "命中 1 只标的" };
  }
  return {};
});

vi.mock("../../../shared/api/client", () => ({
  apiRequest: (...args: unknown[]) => mockApi(...(args as [string, RequestInit?])),
  formatPct: (v?: number | null) => (v == null ? "--" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`),
}));

describe("SchedulerPage", () => {
  it("displays holiday trading-calendar status, triggers manual run, and views daily screener snapshots", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <SchedulerPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText(/休市日/)).toBeTruthy();
    expect(screen.getByText(/下个交易日 2026-10-08/)).toBeTruthy();
    expect(screen.getByText(/下次运行：2026-10-08 15:30/)).toBeTruthy();
    expect(screen.getByText("收盘策略选股巡检")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /立即执行/ }));
    await waitFor(() =>
      expect(mockApi).toHaveBeenCalledWith(
        "/api/scheduler/jobs/job_post_screener_scan/run",
        expect.objectContaining({ method: "POST" }),
      ),
    );

    fireEvent.click(screen.getByRole("button", { name: /每日选股巡检快照/ }));
    expect(await screen.findByText(/中际旭创/)).toBeTruthy();
  });
});
