import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, it, expect, vi, afterEach } from "vitest";
import { AnomalyFeedCard } from "../AnomalyFeedCard";

describe("AnomalyFeedCard", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders anomaly alerts and triggers one-click AI attribution", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.startsWith("/api/anomalies?")) {
        return new Response(
          JSON.stringify({
            scope: "ALL",
            items: [
              {
                event_id: "anom_01",
                ts_code: "300308.SZ",
                name: "中际旭创",
                triggered_at: "2026-12-11T10:15:00+08:00",
                rule_id: "builtin_5min_surge",
                rule_type: "5min_surge",
                severity: "HIGH",
                summary: "中际旭创（300308.SZ）5分钟急拉 +3.85%，现价 166.00",
                metrics: { delta_5m_pct: 3.85 },
                ai_attribution: null,
              },
            ],
          }),
          { status: 200 }
        );
      }
      if (url === "/api/anomalies/rules") {
        return new Response(JSON.stringify({ items: [] }), { status: 200 });
      }
      if (url === "/api/ai/anomaly-attribution/anom_01" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            event_id: "anom_01",
            run_id: "run_1",
            attribution: "算力CPO主线情绪共振叠加海外光模块订单预期催化，需防范追高回落风险。",
            tool_trace: [],
          }),
          { status: 200 }
        );
      }
      return new Response("{}", { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <AnomalyFeedCard />
      </QueryClientProvider>
    );

    expect(await screen.findByText(/5分钟急拉/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /AI 归因/ }));

    expect(await screen.findByText(/算力CPO主线情绪共振/)).toBeTruthy();
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/ai/anomaly-attribution/anom_01",
        expect.objectContaining({ method: "POST" })
      );
    });
  });
});
