import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MarkdownRenderer } from "../MarkdownRenderer";
import { AiRibbon } from "../../../features/market/AiRibbon";

const mockApi = vi.fn();

vi.mock("../../../shared/api/client", () => ({
  apiRequest: (...args: unknown[]) => mockApi(...args),
  formatPct: (v?: number | null) => (v == null ? "--" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`),
  formatYuan: (v?: number | null) => (v == null ? "--" : `${(v / 1e8).toFixed(2)}亿`),
}));

vi.mock("../../../shared/api/wsClient", () => ({
  wsClient: {
    subscribe: vi.fn(() => () => {}),
    cancel: vi.fn(),
  },
}));

describe("MarkdownRenderer & AiRibbon", () => {
  it("renders GFM tables, headings, blockquotes, and escapes raw HTML safely", () => {
    const sample = [
      "## 一、情绪定调与仓位建议",
      "",
      "**定调：分歧退潮**",
      "",
      "> 数据局限：资金流为缓存快照",
      "",
      "| 指数 | 收盘 | 涨跌 |",
      "| --- | --- | --- |",
      "| 上证指数 | 3629.10 | -0.65% |",
      "",
      "<script>window.__xss = 1;</script><img src=x onerror=alert(1)>",
    ].join("\n");

    const { container } = render(<MarkdownRenderer content={sample} />);
    expect(container.querySelector("h2")?.textContent).toContain("情绪定调与仓位建议");
    expect(container.querySelector("strong")?.textContent).toContain("分歧退潮");
    expect(container.querySelector("blockquote")?.textContent).toContain("资金流为缓存快照");
    expect(container.querySelector("table")).toBeTruthy();
    expect(container.querySelectorAll("td").length).toBe(3);
    // Strict XSS protection: no script or img elements injected from raw HTML
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
  });

  it("renders Market AI Pulse report via MarkdownRenderer, supports full-height toggle, and shows truncation notice", async () => {
    mockApi.mockResolvedValueOnce({
      run_id: "run_mkt_1",
      output: "## 核心研判\n\n| 指数 | 涨跌 |\n| --- | --- |\n| 上证 | -0.65% |",
      truncated: true,
    });

    const { container } = render(<AiRibbon overview={null} sectors={[]} />);
    fireEvent.click(screen.getByRole("button", { name: /AI 深度研判/ }));

    await waitFor(() => expect(container.querySelector("table")).toBeTruthy());
    expect(screen.getByText(/长度上限/)).toBeTruthy();

    const toggleBtn = screen.getByRole("button", { name: /展开全文/ });
    fireEvent.click(toggleBtn);
    expect(screen.getByRole("button", { name: /紧凑高度/ })).toBeTruthy();
  });
});
