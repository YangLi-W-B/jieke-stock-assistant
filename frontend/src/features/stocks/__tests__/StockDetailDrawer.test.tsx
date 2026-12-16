import { render, screen, fireEvent, waitFor, cleanup, act } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, it, expect, vi, afterEach } from "vitest";
import { StockFinancialTab } from "../StockFinancialTab";
import { StockNewsTab } from "../StockNewsTab";
import { StockDetailDrawer } from "../StockDetailDrawer";
import { wsClient } from "../../../shared/api/wsClient";
import { useUiStore } from "../../../shared/store/useUiStore";
import type { AgentProfile } from "../../../shared/types/domain";

const MOCK_AGENTS: AgentProfile[] = [
  {
    agent_id: "master",
    name: "投研总管主 Agent",
    mention_key: "主Agent",
    description: "总管",
    is_preset: true,
    category: "master",
    style_tag: "总管统筹",
    scene: "master_chat",
    provider_id: null,
    model: null,
    role_prompt: "",
    rubric_prompt: "",
    tool_protocol_prompt: "",
    falsification_prompt: "",
    output_contract_prompt: "",
    tools: [],
    max_steps: 6,
    timeout_seconds: 120,
    temperature: 0.2,
  },
  {
    agent_id: "livermore_trend",
    name: "利弗莫尔·关键点趋势手",
    mention_key: "利弗莫尔",
    description: "关键点趋势",
    is_preset: true,
    category: "trading_style",
    style_tag: "关键点趋势",
    scene: "stock_deep_research",
    provider_id: null,
    model: null,
    role_prompt: "",
    rubric_prompt: "",
    tool_protocol_prompt: "",
    falsification_prompt: "",
    output_contract_prompt: "",
    tools: [],
    max_steps: 5,
    timeout_seconds: 120,
    temperature: 0.2,
  },
  {
    agent_id: "vcp_momentum",
    name: "欧奈尔/米勒维尼·VCP 突破手",
    mention_key: "VCP突破",
    description: "VCP 突破",
    is_preset: true,
    category: "trading_style",
    style_tag: "VCP突破",
    scene: "stock_deep_research",
    provider_id: null,
    model: null,
    role_prompt: "",
    rubric_prompt: "",
    tool_protocol_prompt: "",
    falsification_prompt: "",
    output_contract_prompt: "",
    tools: [],
    max_steps: 5,
    timeout_seconds: 120,
    temperature: 0.2,
  },
  {
    agent_id: "emotion_relay",
    name: "A 股超短·情绪龙头接力手",
    mention_key: "龙头接力",
    description: "情绪接力",
    is_preset: true,
    category: "trading_style",
    style_tag: "情绪接力",
    scene: "stock_deep_research",
    provider_id: null,
    model: null,
    role_prompt: "",
    rubric_prompt: "",
    tool_protocol_prompt: "",
    falsification_prompt: "",
    output_contract_prompt: "",
    tools: [],
    max_steps: 5,
    timeout_seconds: 120,
    temperature: 0.2,
  },
];

describe("Stock Research Workbench tabs & drawer lifecycle", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    useUiStore.setState({ stockDrawerOpen: false, activeStockCode: null, stockSubTab: "financial" });
  });

  it("renders quarterly revenue segments and filters news by type", () => {
    render(
      <StockFinancialTab
        report={{
          ts_code: "300308.SZ",
          report_period: "2026Q3",
          revenue: 189.4e8,
          revenue_yoy: 114.2,
          net_profit: 39.8e8,
          net_profit_yoy: 168.5,
          gross_margin: 33.8,
          net_margin: 21.4,
          roe: 22.6,
          debt_ratio: 29.4,
          quarters: [{ period: "2026Q3", revenue: 67.5e8, net_profit: 14.0e8, revenue_yoy: 118 }],
          revenue_segments: [{ name: "800G/1.6T光模块", share_pct: 68, revenue: 128.8e8, gross_margin: 38.2 }],
        }}
      />
    );
    expect(screen.getByText("800G/1.6T光模块")).toBeTruthy();
    expect(screen.getByText("2026Q3")).toBeTruthy();

    render(
      <StockNewsTab
        items={[
          {
            news_id: "1",
            news_type: "FLASH",
            source: "财联社",
            published_at: "2026-12-10T14:12:00+08:00",
            title: "快讯标题",
            content: "c1",
            related_codes: ["300308.SZ"],
            related_sectors: [],
            sentiment_hint: "BULL",
          },
          {
            news_id: "2",
            news_type: "NOTICE",
            source: "巨潮",
            published_at: "2026-12-09T19:00:00+08:00",
            title: "公告标题",
            content: "c2",
            related_codes: ["300308.SZ"],
            related_sectors: [],
            sentiment_hint: "NEUTRAL",
          },
        ]}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "公告" }));
    expect(screen.getByText("公告标题")).toBeTruthy();
    expect(screen.queryByText("快讯标题")).toBeNull();
  });

  it("subscribes to market.quotes on open and unsubscribes on close", () => {
    const unsubSpy = vi.fn();
    const subSpy = vi.spyOn(wsClient, "subscribe").mockReturnValue(unsubSpy);
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({}), { status: 200 }));

    useUiStore.getState().openStockDrawer("300308.SZ", "financial");
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { unmount } = render(
      <QueryClientProvider client={qc}>
        <StockDetailDrawer />
      </QueryClientProvider>
    );

    expect(subSpy).toHaveBeenCalledWith("market.quotes", expect.any(Function), ["300308.SZ"]);
    unmount();
    expect(unsubSpy).toHaveBeenCalledTimes(1);
  });

  it("renders classic style quick buttons & multi-style panel in AI tab, posts agent_id, and resets panel on stock change", async () => {
    vi.spyOn(wsClient, "subscribe").mockReturnValue(() => {});
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/agents") {
        return new Response(JSON.stringify({ items: MOCK_AGENTS }), { status: 200 });
      }
      if (url === "/api/stocks/300308.SZ/detail") {
        return new Response(
          JSON.stringify({
            ts_code: "300308.SZ",
            stock: {
              ts_code: "300308.SZ",
              symbol: "300308",
              name: "中际旭创",
              exchange: "SZ",
              board: "CHINEXT",
              industry: "通信设备",
              concepts: [],
              is_st: false,
            },
            quote: null,
            provider_id: "mock",
          }),
          { status: 200 }
        );
      }
      if (url === "/api/stocks/600519.SH/detail") {
        return new Response(
          JSON.stringify({
            ts_code: "600519.SH",
            stock: {
              ts_code: "600519.SH",
              symbol: "600519",
              name: "贵州茅台",
              exchange: "SH",
              board: "MAIN",
              industry: "白酒",
              concepts: [],
              is_st: false,
            },
            quote: null,
            provider_id: "mock",
          }),
          { status: 200 }
        );
      }
      if (url === "/api/ai/stock-report/300308.SZ" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            run_id: "run_stk_1",
            agent_id: "livermore_trend",
            status: "completed",
            output: "### 利弗莫尔研判\n站上关键枢轴位。",
            tool_trace: [
              { tool_name: "get_stock_short_term_snapshot", latency_ms: 48, is_degraded: false, summary_line: "全景快照完成" },
            ],
            truncated: true,
          }),
          { status: 200 }
        );
      }
      return new Response("{}", { status: 200 });
    });

    useUiStore.getState().openStockDrawer("300308.SZ", "ai");
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
    render(
      <QueryClientProvider client={qc}>
        <StockDetailDrawer />
      </QueryClientProvider>
    );

    // 1) Displays quick style buttons and 多风格并行会诊 (wait for /api/agents & initial queries to settle)
    expect(await screen.findByText("中际旭创")).toBeTruthy();
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith("/api/agents", expect.anything());
    });
    const livermoreBtn = await screen.findByRole("button", { name: "利弗莫尔" });
    expect(screen.getByRole("button", { name: "VCP突破" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "龙头接力" })).toBeTruthy();
    const panelToggleBtn = screen.getByRole("button", { name: /多风格并行会诊/ });
    expect(panelToggleBtn).toBeTruthy();

    // 2) Clicking 利弗莫尔 posts { mode: "full", agent_id: "livermore_trend", run_id } to /api/ai/stock-report/300308.SZ
    fireEvent.click(livermoreBtn);
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/ai/stock-report/300308.SZ",
        expect.objectContaining({
          method: "POST",
          body: expect.stringContaining('"agent_id":"livermore_trend"'),
        })
      );
    });
    const reportCall = fetchMock.mock.calls.find(([u]) => String(u) === "/api/ai/stock-report/300308.SZ");
    const reportBody = JSON.parse(String((reportCall?.[1] as RequestInit)?.body || "{}"));
    expect(reportBody.mode).toBe("full");
    expect(reportBody.agent_id).toBe("livermore_trend");
    expect(reportBody.run_id).toBeTruthy();
    expect(await screen.findByText(/站上关键枢轴位/)).toBeTruthy();
    expect(screen.getByText(/get_stock_short_term_snapshot/)).toBeTruthy();
    expect(screen.getByText("输出已达长度上限")).toBeTruthy();

    // 3) Clicking 多风格并行会诊 mounts inline MultiStylePanelView for targetType="stock" and tsCode
    fireEvent.click(panelToggleBtn);
    const codeInput = (await screen.findByLabelText("会诊股票代码")) as HTMLInputElement;
    expect(codeInput.value).toBe("300308.SZ");
    const startPanelBtn = screen.getByRole("button", { name: /开始多风格会诊/ });
    expect(startPanelBtn).toBeTruthy();

    // 4) Switching active stock resets the inline panel view toggle cleanly
    act(() => {
      useUiStore.getState().openStockDrawer("600519.SH", "ai");
    });
    expect(await screen.findByText("贵州茅台")).toBeTruthy();
    expect(screen.queryByLabelText("会诊股票代码")).toBeNull();
    expect(screen.getByRole("button", { name: /多风格并行会诊/ }).getAttribute("aria-pressed")).toBe("false");
  });
});
