import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi, beforeEach } from "vitest";
import { ReviewNotesTab } from "../ReviewNotesTab";
import { apiRequest } from "../../../shared/api/client";

vi.mock("../../../shared/ui/EChartBox", () => ({
  EChartBox: () => <div data-testid="mock-trend-chart" />,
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

function renderTab() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ReviewNotesTab />
    </QueryClientProvider>
  );
}

describe("ReviewNotesTab", () => {
  beforeEach(() => {
    mockedApi.mockReset();
    mockedApi.mockImplementation(async (path: string) => {
      if (path === "/api/timemachine/stats?blind_only=true") {
        return {
          blind_only: true,
          total_drills: 6,
          win_count: 4,
          win_rate: 66.7,
          recent_20_win_rate: 66.7,
          current_streak: 2,
          max_streak: 3,
          by_direction: [],
          by_horizon: [],
          setup_tag_stats: [
            { tag: "缩量回踩", sample_count: 4, win_count: 3, win_rate: 75.0, avg_return_pct: 6.8 },
            { tag: "高位放量", sample_count: 2, win_count: 0, win_rate: 0.0, avg_return_pct: -8.5 },
          ],
          accuracy_trend: [
            { index: 1, revealed_at: "2026-12-01T00:00:00Z", cumulative_win_rate: 100.0, is_correct: true },
          ],
        };
      }
      if (path === "/api/timemachine/stats?blind_only=false") {
        return {
          blind_only: false,
          total_drills: 10,
          win_count: 8,
          win_rate: 80.0,
          recent_20_win_rate: 80.0,
          current_streak: 4,
          max_streak: 4,
          by_direction: [],
          by_horizon: [],
          setup_tag_stats: [],
          accuracy_trend: [],
        };
      }
      if (path.startsWith("/api/timemachine/notes")) {
        return {
          total: 1,
          items: [
            {
              note_id: "note_1",
              note_type: "drill",
              drill_id: "d1",
              ts_code: "300308.SZ",
              stock_name: "中际旭创",
              trade_date: "2023-05-25",
              title: "盲测复盘 · 中际旭创 · 命中",
              content_md: "放量突破均线",
              tags: ["缩量回踩"],
              verdict: "BULLISH",
              horizon: 10,
              outcome_pct: 12.5,
              is_correct: true,
              snapshot: {},
              ai_summary: "节奏把握精准",
              created_at: "2026-12-17T00:00:00Z",
              updated_at: "2026-12-17T00:00:00Z",
            },
          ],
        };
      }
      return {};
    });
  });

  it("renders blind-only stats & tag leaderboard and switches to all drills on toggle", async () => {
    renderTab();

    await waitFor(() => {
      expect(screen.getAllByText("66.7%").length).toBeGreaterThanOrEqual(1);
    });
    expect(screen.getByText("缩量回踩")).toBeTruthy();
    expect(screen.getByText("高位放量")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "包含全部练习" }));
    await waitFor(() => {
      expect(screen.getAllByText("80.0%").length).toBeGreaterThanOrEqual(1);
    });
    expect(mockedApi).toHaveBeenCalledWith("/api/timemachine/stats?blind_only=false");
  });

  it("updates existing note, creates manual note, and triggers Markdown export", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue({
      ok: true,
      text: async () => "---\ntitle: test\n---\nbody",
    } as Response);
    const origCreateObjectURL = URL.createObjectURL;
    const origRevokeObjectURL = URL.revokeObjectURL;
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    URL.createObjectURL = vi.fn(() => "blob:mock");
    URL.revokeObjectURL = vi.fn();

    renderTab();

    await waitFor(() => {
      expect(screen.getByDisplayValue("盲测复盘 · 中际旭创 · 命中")).toBeTruthy();
    });

    // Save edit
    fireEvent.click(screen.getByRole("button", { name: /保存修改/ }));
    await waitFor(() => {
      expect(mockedApi).toHaveBeenCalledWith(
        "/api/timemachine/notes/note_1",
        expect.objectContaining({ method: "PUT" })
      );
    });

    // Export Markdown
    fireEvent.click(screen.getByRole("button", { name: /导出 Markdown/ }));
    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        expect.stringContaining("/api/timemachine/notes/export"),
        expect.anything()
      );
    });

    // Create manual note
    fireEvent.click(screen.getByRole("button", { name: /新建笔记/ }));
    fireEvent.change(screen.getByLabelText("新笔记标题"), { target: { value: "铁律总结" } });
    fireEvent.click(screen.getByRole("button", { name: "创建笔记" }));
    await waitFor(() => {
      expect(mockedApi).toHaveBeenCalledWith(
        "/api/timemachine/notes",
        expect.objectContaining({ method: "POST" })
      );
    });

    clickSpy.mockRestore();
    fetchSpy.mockRestore();
    URL.createObjectURL = origCreateObjectURL;
    URL.revokeObjectURL = origRevokeObjectURL;
  });
});
