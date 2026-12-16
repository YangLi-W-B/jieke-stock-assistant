import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { WorkflowPage } from "../WorkflowPage";

if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
}

vi.mock("../../../shared/api/wsClient", () => ({
  wsClient: {
    subscribe: vi.fn(() => () => {}),
    cancel: vi.fn(),
  },
}));

const mockApi = vi.fn(async (path: string, init?: RequestInit) => {
  if (path === "/api/workflows" && init?.method === "POST") {
    const body = JSON.parse(String(init.body || "{}"));
    return {
      workflow: {
        workflow_id: body.workflow_id || "wf_saved",
        name: body.name,
        description: body.description || "",
        category: "custom",
        is_template: false,
        version: 2,
        graph: body.graph,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-02-01T01:00:00Z",
      },
      layers: [],
    };
  }
  if (path === "/api/workflows") {
    return {
      items: [
        {
          workflow_id: "tpl_pre_market_brief",
          name: "盘前早报流",
          description: "盘前多 Agent 协同",
          category: "pre_market",
          is_template: true,
          version: 1,
          graph: {
            nodes: [{ id: "t1", type: "trigger", label: "盘前触发", position: { x: 0, y: 0 }, config: {} }],
            edges: [],
          },
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        },
        {
          workflow_id: "tpl_post_market_review",
          name: "盘后全维复盘与选股流",
          description: "盘后辩论复盘",
          category: "post_market",
          is_template: true,
          version: 1,
          graph: { nodes: [], edges: [] },
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        },
      ],
    };
  }
  if (path === "/api/agents") return { items: [] };
  if (path === "/api/screener/strategies") return { items: [] };
  if (path.startsWith("/api/workflows/runs")) {
    return { items: [] };
  }
  if (path.startsWith("/api/workflows/reports")) {
    return {
      items: [
        {
          report_id: "rep_demo_1",
          workflow_id: "tpl_pre_market_brief",
          run_id: "wfr_1",
          title: "Alpha·A 盘前早报 · 算力主线跟踪",
          category: "pre_market",
          summary: "情绪回暖，算力与国产芯片领涨。",
          content_markdown: "## 盘前早报\n情绪回暖。",
          related_codes: ["300308.SZ"],
          created_at: "2026-02-01T00:50:00Z",
        },
      ],
    };
  }
  if (path.includes("/run") && init?.method === "POST") {
    const body = JSON.parse(String(init.body || "{}"));
    return {
      run_id: body.run_id || "wfr_new",
      workflow_id: "tpl_pre_market_brief",
      workflow_name: "盘前早报流",
      status: "COMPLETED",
      node_states: {},
      final_output: "早报生成完成",
      created_at: "2026-02-01T01:00:00Z",
    };
  }
  return {};
});

vi.mock("../../../shared/api/client", () => ({
  apiRequest: (...args: unknown[]) => mockApi(...(args as [string, RequestInit?])),
}));

describe("WorkflowPage", () => {
  it("lists built-in templates, triggers scoped run, and opens archived reports drawer", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <WorkflowPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("盘前早报流")).toBeTruthy();
    expect(screen.getByText("盘后全维复盘与选股流")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /运行记录与研报/ }));
    expect(await screen.findByText("Alpha·A 盘前早报 · 算力主线跟踪")).toBeTruthy();
    expect(screen.getByRole("button", { name: "关闭运行记录与研报" })).toBeTruthy();

    // Pressing Escape closes the trace drawer
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByText("Alpha·A 盘前早报 · 算力主线跟踪")).toBeNull();
    });
  });

  it("auto-saves unsaved edits before running an existing workflow", async () => {
    mockApi.mockClear();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <WorkflowPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText("盘前早报流")).toBeTruthy();

    // Edit workflow name to mark canvas dirty, then click Run without manually clicking Save
    const nameInput = screen.getByPlaceholderText("工作流名称");
    fireEvent.change(nameInput, { target: { value: "盘前早报流·改" } });
    fireEvent.click(screen.getByRole("button", { name: /运行工作流/ }));

    await waitFor(() =>
      expect(mockApi).toHaveBeenCalledWith(
        "/api/workflows",
        expect.objectContaining({ method: "POST" }),
      ),
    );
    await waitFor(() =>
      expect(mockApi).toHaveBeenCalledWith(
        "/api/workflows/tpl_pre_market_brief/run",
        expect.objectContaining({ method: "POST" }),
      ),
    );
  });
});
