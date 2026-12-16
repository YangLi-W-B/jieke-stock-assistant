import { render, screen, fireEvent, waitFor, within, cleanup, act } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, it, expect, vi, afterEach } from "vitest";
import { ChatPage } from "../ChatPage";
import { FloatingCopilot } from "../FloatingCopilot";
import { wsClient } from "../../../shared/api/wsClient";
import { useUiStore } from "../../../shared/store/useUiStore";
import type { AgentProfile } from "../../../shared/types/domain";

function makePreset(
  agent_id: string,
  name: string,
  mention_key: string,
  category: AgentProfile["category"],
  style_tag: string,
  scene: string
): AgentProfile {
  return {
    agent_id,
    name,
    mention_key,
    description: name,
    is_preset: true,
    category,
    style_tag,
    scene,
    provider_id: null,
    model: null,
    role_prompt: "",
    rubric_prompt: "",
    tool_protocol_prompt: "",
    falsification_prompt: "",
    output_contract_prompt: "",
    tools: ["get_market_overview"],
    max_steps: 5,
    timeout_seconds: 120,
    temperature: 0.2,
  };
}

// All 10 backend presets ordered alphabetically by agent_id (matching sqlite.py:1067)
const MOCK_AGENTS: AgentProfile[] = [
  makePreset("chief_editor", "投研决策主编与风控官", "投研主编", "specialist", "综合裁决", "stock_deep_research"),
  makePreset("emotion_relay", "A 股超短·情绪龙头接力手", "龙头接力", "trading_style", "情绪接力", "stock_deep_research"),
  makePreset("fundamental_strategy", "业绩催化与排雷研究员", "基本面策略", "specialist", "催化排雷", "stock_deep_research"),
  makePreset("lhb_hot_money", "龙虎榜与筹码博弈分析师", "龙虎榜游资", "specialist", "筹码博弈", "stock_deep_research"),
  makePreset("livermore_trend", "利弗莫尔·关键点趋势手", "利弗莫尔", "trading_style", "关键点趋势", "stock_deep_research"),
  makePreset("market_sentiment", "大盘情绪周期分析师", "大盘情绪", "specialist", "情绪周期", "market_analysis"),
  makePreset("master", "投研总管主 Agent", "主Agent", "master", "总管统筹", "master_chat"),
  makePreset("sector_rotation", "主线板块与姐妹股分析师", "板块轮动", "specialist", "主线轮动", "market_analysis"),
  makePreset("stock_technical", "个股量价与关键点分析师", "个股技术", "specialist", "量价关键点", "stock_deep_research"),
  makePreset("vcp_momentum", "欧奈尔/米勒维尼·VCP 突破手", "VCP突破", "trading_style", "VCP突破", "stock_deep_research"),
];

function makeSession(agentId = "master", sessionId = "sess_1") {
  return {
    session_id: sessionId,
    title: "中际旭创主线研判",
    agent_id: agentId,
    compaction_anchor: "",
    compacted_count: 0,
    last_prompt_tokens: 0,
    last_cached_tokens: 0,
    last_cache_hit_rate: 0,
    last_ttft_ms: 0,
    created_at: "2026-12-15T09:30:00Z",
    updated_at: "2026-12-15T10:00:00Z",
  };
}

describe("ChatPage & FloatingCopilot quick style switching & multi-style panel", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    useUiStore.setState({
      copilotOpen: false,
      activeChatSessionId: null,
      activeStockCode: null,
      activeStockName: null,
    });
  });

  it("loads /api/agents, renders quick style pills + dynamic QUICK_MENTIONS, and patches session agent_id", async () => {
    let sessionAgentId = "master";
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/agents") {
        return new Response(JSON.stringify({ items: MOCK_AGENTS }), { status: 200 });
      }
      if (url.startsWith("/api/chat/sessions?")) {
        return new Response(JSON.stringify({ items: [makeSession(sessionAgentId)] }), { status: 200 });
      }
      if (url === "/api/chat/sessions/sess_1" && (!init?.method || init.method === "GET")) {
        return new Response(
          JSON.stringify({
            session: makeSession(sessionAgentId),
            messages: [],
            diagnostics: {
              estimated_tokens: 100,
              high_watermark: 24000,
              low_watermark: 8000,
              watermark_pct: 1,
              compacted_count: 0,
              compaction_anchor: "",
              last_prompt_tokens: 0,
              last_cached_tokens: 0,
              last_cache_hit_rate: 0,
              last_ttft_ms: 0,
            },
          }),
          { status: 200 }
        );
      }
      if (url === "/api/chat/sessions/sess_1" && init?.method === "PATCH") {
        const body = JSON.parse(String(init.body || "{}"));
        if (body.agent_id) sessionAgentId = body.agent_id;
        return new Response(JSON.stringify(makeSession(sessionAgentId)), { status: 200 });
      }
      return new Response("{}", { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <ChatPage />
        </MemoryRouter>
      </QueryClientProvider>
    );

    // 1) Style switcher pills rendered in canonical order & initial session settled
    expect((await screen.findAllByText("中际旭创主线研判")).length).toBeGreaterThanOrEqual(1);
    const switcher = await screen.findByRole("group", { name: "对话风格切换" });
    const pillButtons = within(switcher).getAllByRole("button");
    expect(pillButtons.map((b) => b.textContent)).toEqual(["主总管", "利弗莫尔", "VCP突破", "龙头接力"]);
    const livermorePill = within(switcher).getByRole("button", { name: "利弗莫尔" });

    // 2) Dynamic QUICK_MENTIONS covers all 9 non-master presets including @个股技术
    expect(screen.getByRole("button", { name: "@利弗莫尔" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "@VCP突破" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "@龙头接力" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "@大盘情绪" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "@板块轮动" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "@龙虎榜游资" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "@个股技术" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "@基本面策略" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "@投研主编" })).toBeTruthy();

    // 3) Clicking 利弗莫尔 calls PATCH /api/chat/sessions/sess_1 with { agent_id: "livermore_trend" }
    fireEvent.click(livermorePill);
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/chat/sessions/sess_1",
        expect.objectContaining({
          method: "PATCH",
          body: JSON.stringify({ agent_id: "livermore_trend" }),
        })
      );
    });
    expect(livermorePill.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByText("利弗莫尔·关键点趋势手 就绪")).toBeTruthy();

    // 4) Selecting a remaining agent via <select> also patches session agent_id
    const moreSelect = within(switcher).getByRole("combobox", { name: /更多风格/ });
    fireEvent.change(moreSelect, { target: { value: "market_sentiment" } });
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/chat/sessions/sess_1",
        expect.objectContaining({
          method: "PATCH",
          body: JSON.stringify({ agent_id: "market_sentiment" }),
        })
      );
    });
    await waitFor(() => {
      expect(moreSelect).toHaveProperty("value", "market_sentiment");
    });
  });

  it("opens MultiStylePanelModal bound to activeChatSessionId & activeStockCode and invalidates session queries on completion", async () => {
    vi.spyOn(wsClient, "subscribe").mockReturnValue(() => {});
    useUiStore.setState({
      activeChatSessionId: "sess_1",
      activeStockCode: "300308.SZ",
      activeStockName: "中际旭创",
    });

    let detailFetchCount = 0;
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/agents") {
        return new Response(JSON.stringify({ items: MOCK_AGENTS }), { status: 200 });
      }
      if (url.startsWith("/api/chat/sessions?")) {
        return new Response(JSON.stringify({ items: [makeSession("master")] }), { status: 200 });
      }
      if (url === "/api/chat/sessions/sess_1") {
        detailFetchCount += 1;
        return new Response(
          JSON.stringify({
            session: makeSession("master"),
            messages: [],
            diagnostics: {
              estimated_tokens: 100,
              high_watermark: 24000,
              low_watermark: 8000,
              watermark_pct: 1,
              compacted_count: 0,
              compaction_anchor: "",
              last_prompt_tokens: 0,
              last_cached_tokens: 0,
              last_cache_hit_rate: 0,
              last_ttft_ms: 0,
            },
          }),
          { status: 200 }
        );
      }
      if (url === "/api/ai/panel-analysis" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            run_id: "run_panel_1",
            status: "completed",
            target_type: "stock",
            ts_code: "300308.SZ",
            stock_name: "中际旭创",
            snapshot_trace: [],
            snapshot_latency_ms: 20,
            members: [],
            verdict: {
              agent_id: "chief_editor",
              agent_name: "投研决策主编与风控官",
              status: "completed",
              output: "综合裁决：轻仓试错",
              usage: { prompt_tokens: 100, cached_tokens: 50, completion_tokens: 20, cache_hit_rate: 50, ttft_ms: 100 },
              latency_ms: 200,
              error: "",
            },
            total_usage: { prompt_tokens: 100, cached_tokens: 50, completion_tokens: 20, cache_hit_rate: 50, total_latency_ms: 220 },
          }),
          { status: 200 }
        );
      }
      return new Response("{}", { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <ChatPage />
        </MemoryRouter>
      </QueryClientProvider>
    );

    const panelBtn = await screen.findByRole("button", { name: /多风格会诊/ });
    const countBeforeOpen = detailFetchCount;
    fireEvent.click(panelBtn);

    const dialog = await screen.findByRole("dialog", { name: "多风格并行会诊" });
    const codeInput = within(dialog).getByLabelText("会诊股票代码") as HTMLInputElement;
    expect(codeInput.value).toBe("300308.SZ");

    fireEvent.click(within(dialog).getByRole("button", { name: /开始多风格会诊/ }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/ai/panel-analysis",
        expect.objectContaining({
          method: "POST",
          body: expect.stringContaining('"session_id":"sess_1"'),
        })
      );
    });
    const panelCall = fetchMock.mock.calls.find(([u]) => String(u) === "/api/ai/panel-analysis");
    const panelBody = JSON.parse(String((panelCall?.[1] as RequestInit)?.body || "{}"));
    expect(panelBody.ts_code).toBe("300308.SZ");
    expect(panelBody.session_id).toBe("sess_1");

    await waitFor(() => {
      expect(detailFetchCount).toBeGreaterThan(countBeforeOpen);
    });
  });

  it("passes selected agent_id when auto-creating a new session if no session is active yet", async () => {
    vi.spyOn(wsClient, "subscribe").mockReturnValue(() => {});
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/agents") {
        return new Response(JSON.stringify({ items: MOCK_AGENTS }), { status: 200 });
      }
      if (url.startsWith("/api/chat/sessions?")) {
        return new Response(JSON.stringify({ items: [] }), { status: 200 });
      }
      if (url === "/api/chat/sessions" && init?.method === "POST") {
        return new Response(JSON.stringify(makeSession("livermore_trend", "sess_new")), { status: 200 });
      }
      if (url === "/api/chat/sessions/sess_new" && (!init?.method || init.method === "GET")) {
        return new Response(
          JSON.stringify({
            session: makeSession("livermore_trend", "sess_new"),
            messages: [],
            diagnostics: {
              estimated_tokens: 0,
              high_watermark: 24000,
              low_watermark: 8000,
              watermark_pct: 0,
              compacted_count: 0,
              compaction_anchor: "",
              last_prompt_tokens: 0,
              last_cached_tokens: 0,
              last_cache_hit_rate: 0,
              last_ttft_ms: 0,
            },
          }),
          { status: 200 }
        );
      }
      if (url === "/api/chat/sessions/sess_new/messages" && init?.method === "POST") {
        return new Response(JSON.stringify({ status: "completed" }), { status: 200 });
      }
      return new Response("{}", { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <ChatPage />
        </MemoryRouter>
      </QueryClientProvider>
    );

    const switcher = await screen.findByRole("group", { name: "对话风格切换" });
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringMatching(/^\/api\/chat\/sessions\?/),
        expect.anything()
      );
    });
    fireEvent.click(within(switcher).getByRole("button", { name: "利弗莫尔" }));

    const textarea = screen.getByPlaceholderText(/输入投研问题/);
    fireEvent.change(textarea, { target: { value: "看看中际旭创关键点" } });
    fireEvent.click(screen.getByRole("button", { name: /发送/ }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/chat/sessions",
        expect.objectContaining({
          method: "POST",
          body: expect.stringContaining('"agent_id":"livermore_trend"'),
        })
      );
    });
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/chat/sessions/sess_new/messages",
        expect.objectContaining({ method: "POST" })
      );
    });
    await waitFor(() => {
      expect((screen.getByPlaceholderText(/输入投研问题/) as HTMLTextAreaElement).value).toBe("");
    });
  });

  it("FloatingCopilot renders compact style select and 会诊 button opening MultiStylePanelModal", async () => {
    vi.spyOn(wsClient, "subscribe").mockReturnValue(() => {});
    useUiStore.setState({
      copilotOpen: true,
      activeChatSessionId: "sess_1",
      activeStockCode: "300308.SZ",
      activeStockName: "中际旭创",
      pageTitle: "个股研究",
    });

    let sessionAgentId = "master";
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/agents") {
        return new Response(JSON.stringify({ items: MOCK_AGENTS }), { status: 200 });
      }
      if (url.startsWith("/api/chat/sessions?")) {
        return new Response(JSON.stringify({ items: [makeSession(sessionAgentId)] }), { status: 200 });
      }
      if (url === "/api/chat/sessions/sess_1" && (!init?.method || init.method === "GET")) {
        return new Response(
          JSON.stringify({ session: makeSession(sessionAgentId), messages: [] }),
          { status: 200 }
        );
      }
      if (url === "/api/chat/sessions/sess_1" && init?.method === "PATCH") {
        const body = JSON.parse(String(init.body || "{}"));
        if (body.agent_id) sessionAgentId = body.agent_id;
        return new Response(JSON.stringify(makeSession(sessionAgentId)), { status: 200 });
      }
      if (url === "/api/chat/sessions/sess_1/messages" && init?.method === "POST") {
        return new Response(JSON.stringify({ status: "completed" }), { status: 200 });
      }
      return new Response("{}", { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <FloatingCopilot />
        </MemoryRouter>
      </QueryClientProvider>
    );

    const styleSelect = await screen.findByRole("combobox", { name: /切换对话风格/ });
    await screen.findByText("中际旭创主线研判");
    fireEvent.change(styleSelect, { target: { value: "livermore_trend" } });

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/chat/sessions/sess_1",
        expect.objectContaining({
          method: "PATCH",
          body: JSON.stringify({ agent_id: "livermore_trend" }),
        })
      );
    });
    await waitFor(() => {
      expect((styleSelect as HTMLSelectElement).value).toBe("livermore_trend");
    });

    const copilotInput = screen.getByPlaceholderText(/追问当前标的/);
    fireEvent.change(copilotInput, { target: { value: "当前能买吗" } });
    fireEvent.submit(copilotInput.closest("form")!);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/chat/sessions/sess_1/messages",
        expect.objectContaining({
          method: "POST",
          body: expect.stringContaining('"agent_id":"livermore_trend"'),
        })
      );
    });
    await waitFor(() => {
      expect((screen.getByPlaceholderText(/追问当前标的/) as HTMLTextAreaElement).value).toBe("");
    });

    fireEvent.click(screen.getByRole("button", { name: "会诊" }));
    const dialog = await screen.findByRole("dialog", { name: "多风格并行会诊" });
    const codeInput = within(dialog).getByLabelText("会诊股票代码") as HTMLInputElement;
    expect(codeInput.value).toBe("300308.SZ");
  });

  it("handles rapid A -> B style switch + immediate send without stale response clobbering B", async () => {
    vi.spyOn(wsClient, "subscribe").mockReturnValue(() => {});
    let sessionAgentId = "master";
    let resolvePatchA!: (res: Response) => void;
    let resolvePatchB!: (res: Response) => void;

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/agents") {
        return new Response(JSON.stringify({ items: MOCK_AGENTS }), { status: 200 });
      }
      if (url.startsWith("/api/chat/sessions?")) {
        return new Response(JSON.stringify({ items: [makeSession(sessionAgentId)] }), { status: 200 });
      }
      if (url === "/api/chat/sessions/sess_1" && (!init?.method || init.method === "GET")) {
        return new Response(
          JSON.stringify({
            session: makeSession(sessionAgentId),
            messages: [],
            diagnostics: {
              estimated_tokens: 0,
              high_watermark: 24000,
              low_watermark: 8000,
              watermark_pct: 0,
              compacted_count: 0,
              compaction_anchor: "",
              last_prompt_tokens: 0,
              last_cached_tokens: 0,
              last_cache_hit_rate: 0,
              last_ttft_ms: 0,
            },
          }),
          { status: 200 }
        );
      }
      if (url === "/api/chat/sessions/sess_1" && init?.method === "PATCH") {
        const body = JSON.parse(String(init.body || "{}"));
        if (body.agent_id === "livermore_trend") {
          return new Promise<Response>((resolve) => {
            resolvePatchA = resolve;
          });
        }
        if (body.agent_id === "vcp_momentum") {
          return new Promise<Response>((resolve) => {
            resolvePatchB = resolve;
          });
        }
      }
      if (url === "/api/chat/sessions/sess_1/messages" && init?.method === "POST") {
        return new Response(JSON.stringify({ status: "completed" }), { status: 200 });
      }
      return new Response("{}", { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <ChatPage />
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect((await screen.findAllByText("中际旭创主线研判")).length).toBeGreaterThanOrEqual(1);
    const switcher = await screen.findByRole("group", { name: "对话风格切换" });
    const livermorePill = within(switcher).getByRole("button", { name: "利弗莫尔" });
    const vcpPill = within(switcher).getByRole("button", { name: "VCP突破" });

    // Rapid A -> B clicks before either PATCH resolves
    fireEvent.click(livermorePill);
    await waitFor(() => {
      expect(typeof resolvePatchA).toBe("function");
    });

    fireEvent.click(vcpPill);
    await waitFor(() => {
      expect(typeof resolvePatchB).toBe("function");
    });
    expect(vcpPill.getAttribute("aria-pressed")).toBe("true");

    // Immediate send while PATCH is still in-flight must carry B ("vcp_momentum")
    const textarea = screen.getByPlaceholderText(/输入投研问题/);
    fireEvent.change(textarea, { target: { value: "检查 VCP 收缩突破" } });
    fireEvent.click(screen.getByRole("button", { name: /发送/ }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/chat/sessions/sess_1/messages",
        expect.objectContaining({
          method: "POST",
          body: expect.stringContaining('"agent_id":"vcp_momentum"'),
        })
      );
    });

    // Resolve B first, then stale A out-of-order: B must remain active
    await act(async () => {
      sessionAgentId = "vcp_momentum";
      resolvePatchB(new Response(JSON.stringify(makeSession("vcp_momentum")), { status: 200 }));
    });
    await act(async () => {
      resolvePatchA(new Response(JSON.stringify(makeSession("livermore_trend")), { status: 200 }));
    });

    expect(vcpPill.getAttribute("aria-pressed")).toBe("true");
    expect(livermorePill.getAttribute("aria-pressed")).toBe("false");
  });

  it("does not overwrite newly selected session style when an older session PATCH rejects", async () => {
    vi.spyOn(wsClient, "subscribe").mockReturnValue(() => {});
    let rejectPatchSess1!: (reason?: unknown) => void;

    const sess1 = { ...makeSession("master", "sess_1"), title: "会话一" };
    const sess2 = { ...makeSession("emotion_relay", "sess_2"), title: "会话二" };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/agents") {
        return new Response(JSON.stringify({ items: MOCK_AGENTS }), { status: 200 });
      }
      if (url.startsWith("/api/chat/sessions?")) {
        return new Response(JSON.stringify({ items: [sess1, sess2] }), { status: 200 });
      }
      if (url === "/api/chat/sessions/sess_1" && (!init?.method || init.method === "GET")) {
        return new Response(
          JSON.stringify({
            session: sess1,
            messages: [],
            diagnostics: {
              estimated_tokens: 0,
              high_watermark: 24000,
              low_watermark: 8000,
              watermark_pct: 0,
              compacted_count: 0,
              compaction_anchor: "",
              last_prompt_tokens: 0,
              last_cached_tokens: 0,
              last_cache_hit_rate: 0,
              last_ttft_ms: 0,
            },
          }),
          { status: 200 }
        );
      }
      if (url === "/api/chat/sessions/sess_2" && (!init?.method || init.method === "GET")) {
        return new Response(
          JSON.stringify({
            session: sess2,
            messages: [],
            diagnostics: {
              estimated_tokens: 0,
              high_watermark: 24000,
              low_watermark: 8000,
              watermark_pct: 0,
              compacted_count: 0,
              compaction_anchor: "",
              last_prompt_tokens: 0,
              last_cached_tokens: 0,
              last_cache_hit_rate: 0,
              last_ttft_ms: 0,
            },
          }),
          { status: 200 }
        );
      }
      if (url === "/api/chat/sessions/sess_1" && init?.method === "PATCH") {
        return new Promise<Response>((_resolve, reject) => {
          rejectPatchSess1 = reject;
        });
      }
      return new Response("{}", { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <ChatPage />
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect((await screen.findAllByText("会话一")).length).toBeGreaterThanOrEqual(1);
    const switcher = await screen.findByRole("group", { name: "对话风格切换" });
    fireEvent.click(within(switcher).getByRole("button", { name: "利弗莫尔" }));

    await waitFor(() => {
      expect(typeof rejectPatchSess1).toBe("function");
    });

    // User switches to sess_2 (emotion_relay) before sess_1 PATCH rejects
    fireEvent.click(screen.getByText("会话二"));
    const relayPill = within(switcher).getByRole("button", { name: "龙头接力" });
    await waitFor(() => {
      expect(relayPill.getAttribute("aria-pressed")).toBe("true");
    });

    // Now reject sess_1's stale PATCH: sess_2 must keep 龙头接力 active
    await act(async () => {
      rejectPatchSess1(new Error("API 500"));
    });

    expect(relayPill.getAttribute("aria-pressed")).toBe("true");
    expect(within(switcher).getByRole("button", { name: "主总管" }).getAttribute("aria-pressed")).toBe("false");
  });
});
