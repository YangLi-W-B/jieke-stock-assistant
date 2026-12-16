import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, it, expect, vi, afterEach } from "vitest";
import { AgentStudioPage } from "../AgentStudioPage";
import { AgentRunDrawer } from "../AgentRunDrawer";
import { MultiStylePanelView } from "../MultiStylePanelView";
import { wsClient, type WsEnvelope } from "../../../shared/api/wsClient";
import type { AgentProfile } from "../../../shared/types/domain";

const MOCK_AGENTS: AgentProfile[] = [
  {
    agent_id: "master",
    name: "投研总管主 Agent",
    mention_key: "主Agent",
    description: "买方短线投研总管",
    is_preset: true,
    category: "master",
    style_tag: "总管统筹",
    preset_version: 2,
    is_customized: false,
    has_preset_update: false,
    scene: "master_chat",
    provider_id: null,
    model: null,
    role_prompt: "总管角色",
    rubric_prompt: "四层决策链",
    tool_protocol_prompt: "先查数",
    falsification_prompt: "必写证伪线",
    output_contract_prompt: "短线作战卡",
    tools: ["get_market_overview"],
    max_steps: 6,
    timeout_seconds: 120,
    temperature: 0.2,
  },
  {
    agent_id: "livermore_trend",
    name: "利弗莫尔·关键点趋势手",
    mention_key: "利弗莫尔",
    description: "顺最小阻力线，做领涨姐妹股龙头",
    is_preset: true,
    category: "trading_style",
    style_tag: "关键点趋势",
    preset_version: 2,
    is_customized: true,
    has_preset_update: true,
    scene: "stock_deep_research",
    provider_id: "llm_deepseek",
    model: "deepseek-chat",
    role_prompt: "自定义利弗莫尔角色",
    rubric_prompt: "五步交易铁律",
    tool_protocol_prompt: "先查数",
    falsification_prompt: "必写证伪线",
    output_contract_prompt: "短线作战卡",
    tools: ["get_market_overview", "get_stock_short_term_snapshot"],
    max_steps: 5,
    timeout_seconds: 120,
    temperature: 0.2,
  },
  {
    agent_id: "vcp_momentum",
    name: "欧奈尔/米勒维尼·VCP 突破手",
    mention_key: "VCP突破",
    description: "第二阶段趋势模板与波动收缩突破",
    is_preset: true,
    category: "trading_style",
    style_tag: "VCP突破",
    preset_version: 2,
    is_customized: false,
    has_preset_update: false,
    scene: "stock_deep_research",
    provider_id: null,
    model: null,
    role_prompt: "VCP角色",
    rubric_prompt: "五大硬性门槛",
    tool_protocol_prompt: "先查数",
    falsification_prompt: "必写证伪线",
    output_contract_prompt: "短线作战卡",
    tools: ["get_stock_pivot_and_vcp"],
    max_steps: 5,
    timeout_seconds: 120,
    temperature: 0.2,
  },
  {
    agent_id: "emotion_relay",
    name: "A 股超短·情绪龙头接力手",
    mention_key: "龙头接力",
    description: "情绪温度计与连板龙头接力",
    is_preset: true,
    category: "trading_style",
    style_tag: "情绪接力",
    preset_version: 2,
    is_customized: false,
    has_preset_update: false,
    scene: "stock_deep_research",
    provider_id: null,
    model: null,
    role_prompt: "情绪接力角色",
    rubric_prompt: "五步接力战法",
    tool_protocol_prompt: "先查数",
    falsification_prompt: "必写证伪线",
    output_contract_prompt: "短线作战卡",
    tools: ["get_emotion_cycle_metrics"],
    max_steps: 5,
    timeout_seconds: 120,
    temperature: 0.2,
  },
  {
    agent_id: "market_sentiment",
    name: "大盘情绪周期分析师",
    mention_key: "大盘情绪",
    description: "研判大盘情绪周期与连板高度",
    is_preset: true,
    category: "specialist",
    style_tag: "情绪周期",
    preset_version: 2,
    is_customized: false,
    has_preset_update: false,
    scene: "market_analysis",
    provider_id: null,
    model: null,
    role_prompt: "专职大盘情绪分析",
    rubric_prompt: "五阶段情绪周期",
    tool_protocol_prompt: "先查数再结论",
    falsification_prompt: "必写证伪线",
    output_contract_prompt: "Markdown结构",
    tools: ["get_market_overview"],
    max_steps: 5,
    timeout_seconds: 120,
    temperature: 0.2,
  },
  {
    agent_id: "chief_editor",
    name: "投研决策主编与风控官",
    mention_key: "投研主编",
    description: "买方投委会终审裁判",
    is_preset: true,
    category: "specialist",
    style_tag: "综合裁决",
    preset_version: 2,
    is_customized: false,
    has_preset_update: false,
    scene: "stock_deep_research",
    provider_id: null,
    model: null,
    role_prompt: "投委会终审",
    rubric_prompt: "一票否决与裁决",
    tool_protocol_prompt: "先查数",
    falsification_prompt: "必写证伪线",
    output_contract_prompt: "短线作战卡",
    tools: ["get_market_overview"],
    max_steps: 6,
    timeout_seconds: 120,
    temperature: 0.2,
  },
  {
    agent_id: "my_custom_quant",
    name: "我的趋势量化手",
    mention_key: "自建量化",
    description: "自定义趋势观察",
    is_preset: false,
    category: "custom",
    style_tag: "自建策略",
    preset_version: 0,
    is_customized: false,
    has_preset_update: false,
    scene: "stock_deep_research",
    provider_id: null,
    model: null,
    role_prompt: "自定义角色",
    rubric_prompt: "自定义规则",
    tool_protocol_prompt: "先查数",
    falsification_prompt: "必写证伪线",
    output_contract_prompt: "Markdown",
    tools: ["get_stock_short_term_snapshot"],
    max_steps: 5,
    timeout_seconds: 120,
    temperature: 0.2,
  },
];

describe("AgentStudioPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders preset agents and saves updated tool allowlist", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/agents") {
        return new Response(
          JSON.stringify({
            items: [
              {
                agent_id: "market_sentiment",
                name: "大盘情绪分析师",
                mention_key: "大盘情绪",
                description: "研判大盘情绪周期与连板高度",
                is_preset: true,
                scene: "market_analysis",
                provider_id: null,
                model: null,
                role_prompt: "专职大盘情绪分析",
                rubric_prompt: "五阶段情绪周期",
                tool_protocol_prompt: "先查数再结论",
                falsification_prompt: "必写证伪线",
                output_contract_prompt: "Markdown结构",
                tools: ["get_market_overview"],
                max_steps: 5,
                timeout_seconds: 120,
                temperature: 0.2,
              },
            ],
          }),
          { status: 200 }
        );
      }
      if (url === "/api/agents/tools") {
        return new Response(
          JSON.stringify({
            items: [
              { name: "get_market_overview", domain: "大盘与情绪", display_name: "大盘概览快照", description: "大盘指数" },
              { name: "get_limit_up_ladder", domain: "大盘与情绪", display_name: "连板梯队", description: "涨停池" },
            ],
          }),
          { status: 200 }
        );
      }
      if (url === "/api/llm/providers") {
        return new Response(JSON.stringify({ providers: [], routes: {}, scenes: [] }), { status: 200 });
      }
      if (url === "/api/agents/market_sentiment" && init?.method === "PUT") {
        return new Response(init.body, { status: 200 });
      }
      return new Response("{}", { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <AgentStudioPage />
      </QueryClientProvider>
    );

    expect(await screen.findByText("大盘情绪分析师")).toBeTruthy();
    const ladderCheckbox = await screen.findByLabelText(/连板梯队/);
    fireEvent.click(ladderCheckbox);
    fireEvent.click(screen.getByRole("button", { name: /保存配置/ }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/agents/market_sentiment",
        expect.objectContaining({ method: "PUT" })
      );
    });
  });

  it("renders grouped roster sections, style_tag badges, reset-preset and sync-presets actions", async () => {
    let currentAgents = structuredClone(MOCK_AGENTS);
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/agents") {
        return new Response(JSON.stringify({ items: currentAgents }), { status: 200 });
      }
      if (url === "/api/agents/tools") {
        return new Response(
          JSON.stringify({
            items: [
              { name: "get_market_overview", domain: "大盘与情绪", display_name: "大盘概览快照", description: "大盘指数" },
              { name: "get_stock_short_term_snapshot", domain: "个股综合", display_name: "个股短线全景", description: "全景快照" },
            ],
          }),
          { status: 200 }
        );
      }
      if (url === "/api/llm/providers") {
        return new Response(
          JSON.stringify({
            providers: [
              {
                provider_id: "llm_deepseek",
                name: "DeepSeek",
                protocol: "openai_compatible",
                base_url: "https://api.deepseek.com",
                models: ["deepseek-chat"],
                default_model: "deepseek-chat",
                supports_tools: true,
                supports_prompt_cache: true,
                context_window: 64000,
                enabled: true,
                priority: 1,
                has_api_key: true,
                api_key_masked: "sk-***",
              },
            ],
          }),
          { status: 200 }
        );
      }
      if (url === "/api/agents/livermore_trend/reset-preset" && init?.method === "POST") {
        const resetItem: AgentProfile = {
          ...currentAgents[1],
          role_prompt: "官方重置利弗莫尔角色",
          is_customized: false,
          has_preset_update: false,
        };
        currentAgents = currentAgents.map((a) => (a.agent_id === "livermore_trend" ? resetItem : a));
        return new Response(JSON.stringify(resetItem), { status: 200 });
      }
      if (url === "/api/agents/sync-presets" && init?.method === "POST") {
        return new Response(
          JSON.stringify({ inserted: 0, updated: 1, skipped_customized: 1, unchanged: 8 }),
          { status: 200 }
        );
      }
      return new Response("{}", { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <AgentStudioPage />
      </QueryClientProvider>
    );

    // 1) Grouped roster headers
    expect(await screen.findByText("投研总管")).toBeTruthy();
    expect(screen.getByText("经典交易流派")).toBeTruthy();
    expect(screen.getByText("专职研究员")).toBeTruthy();
    expect(screen.getByText("自定义")).toBeTruthy();
    expect(screen.getByText(/利弗莫尔·关键点趋势手/)).toBeTruthy();
    expect(screen.getByText(/欧奈尔\/米勒维尼·VCP 突破手/)).toBeTruthy();
    expect(screen.getByText(/A 股超短·情绪龙头接力手/)).toBeTruthy();
    expect(screen.getByLabelText("有模板更新")).toBeTruthy();

    // 2) Select livermore_trend -> style_tag badge & reset-preset button
    fireEvent.click(screen.getByRole("button", { name: /利弗莫尔·关键点趋势手/ }));
    expect(screen.getAllByText("关键点趋势").length).toBeGreaterThanOrEqual(2);
    const resetBtn = screen.getByRole("button", { name: /恢复官方模板/ });
    fireEvent.click(resetBtn);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/agents/livermore_trend/reset-preset",
        expect.objectContaining({ method: "POST" })
      );
    });
    expect(await screen.findByDisplayValue("官方重置利弗莫尔角色")).toBeTruthy();

    // 3) Clicking 同步官方模板 calls POST /api/agents/sync-presets
    fireEvent.click(screen.getByRole("button", { name: /同步官方模板/ }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/agents/sync-presets",
        expect.objectContaining({ method: "POST" })
      );
    });

    // 4) Clicking 多风格会诊 opens MultiStylePanelModal
    fireEvent.click(screen.getByRole("button", { name: /多风格会诊/ }));
    expect(await screen.findByText("多风格并行会诊")).toBeTruthy();
  });

  it("AgentRunDrawer supports active_stock_code, renders Markdown HTML, and displays metrics bar", async () => {
    const unsubSpy = vi.fn();
    vi.spyOn(wsClient, "subscribe").mockReturnValue(unsubSpy);

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/agents/livermore_trend/run" && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            run_id: "run_test_1",
            agent_id: "livermore_trend",
            status: "completed",
            output: "## 关键点趋势研判\n\n| 指标 | 数值 |\n| --- | --- |\n| 现价 | 104.50 |",
            steps_used: 3,
            tool_trace: [
              {
                tool_name: "get_stock_short_term_snapshot",
                latency_ms: 42,
                is_degraded: true,
                summary_line: "部分公告缺失",
              },
            ],
            usage: {
              prompt_tokens: 1850,
              cached_tokens: 1480,
              completion_tokens: 320,
              cache_hit_rate: 80.0,
              ttft_ms: 210,
            },
            truncated: false,
            error: "",
          }),
          { status: 200 }
        );
      }
      return new Response("{}", { status: 200 });
    });

    const { unmount } = render(
      <AgentRunDrawer agent={MOCK_AGENTS[1]} onClose={() => {}} />
    );

    const codeInput = screen.getByLabelText("股票代码");
    fireEvent.change(codeInput, { target: { value: "300308.SZ" } });
    fireEvent.click(screen.getByRole("button", { name: /开始试运行/ }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/agents/livermore_trend/run",
        expect.objectContaining({
          method: "POST",
          body: expect.stringContaining('"active_stock_code":"300308.SZ"'),
        })
      );
    });

    // Markdown rendered as HTML heading & table (not raw markdown text)
    const heading = await screen.findByRole("heading", { level: 2, name: "关键点趋势研判" });
    expect(heading).toBeTruthy();
    expect(screen.getByRole("table")).toBeTruthy();
    expect(screen.getByText("104.50")).toBeTruthy();
    expect(screen.queryByText("## 关键点趋势研判")).toBeNull();

    // Metrics bar rendered (steps, tokens, cache hit rate, degraded count, elapsed ms)
    expect(screen.getByText(/3 步/)).toBeTruthy();
    expect(screen.getByText(/1850/)).toBeTruthy();
    expect(screen.getByText(/80(\.0)?%/)).toBeTruthy();
    expect(screen.getByText(/1 降级/)).toBeTruthy();
    expect(unsubSpy).toHaveBeenCalled();

    unmount();
  });

  it("MultiStylePanelView defaults to 3 classic styles, streams WS events, and renders verdict + member cards", async () => {
    let wsListener: ((msg: WsEnvelope) => void) | null = null;
    const unsubSpy = vi.fn();
    vi.spyOn(wsClient, "subscribe").mockImplementation((_channel, fn) => {
      wsListener = fn;
      return unsubSpy;
    });
    const cancelWsSpy = vi.spyOn(wsClient, "cancel").mockImplementation(() => {});

    let resolveHttp!: (res: Response) => void;
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/ai/panel-analysis") {
        return new Promise<Response>((resolve) => {
          resolveHttp = resolve;
        });
      }
      return new Response("{}", { status: 200 });
    });

    const onCompleted = vi.fn();
    const { unmount } = render(
      <MultiStylePanelView
        agents={MOCK_AGENTS}
        targetType="stock"
        tsCode="300308.SZ"
        allowTargetSwitch
        onCompleted={onCompleted}
      />
    );

    // Defaults to livermore_trend, vcp_momentum, emotion_relay selected
    const livermoreBtn = screen.getByRole("button", { name: /利弗莫尔/ });
    const vcpBtn = screen.getByRole("button", { name: /VCP突破/ });
    const relayBtn = screen.getByRole("button", { name: /龙头接力/ });
    const sentimentBtn = screen.getByRole("button", { name: /大盘情绪/ });
    expect(livermoreBtn.getAttribute("aria-pressed")).toBe("true");
    expect(vcpBtn.getAttribute("aria-pressed")).toBe("true");
    expect(relayBtn.getAttribute("aria-pressed")).toBe("true");
    expect(sentimentBtn.getAttribute("aria-pressed")).toBe("false");

    // Add 4th style
    fireEvent.click(sentimentBtn);
    expect(sentimentBtn.getAttribute("aria-pressed")).toBe("true");
    // Remove 4th back to 3
    fireEvent.click(sentimentBtn);
    expect(sentimentBtn.getAttribute("aria-pressed")).toBe("false");

    fireEvent.click(screen.getByRole("button", { name: /开始多风格会诊/ }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/ai/panel-analysis",
        expect.objectContaining({
          method: "POST",
          body: expect.stringContaining('"ts_code":"300308.SZ"'),
        })
      );
    });

    const postedBody = JSON.parse(String((fetchMock.mock.calls[0]?.[1] as RequestInit)?.body || "{}"));
    const runId = postedBody.run_id as string;
    expect(postedBody.style_agent_ids).toEqual(["livermore_trend", "vcp_momentum", "emotion_relay"]);
    expect(runId).toBeTruthy();

    // Simulate live WS streaming events matching backend panel_service.py exact field names
    act(() => {
      wsListener?.({
        channel: "agent.stream",
        type: "panel_snapshot_ready",
        ts: "2026-12-15T10:00:00Z",
        payload: {
          run_id: runId,
          target_type: "stock",
          ts_code: "300308.SZ",
          stock_name: "中际旭创",
          snapshot_trace: [
            { tool_name: "get_stock_short_term_snapshot", latency_ms: 35, is_degraded: false, summary_line: "快照就绪" },
          ],
          snapshot_latency_ms: 35,
          degraded_count: 0,
          snapshot_chars: 3200,
        },
      });
      wsListener?.({
        channel: "agent.stream",
        type: "panel_member_delta",
        ts: "2026-12-15T10:00:01Z",
        payload: {
          run_id: runId,
          member_agent_id: "livermore_trend",
          kind: "text",
          chunk: "最小阻力线向上",
        },
      });
      wsListener?.({
        channel: "agent.stream",
        type: "panel_verdict_delta",
        ts: "2026-12-15T10:00:02Z",
        payload: {
          run_id: runId,
          agent_id: "chief_editor",
          kind: "text",
          chunk: "### 终审作战卡",
        },
      });
    });

    expect(screen.getByText("最小阻力线向上")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 3, name: "终审作战卡" })).toBeTruthy();

    // Resolve HTTP response
    await act(async () => {
      resolveHttp(
        new Response(
          JSON.stringify({
            run_id: runId,
            status: "completed",
            target_type: "stock",
            ts_code: "300308.SZ",
            stock_name: "中际旭创",
            snapshot_trace: [
              { tool_name: "get_stock_short_term_snapshot", latency_ms: 35, is_degraded: false, summary_line: "快照就绪" },
            ],
            snapshot_latency_ms: 35,
            members: [
              {
                agent_id: "livermore_trend",
                agent_name: "利弗莫尔·关键点趋势手",
                style_tag: "关键点趋势",
                status: "completed",
                output: "### 利弗莫尔观点\n站上关键枢轴位，姐妹股共振良好。",
                usage: { prompt_tokens: 1000, cached_tokens: 700, completion_tokens: 120, cache_hit_rate: 70.0, ttft_ms: 150 },
                latency_ms: 420,
                error: "",
              },
              {
                agent_id: "vcp_momentum",
                agent_name: "欧奈尔/米勒维尼·VCP 突破手",
                style_tag: "VCP突破",
                status: "completed",
                output: "### VCP 观点\n二阶段趋势模板通过，地量收缩 0.55。",
                usage: { prompt_tokens: 1000, cached_tokens: 700, completion_tokens: 130, cache_hit_rate: 70.0, ttft_ms: 160 },
                latency_ms: 450,
                error: "",
              },
              {
                agent_id: "emotion_relay",
                agent_name: "A 股超短·情绪龙头接力手",
                style_tag: "情绪接力",
                status: "completed",
                output: "### 情绪接力观点\n趋势中军定位，非纯连板接力标的。",
                usage: { prompt_tokens: 1000, cached_tokens: 700, completion_tokens: 110, cache_hit_rate: 70.0, ttft_ms: 170 },
                latency_ms: 410,
                error: "",
              },
            ],
            verdict: {
              agent_id: "chief_editor",
              agent_name: "投研决策主编与风控官",
              status: "completed",
              output: "## 主编终审裁决\n综合裁决：轻仓试错，跌破 98.50 止损。",
              usage: { prompt_tokens: 1200, cached_tokens: 800, completion_tokens: 180, cache_hit_rate: 66.7, ttft_ms: 190 },
              latency_ms: 520,
              error: "",
            },
            total_usage: {
              prompt_tokens: 4200,
              cached_tokens: 2900,
              completion_tokens: 540,
              cache_hit_rate: 69.0,
              total_latency_ms: 980,
            },
          }),
          { status: 200 }
        )
      );
    });

    expect(await screen.findByRole("heading", { level: 2, name: "主编终审裁决" })).toBeTruthy();
    expect(screen.getByText(/投研决策主编与风控官/)).toBeTruthy();
    expect(screen.getByText(/站上关键枢轴位/)).toBeTruthy();
    expect(screen.getByText(/二阶段趋势模板通过/)).toBeTruthy();
    expect(screen.getByText(/趋势中军定位/)).toBeTruthy();
    expect(onCompleted).toHaveBeenCalledTimes(1);
    expect(unsubSpy).toHaveBeenCalled();
    expect(cancelWsSpy).not.toHaveBeenCalled();

    unmount();
  });

  it("MultiStylePanelView supports cancellation, market target switch, and compact collapsible cards", async () => {
    let wsListener: ((msg: WsEnvelope) => void) | null = null;
    const unsubSpy = vi.fn();
    vi.spyOn(wsClient, "subscribe").mockImplementation((_channel, fn) => {
      wsListener = fn;
      return unsubSpy;
    });
    const cancelWsSpy = vi.spyOn(wsClient, "cancel").mockImplementation(() => {});

    let resolveHttp!: (res: Response) => void;
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/ai/panel-analysis") {
        return new Promise<Response>((resolve) => {
          resolveHttp = resolve;
        });
      }
      if (url.endsWith("/cancel")) {
        return new Response(JSON.stringify({ cancelled: 1 }), { status: 200 });
      }
      return new Response("{}", { status: 200 });
    });

    const { unmount } = render(
      <MultiStylePanelView
        agents={MOCK_AGENTS}
        targetType="stock"
        tsCode="300308.SZ"
        compact
        allowTargetSwitch
      />
    );

    // Switch to market mode -> hides stock code input
    fireEvent.click(screen.getByRole("button", { name: "大盘会诊" }));
    expect(screen.queryByLabelText("会诊股票代码")).toBeNull();

    // Start panel analysis in market mode
    fireEvent.click(screen.getByRole("button", { name: /开始多风格会诊/ }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/ai/panel-analysis",
        expect.objectContaining({
          method: "POST",
          body: expect.stringContaining('"target_type":"market"'),
        })
      );
    });

    const postedBody = JSON.parse(String((fetchMock.mock.calls[0]?.[1] as RequestInit)?.body || "{}"));
    const runId = postedBody.run_id as string;

    // Cancel active panel run
    fireEvent.click(screen.getByRole("button", { name: /中止会诊/ }));
    expect(cancelWsSpy).toHaveBeenCalledWith("panel", { run_id: runId });
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        `/api/agents/runs/${runId}/cancel`,
        expect.objectContaining({ method: "POST" })
      );
    });

    await act(async () => {
      wsListener?.({
        channel: "agent.stream",
        type: "panel_aborted",
        ts: "2026-12-15T10:00:03Z",
        payload: {
          run_id: runId,
          status: "aborted",
          target_type: "market",
          ts_code: null,
          stock_name: null,
          snapshot_trace: [],
          snapshot_latency_ms: 20,
          members: [
            {
              agent_id: "livermore_trend",
              agent_name: "利弗莫尔·关键点趋势手",
              style_tag: "关键点趋势",
              status: "aborted",
              output: "部分输出片段",
              usage: { prompt_tokens: 0, cached_tokens: 0, completion_tokens: 0, cache_hit_rate: 0, ttft_ms: 0 },
              latency_ms: 80,
              error: "",
            },
          ],
          verdict: null,
          total_usage: { prompt_tokens: 0, cached_tokens: 0, completion_tokens: 0, cache_hit_rate: 0, total_latency_ms: 100 },
        },
      });
      resolveHttp(
        new Response(
          JSON.stringify({
            run_id: runId,
            status: "aborted",
            target_type: "market",
            ts_code: null,
            stock_name: null,
            snapshot_trace: [],
            snapshot_latency_ms: 20,
            members: [
              {
                agent_id: "livermore_trend",
                agent_name: "利弗莫尔·关键点趋势手",
                style_tag: "关键点趋势",
                status: "aborted",
                output: "部分输出片段",
                usage: { prompt_tokens: 0, cached_tokens: 0, completion_tokens: 0, cache_hit_rate: 0, ttft_ms: 0 },
                latency_ms: 80,
                error: "",
              },
            ],
            verdict: null,
            total_usage: { prompt_tokens: 0, cached_tokens: 0, completion_tokens: 0, cache_hit_rate: 0, total_latency_ms: 100 },
          }),
          { status: 200 }
        )
      );
    });

    expect(await screen.findByText("会诊已中止")).toBeTruthy();
    expect(screen.getByText("部分输出片段")).toBeTruthy();

    // Collapse member card in compact mode
    const cardToggle = screen.getByRole("button", { name: /利弗莫尔·关键点趋势手/ });
    fireEvent.click(cardToggle);
    expect(screen.queryByText("部分输出片段")).toBeNull();
    fireEvent.click(cardToggle);
    expect(screen.getByText("部分输出片段")).toBeTruthy();

    unmount();
    expect(unsubSpy).toHaveBeenCalled();
  });

  it("AgentEditorForm expands prompt rows and AgentRunDrawer unsubscribes on mid-run unmount", async () => {
    const unsubSpy = vi.fn();
    vi.spyOn(wsClient, "subscribe").mockReturnValue(unsubSpy);
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/agents") {
        return new Response(JSON.stringify({ items: MOCK_AGENTS }), { status: 200 });
      }
      if (url === "/api/agents/tools") {
        return new Response(JSON.stringify({ items: [] }), { status: 200 });
      }
      if (url === "/api/llm/providers") {
        return new Response(JSON.stringify({ providers: [] }), { status: 200 });
      }
      if (url.endsWith("/run")) {
        return new Promise<Response>(() => {});
      }
      return new Response("{}", { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <AgentStudioPage />
      </QueryClientProvider>
    );

    const roleBox = await screen.findByLabelText("① 角色边界");
    const rubricBox = screen.getByLabelText("② A 股领域分析标尺");
    const contractBox = screen.getByLabelText("⑤ 输出结构契约");
    expect(roleBox.getAttribute("rows")).toBe("4");
    expect(rubricBox.getAttribute("rows")).toBe("5");
    expect(contractBox.getAttribute("rows")).toBe("5");

    const { unmount } = render(<AgentRunDrawer agent={MOCK_AGENTS[1]} onClose={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "流派作战卡" }));
    fireEvent.click(screen.getByRole("button", { name: /开始试运行/ }));
    unmount();
    expect(unsubSpy).toHaveBeenCalledTimes(1);
  });

  it("MultiStylePanelView preserves user-entered stockCode and market mode after run completes", async () => {
    vi.spyOn(wsClient, "subscribe").mockImplementation(() => () => {});
    vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
      const body = JSON.parse(String(init?.body || "{}"));
      return new Response(
        JSON.stringify({
          run_id: body.run_id,
          status: "completed",
          target_type: body.target_type,
          ts_code: body.ts_code ?? null,
          stock_name: body.target_type === "stock" ? "贵州茅台" : null,
          snapshot_trace: [],
          snapshot_latency_ms: 15,
          members: [
            {
              agent_id: "livermore_trend",
              agent_name: "利弗莫尔·关键点趋势手",
              style_tag: "关键点趋势",
              status: "completed",
              output: "趋势结论",
              usage: { prompt_tokens: 100, cached_tokens: 50, completion_tokens: 20, cache_hit_rate: 50, ttft_ms: 40 },
              latency_ms: 80,
              error: "",
            },
          ],
          verdict: {
            agent_id: "chief_editor",
            agent_name: "投研决策主编与风控官",
            status: "completed",
            output: "终审结论",
            usage: { prompt_tokens: 120, cached_tokens: 60, completion_tokens: 25, cache_hit_rate: 50, ttft_ms: 45 },
            latency_ms: 90,
            error: "",
          },
          total_usage: { prompt_tokens: 220, cached_tokens: 110, completion_tokens: 45, cache_hit_rate: 50, total_latency_ms: 170 },
        }),
        { status: 200 }
      );
    });

    render(
      <MultiStylePanelView
        agents={MOCK_AGENTS}
        targetType="stock"
        tsCode=""
        allowTargetSwitch
      />
    );

    // 1) Enter stockCode manually, run, and verify stockCode stays preserved after completion
    const codeInput = screen.getByLabelText("会诊股票代码") as HTMLInputElement;
    fireEvent.change(codeInput, { target: { value: "600519.SH" } });
    fireEvent.click(screen.getByRole("button", { name: /开始多风格会诊/ }));
    expect(await screen.findByText("终审结论")).toBeTruthy();
    expect((screen.getByLabelText("会诊股票代码") as HTMLInputElement).value).toBe("600519.SH");

    // 2) Switch to market mode, run, and verify market mode stays selected after completion
    const marketBtn = screen.getByRole("button", { name: "大盘会诊" });
    fireEvent.click(marketBtn);
    expect(marketBtn.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: /开始多风格会诊/ }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /开始多风格会诊/ })).toBeTruthy();
    });
    expect(screen.getByRole("button", { name: "大盘会诊" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.queryByLabelText("会诊股票代码")).toBeNull();
  });

  it("MultiStylePanelView clears pulsing pending/running cards when POST /api/ai/panel-analysis rejects with HTTP 400", async () => {
    vi.spyOn(wsClient, "subscribe").mockImplementation(() => () => {});
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ detail: "尚未配置已启用的大模型供应商" }), { status: 400 })
    );

    const { container } = render(
      <MultiStylePanelView
        agents={MOCK_AGENTS}
        targetType="stock"
        tsCode="300308.SZ"
      />
    );

    fireEvent.click(screen.getByRole("button", { name: /开始多风格会诊/ }));

    expect(await screen.findByText(/API 400:.*尚未配置已启用的大模型供应商/)).toBeTruthy();
    expect(screen.queryByText("等待中")).toBeNull();
    expect(screen.queryByText("推演中")).toBeNull();
    expect(screen.queryByText(/正在基于共享事实快照独立推演/)).toBeNull();
    expect(screen.queryByText(/正在综合各流派独立研判/)).toBeNull();
    expect(container.querySelector(".animate-pulse")).toBeNull();
  });

  it("MultiStylePanelView renders truncated badges on truncated member and verdict results", async () => {
    vi.spyOn(wsClient, "subscribe").mockImplementation(() => () => {});
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          run_id: "run_panel_trunc",
          status: "completed",
          target_type: "stock",
          ts_code: "300308.SZ",
          stock_name: "中际旭创",
          snapshot_trace: [],
          snapshot_latency_ms: 20,
          members: [
            {
              agent_id: "livermore_trend",
              agent_name: "利弗莫尔·关键点趋势手",
              style_tag: "关键点趋势",
              status: "completed",
              output: "半截输出",
              usage: { prompt_tokens: 1000, cached_tokens: 500, completion_tokens: 4096, cache_hit_rate: 50, ttft_ms: 80 },
              latency_ms: 900,
              truncated: true,
              error: "",
            },
          ],
          verdict: {
            agent_id: "chief_editor",
            agent_name: "投研决策主编与风控官",
            status: "completed",
            output: "裁决半截",
            usage: { prompt_tokens: 1200, cached_tokens: 600, completion_tokens: 4096, cache_hit_rate: 50, ttft_ms: 90 },
            latency_ms: 1100,
            truncated: true,
            error: "",
          },
          total_usage: { prompt_tokens: 2200, cached_tokens: 1100, completion_tokens: 8192, cache_hit_rate: 50, total_latency_ms: 2000 },
        }),
        { status: 200 }
      )
    );

    render(
      <MultiStylePanelView
        agents={MOCK_AGENTS}
        targetType="stock"
        tsCode="300308.SZ"
      />
    );
    fireEvent.click(screen.getByRole("button", { name: /开始多风格会诊/ }));
    expect(await screen.findByText("输出已截断")).toBeTruthy();
    expect(screen.getByText("输出已达长度上限")).toBeTruthy();
  });
});
