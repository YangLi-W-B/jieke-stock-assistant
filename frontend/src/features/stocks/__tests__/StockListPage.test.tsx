import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { StockListPage } from "../StockListPage";

type WsListener = (msg: { channel: string; type: string; payload: Record<string, unknown>; ts: string }) => void;
const wsListeners = new Map<string, Set<WsListener>>();
const wsSubCalls: Array<{ channel: string; codes?: string[] }> = [];

vi.mock("../../../shared/api/wsClient", () => ({
  wsClient: {
    subscribe: (channel: string, listener: WsListener, codes?: string[]) => {
      wsSubCalls.push({ channel, codes });
      if (!wsListeners.has(channel)) wsListeners.set(channel, new Set());
      wsListeners.get(channel)!.add(listener);
      return () => {
        wsListeners.get(channel)?.delete(listener);
      };
    },
    cancel: vi.fn(),
  },
}));

const mockApi = vi.fn(async (path: string) => {
  const url = new URL(path, "http://localhost");
  const page = Number(url.searchParams.get("page") || "1");
  const pageSize = Number(url.searchParams.get("page_size") || "50");
  const item =
    page === 2
      ? {
          ts_code: "688041.SH",
          symbol: "688041",
          name: "海光信息",
          exchange: "SH",
          board: "STAR",
          industry: "半导体",
          concepts: ["国产芯片"],
          is_st: false,
          total_mv: 3220e8,
          pe_ttm: 142.5,
          price: 138.6,
          change_pct: 7.45,
          turnover_rate: 3.2,
          amount: 42e8,
          is_limit_up: false,
        }
      : {
          ts_code: "300308.SZ",
          symbol: "300308",
          name: "中际旭创",
          exchange: "SZ",
          board: "CHINEXT",
          industry: "通信设备",
          concepts: ["算力CPO"],
          is_st: false,
          total_mv: 1824e8,
          pe_ttm: 34.2,
          price: 162.8,
          change_pct: 8.64,
          turnover_rate: 4.1,
          amount: 55e8,
          is_limit_up: false,
        };

  return {
    total: 5382,
    filtered_total: 120,
    page,
    page_size: pageSize,
    total_pages: 3,
    cached_at: "2026-12-11T15:00:00+08:00",
    cache_ttl_seconds: 30,
    snapshot_source: "tencent",
    is_degraded: false,
    items: [item],
  };
});

vi.mock("../../../shared/api/client", () => ({
  apiRequest: (...args: unknown[]) => mockApi(...(args as [string])),
  formatPct: (v?: number | null) => (v == null ? "--" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`),
  formatYuan: (v?: number | null) => (v == null ? "--" : `${(v / 1e8).toFixed(1)}亿`),
}));

describe("StockListPage server-side pagination & 30s cache", () => {
  it("displays full A-share counts, paginates server-side, resets page on filter/sort, and supports force refresh", async () => {
    mockApi.mockClear();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <StockListPage />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("中际旭创")).toBeTruthy();
    expect(screen.getByText(/5,382/)).toBeTruthy();
    expect(screen.getByText(/30s 缓存/)).toBeTruthy();

    // Navigate to page 2
    fireEvent.click(screen.getByRole("button", { name: /下一页/ }));
    expect(await screen.findByText("海光信息")).toBeTruthy();
    expect(mockApi).toHaveBeenCalledWith(expect.stringContaining("page=2"));
    expect(mockApi).toHaveBeenCalledWith(expect.stringContaining("page_size=50"));

    // Click board filter "北交所" -> resets page=1 and passes board=BSE
    fireEvent.click(screen.getByRole("button", { name: "北交所" }));
    await waitFor(() =>
      expect(mockApi).toHaveBeenCalledWith(expect.stringMatching(/board=BSE.*page=1|page=1.*board=BSE/)),
    );

    // Click sort "成交额" -> passes sort_by=amount
    fireEvent.click(screen.getByRole("button", { name: /成交额/ }));
    await waitFor(() => expect(mockApi).toHaveBeenCalledWith(expect.stringContaining("sort_by=amount")));

    // Click manual Refresh -> sends force_refresh=true
    fireEvent.click(screen.getByRole("button", { name: /刷新/ }));
    await waitFor(() => expect(mockApi).toHaveBeenCalledWith(expect.stringContaining("force_refresh=true")));
  });

  it("does not snap back to page 1 on mount debounce, syncs clamped backend page, and invalidates other cached pages on force refresh", async () => {
    let shrunk = false;
    let version = 1;
    const customApi = vi.fn(async (path: string) => {
      const url = new URL(path, "http://localhost");
      const reqPage = Number(url.searchParams.get("page") || "1");
      if (url.searchParams.get("force_refresh") === "true") {
        version = 2;
      }
      const effPage = shrunk ? 1 : reqPage;
      return {
        total: 5382,
        filtered_total: shrunk ? 10 : 120,
        page: effPage,
        page_size: 50,
        total_pages: shrunk ? 1 : 3,
        cached_at: "2026-12-11T15:00:00+08:00",
        cache_ttl_seconds: 30,
        snapshot_source: "tencent",
        is_degraded: false,
        items: [
          {
            ts_code: effPage === 2 ? "688041.SH" : "300308.SZ",
            symbol: effPage === 2 ? "688041" : "300308",
            name: effPage === 2 ? `海光v${version}` : `中际v${version}`,
            exchange: "SZ",
            board: "CHINEXT",
            industry: "通信设备",
            concepts: [] as string[],
            is_st: false,
            total_mv: 1824e8,
            pe_ttm: 34.2,
            price: 100,
            change_pct: 5,
            turnover_rate: 4.1,
            amount: 55e8,
            is_limit_up: false,
          },
        ],
      };
    });
    mockApi.mockImplementation(customApi);

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <StockListPage />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("中际v1")).toBeTruthy();

    // Immediately click Next Page BEFORE 300ms mount debounce fires
    fireEvent.click(screen.getByRole("button", { name: /下一页/ }));
    expect(await screen.findByText("海光v1")).toBeTruthy();

    // Wait >350ms to confirm mount debounce does NOT snap back to Page 1!
    await new Promise((r) => setTimeout(r, 380));
    expect(screen.getByText(/第 2 \/ 3 页/)).toBeTruthy();

    // Force refresh on page 2 (updates version -> 2), then navigate back to page 1: must NOT show stale 中际v1!
    fireEvent.click(screen.getByRole("button", { name: /刷新/ }));
    expect(await screen.findByText("海光v2")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /上一页/ }));
    expect(await screen.findByText("中际v2")).toBeTruthy();

    // Navigate to uncached page 3 while backend shrinks total_pages to 1 and clamps returned page to 1
    shrunk = true;
    fireEvent.click(screen.getByRole("button", { name: /末页/ }));
    await waitFor(() => expect(screen.getByText(/第 1 \/ 1 页/)).toBeTruthy());
  });

  it("subscribes to hybrid WS channels for 10s snapshot invalidation and 3s visible-page live quote overlays", async () => {
    wsListeners.clear();
    wsSubCalls.length = 0;
    let snapshotCalls = 0;

    mockApi.mockImplementation(async () => {
      snapshotCalls += 1;
      return {
        total: 5582,
        filtered_total: 1,
        page: 1,
        page_size: 50,
        total_pages: 1,
        cached_at: `2026-12-12T10:15:0${snapshotCalls}+08:00`,
        quote_time: `2026-12-12T10:15:0${snapshotCalls}+08:00`,
        cache_ttl_seconds: 10,
        snapshot_source: "tencent",
        snapshot_version: snapshotCalls,
        coverage_pct: 100,
        is_degraded: false,
        items: [
          {
            ts_code: "300308.SZ",
            symbol: "300308",
            name: "中际旭创",
            exchange: "SZ",
            board: "CHINEXT",
            industry: "通信设备",
            concepts: ["算力CPO"],
            is_st: false,
            total_mv: 1824e8,
            pe_ttm: 34.2,
            price: snapshotCalls === 1 ? 162.8 : 165.0,
            change_pct: snapshotCalls === 1 ? 8.64 : 10.11,
            turnover_rate: 4.1,
            amount: 55e8,
            is_limit_up: false,
          },
        ],
      };
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <StockListPage />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("162.80")).toBeTruthy();
    await waitFor(() =>
      expect(wsSubCalls).toEqual(
        expect.arrayContaining([
          expect.objectContaining({ channel: "market.stock_list" }),
          expect.objectContaining({ channel: "market.quotes", codes: ["300308.SZ"] }),
        ]),
      ),
    );

    // 1. Fast-tier 3s quote_update immediately overlays visible row price without waiting for HTTP refetch
    act(() => {
      wsListeners.get("market.quotes")?.forEach((fn) =>
        fn({
          channel: "market.quotes",
          type: "quote_update",
          payload: { ts_code: "300308.SZ", price: 164.25, change_pct: 9.61, amount: 56e8 },
          ts: "2026-12-12T10:15:03+08:00",
        }),
      );
    });
    expect(await screen.findByText("164.25")).toBeTruthy();
    expect(snapshotCalls).toBe(1);

    // 2. Full-market 10s snapshot_updated triggers silent refetch of latest globally sorted page
    act(() => {
      wsListeners.get("market.stock_list")?.forEach((fn) =>
        fn({
          channel: "market.stock_list",
          type: "snapshot_updated",
          payload: { version: 2 },
          ts: "2026-12-12T10:15:10+08:00",
        }),
      );
    });
    expect(await screen.findByText("165.00")).toBeTruthy();
    expect(snapshotCalls).toBeGreaterThanOrEqual(2);
  });
});
