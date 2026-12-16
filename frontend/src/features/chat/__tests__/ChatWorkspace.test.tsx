import { render, screen, fireEvent } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, afterEach } from "vitest";
import { ChatPage } from "../ChatPage";
import { FloatingCopilot } from "../FloatingCopilot";
import { useUiStore } from "../../../shared/store/useUiStore";

describe("ChatPage & FloatingCopilot progressive disclosure", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    useUiStore.setState({
      copilotOpen: false,
      activeChatSessionId: null,
      activeStockCode: null,
      activeStockName: null,
    });
  });

  it("keeps session history clean of engineering jargon and hides debug drawer until clicked", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith("/api/chat/sessions?")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                session_id: "sess_1",
                title: "算力CPO 主线与中际旭创财报评估",
                agent_id: "master",
                compaction_anchor: "① 核心标的：300308.SZ",
                compacted_count: 4,
                last_prompt_tokens: 1800,
                last_cached_tokens: 1620,
                last_cache_hit_rate: 90.0,
                last_ttft_ms: 240,
                created_at: "2026-12-11T10:00:00Z",
                updated_at: "2026-12-11T10:15:00Z",
              },
            ],
          }),
          { status: 200 }
        );
      }
      if (url === "/api/chat/sessions/sess_1") {
        return new Response(
          JSON.stringify({
            session: {
              session_id: "sess_1",
              title: "算力CPO 主线与中际旭创财报评估",
              agent_id: "master",
              compaction_anchor: "① 核心标的：300308.SZ",
              compacted_count: 4,
              last_prompt_tokens: 1800,
              last_cached_tokens: 1620,
              last_cache_hit_rate: 90.0,
              last_ttft_ms: 240,
              created_at: "2026-12-11T10:00:00Z",
              updated_at: "2026-12-11T10:15:00Z",
            },
            messages: [
              { id: 1, session_id: "sess_1", role: "user", content: "分析中际旭创", tool_trace: [], is_compacted: false, created_at: "2026-12-11T10:00:00Z" },
              { id: 2, session_id: "sess_1", role: "assistant", content: "中际旭创营收高增，注意20日线支撑。", tool_trace: [], is_compacted: false, created_at: "2026-12-11T10:01:00Z" },
            ],
            diagnostics: {
              estimated_tokens: 4200,
              high_watermark: 24000,
              low_watermark: 8000,
              watermark_pct: 17.5,
              compacted_count: 4,
              compaction_anchor: "① 核心标的：300308.SZ",
              last_prompt_tokens: 1800,
              last_cached_tokens: 1620,
              last_cache_hit_rate: 90.0,
              last_ttft_ms: 240,
            },
          }),
          { status: 200 }
        );
      }
      return new Response("{}", { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <ChatPage />
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect((await screen.findAllByText("算力CPO 主线与中际旭创财报评估")).length).toBeGreaterThanOrEqual(1);
    // Review Focus #5: Zero raw Cache / Layer / Append-Only jargon visible on primary ChatPage
    expect(screen.queryByText(/Cache 90%/)).toBeNull();
    expect(screen.queryByText(/Layer 1/)).toBeNull();
    expect(screen.queryByText(/上下文水位/)).toBeNull();

    // Clicking on-demand Debug Details button reveals diagnostics drawer
    fireEvent.click(screen.getByRole("button", { name: /调试详情/ }));
    expect(await screen.findByText("会话调试详情")).toBeTruthy();
    expect(screen.getByText(/90%/)).toBeTruthy();
  });

  it("shows active stock context tag in FloatingCopilot when opened from stock research", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ items: [] }), { status: 200 })
    );
    useUiStore.setState({
      copilotOpen: true,
      activeStockCode: "300308.SZ",
      activeStockName: "中际旭创",
      pageTitle: "大盘概览",
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <FloatingCopilot />
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(await screen.findByText(/中际旭创/)).toBeTruthy();
    expect(screen.getByText(/300308\.SZ/)).toBeTruthy();
  });
});
