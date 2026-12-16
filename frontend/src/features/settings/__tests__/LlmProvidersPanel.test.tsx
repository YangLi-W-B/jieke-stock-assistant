import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, it, expect, vi, afterEach } from "vitest";
import { LlmProvidersPanel } from "../LlmProvidersPanel";

describe("LlmProvidersPanel", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("displays masked API keys and renders TTFT latency on connectivity test", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/llm/providers") {
        return new Response(
          JSON.stringify({
            providers: [
              {
                provider_id: "deepseek-main",
                name: "DeepSeek 主力",
                protocol: "openai_compatible",
                base_url: "https://api.deepseek.com/v1",
                models: ["deepseek-chat", "deepseek-reasoner"],
                default_model: "deepseek-chat",
                supports_tools: true,
                supports_prompt_cache: true,
                context_window: 64000,
                enabled: true,
                priority: 1,
                has_api_key: true,
                api_key_masked: "sk-****4321",
              },
            ],
            routes: { master_chat: ["deepseek-main"] },
            scenes: [{ id: "master_chat", label: "主 Agent 长对话" }],
          }),
          { status: 200 }
        );
      }
      if (url.startsWith("/api/llm/audits")) {
        return new Response(JSON.stringify({ items: [] }), { status: 200 });
      }
      if (url === "/api/llm/providers/deepseek-main/test" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            provider_id: "deepseek-main",
            model: "deepseek-chat",
            ok: true,
            ttft_ms: 218,
            message: "连通正常（模型 deepseek-chat，首字 218 ms）",
          }),
          { status: 200 }
        );
      }
      return new Response("{}", { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <LlmProvidersPanel />
      </QueryClientProvider>
    );

    expect(await screen.findByText("DeepSeek 主力")).toBeTruthy();
    expect(screen.getByText(/sk-\*\*\*\*4321/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /测试连通/ }));
    expect(await screen.findByText(/218 ms/)).toBeTruthy();

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/llm/providers/deepseek-main/test",
        expect.objectContaining({ method: "POST" })
      );
    });
  });
});
