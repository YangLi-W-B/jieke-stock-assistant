import { act, render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { describe, it, expect, vi, afterEach } from "vitest";
import { MarketTape } from "../MarketTape";
import { FundFlowPanel } from "../FundFlowPanel";
import { LimitUpLadder } from "../LimitUpLadder";
import { WatchlistCard } from "../WatchlistCard";
import { DegradedBanner } from "../../../shared/ui/DegradedBanner";
import { DataProvidersPanel } from "../../settings/DataProvidersPanel";
import { apiRequest } from "../../../shared/api/client";
import type { MarketOverview, WatchlistItem } from "../../../shared/types/domain";

const sampleOverview: MarketOverview = {
  timestamp: "2026-12-10T14:23:00+08:00",
  session: "INTRADAY",
  indices: [
    { code: "000001.SH", name: "上证指数", price: 3428.65, pre_close: 3388.6, change_pct: 1.18, volume: 4.5e8, amount: 6.32e11 },
    { code: "399006.SZ", name: "创业板指", price: 2245.12, pre_close: 2210.0, change_pct: 1.59, volume: 2.1e8, amount: 3.12e11 },
  ],
  total_amount: 1.48e12,
  up_count: 3842,
  down_count: 1196,
  flat_count: 186,
  limit_up_count: 89,
  limit_down_count: 4,
  broken_board_count: 16,
  max_consecutive_boards: 5,
  sentiment_score: 78,
  sentiment_label: "主升发酵",
};

describe("MarketOverview components", () => {
  it("renders compact & editorial MarketTape indices and triggers settings callback on DegradedBanner", () => {
    const onOpenSettings = vi.fn();
    const { rerender } = render(
      <>
        <DegradedBanner isDegraded={true} reason="eastmoney_disabled" onOpenSettings={onOpenSettings} />
        <MarketTape overview={sampleOverview} layout="compact" />
      </>
    );

    expect(screen.getByText("上证指数")).toBeTruthy();
    expect(screen.getByText("+1.18%")).toBeTruthy();
    expect(screen.getByText(/降级/)).toBeTruthy();
    expect(screen.getByText(/主升发酵/)).toBeTruthy();
    expect(screen.getByText("盘中交易")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "检查数据源设置" }));
    expect(onOpenSettings).toHaveBeenCalledTimes(1);

    rerender(<MarketTape overview={sampleOverview} layout="editorial" />);
    expect(screen.getByText("创业板指")).toBeTruthy();
    expect(screen.getByText("3842")).toBeTruthy();
  });

  it("distinguishes a missing pool from an empty verified pool", () => {
    render(<LimitUpLadder items={[]} status={{
      SEALED: { state: "previous", trade_date: "2026-12-11", covered: 0 },
      BROKEN: { state: "missing" },
      LIMIT_DOWN: { state: "missing" },
    }} />);

    expect(screen.getByRole("button", { name: /涨停.*0/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /炸板.*—/ }));
    expect(screen.getByText("该池暂无数据")).toBeTruthy();
  });

  it("keeps the ETF quote date visible when industry flows are missing", () => {
    render(<FundFlowPanel fundFlow={{
      timestamp: "2026-12-12T10:35:00+08:00", flow_status: { state: "missing" }, sector_flows: [],
      etfs: [{
        ts_code: "510300.SH", name: "沪深300ETF", price: 4.067, change_pct: -0.64, amount: 4444860000,
        market_status: { state: "previous", quote_time: "2026-12-11T16:14:56+08:00", source: "tencent" },
      }],
    }} />);

    expect(screen.getByText("行业主力净额暂无数据")).toBeTruthy();
    expect(screen.getByText(/上一交易日.*2026-12-11 16:14:56/)).toBeTruthy();
    expect(screen.getByText("4.067")).toBeTruthy();
  });
});

describe("WatchlistCard", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("removes only the deleted group entry before the new quotes arrive", async () => {
    const item: WatchlistItem = {
      id: 1,
      ts_code: "300308.SZ",
      name: "中际旭创",
      group_name: "核心主线",
      note: "",
      tags: [],
      industry: "",
      board: "MAIN",
    };
    const otherGroup = { ...item, id: 2, group_name: "打板观察" };
    const groups = [item.group_name, otherGroup.group_name];
    const initial = { groups, items: [item, otherGroup] };
    let resolveOldRequest!: (response: Response) => void;
    const oldRequest = new Promise<Response>((resolve) => { resolveOldRequest = resolve; });
    let resolveRefresh!: (response: Response) => void;
    const refresh = new Promise<Response>((resolve) => { resolveRefresh = resolve; });
    const listRequest = vi.fn<() => Promise<Response>>()
      .mockResolvedValueOnce(new Response(JSON.stringify(initial)))
      .mockReturnValueOnce(oldRequest)
      .mockReturnValueOnce(refresh);
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation((_input, init) => {
      if (init?.method === "DELETE") {
        return Promise.resolve(new Response(JSON.stringify({ deleted: 1 })));
      }
      return listRequest();
    });
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    function Watchlist() {
      const query = useQuery({
        queryKey: ["watchlist"],
        queryFn: () => apiRequest<typeof initial>("/api/watchlist"),
      });
      return <WatchlistCard groups={groups} items={query.data?.items ?? []} liveQuotes={{}} />;
    }

    render(<QueryClientProvider client={queryClient}><Watchlist /></QueryClientProvider>);
    const deletedRow = await screen.findByRole("row", { name: /中际旭创.*核心主线/ });
    void queryClient.refetchQueries({ queryKey: ["watchlist"] });
    await waitFor(() => expect(listRequest).toHaveBeenCalledTimes(2));

    fireEvent.click(within(deletedRow).getByRole("button", { name: "移出自选" }));
    await waitFor(() => expect(deletedRow.isConnected).toBe(false));
    expect(fetchMock).toHaveBeenCalledWith(
      `/api/watchlist/300308.SZ?group=${encodeURIComponent(item.group_name)}`,
      expect.objectContaining({ method: "DELETE" })
    );
    expect(screen.getByRole("row", { name: /中际旭创.*打板观察/ })).toBeTruthy();

    await act(async () => {
      resolveOldRequest(new Response(JSON.stringify(initial)));
      await oldRequest;
    });
    expect(screen.queryByRole("row", { name: /中际旭创.*核心主线/ })).toBeNull();
    expect(listRequest).toHaveBeenCalledTimes(3);

    await act(async () => {
      resolveRefresh(new Response(JSON.stringify({ groups, items: [otherGroup] })));
      await refresh;
    });
    await waitFor(() => expect(queryClient.isFetching()).toBe(0));
    expect(screen.getByRole("row", { name: /中际旭创.*打板观察/ })).toBeTruthy();
  });
});

describe("DataProvidersPanel priority controls", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders providers and sends updated priority order on move", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/providers") {
        return new Response(
          JSON.stringify({
            providers: [
              {
                provider_id: "tencent",
                display_name: "腾讯行情",
                description: "免费高速实时行情",
                is_free: true,
                requires_token: false,
                enabled: true,
                capabilities: ["REALTIME_QUOTE"],
                disabled_capabilities: [],
                config_masked: {},
                has_credentials: false,
                health: { status: "healthy", latency_ms: 42, success_rate: 1, last_error: "" },
              },
              {
                provider_id: "sina",
                display_name: "新浪财经",
                description: "免费备选实时行情",
                is_free: true,
                requires_token: false,
                enabled: true,
                capabilities: ["REALTIME_QUOTE"],
                disabled_capabilities: [],
                config_masked: {},
                has_credentials: false,
                health: { status: "healthy", latency_ms: 68, success_rate: 1, last_error: "" },
              },
            ],
            priorities: { REALTIME_QUOTE: ["tencent", "sina"] },
          }),
          { status: 200 }
        );
      }
      if (url === "/api/providers/priorities/REALTIME_QUOTE" && init?.method === "PUT") {
        return new Response(
          JSON.stringify({ capability: "REALTIME_QUOTE", ordered_provider_ids: ["sina", "tencent"] }),
          { status: 200 }
        );
      }
      return new Response("{}", { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <DataProvidersPanel />
      </QueryClientProvider>
    );

    const moveUpSina = await screen.findByRole("button", { name: "上移 新浪财经" });
    fireEvent.click(moveUpSina);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/providers/priorities/REALTIME_QUOTE",
        expect.objectContaining({
          method: "PUT",
          body: JSON.stringify({ ordered_provider_ids: ["sina", "tencent"] }),
        })
      );
    });
  });
});
