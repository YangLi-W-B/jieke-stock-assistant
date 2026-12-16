import { render, screen, fireEvent } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import { LhbDailyTable } from "../LhbDailyTable";
import type { DragonTigerRecord } from "../../../shared/types/domain";

const sampleRecords: DragonTigerRecord[] = [
  {
    ts_code: "300308.SZ",
    name: "中际旭创",
    trade_date: "2026-12-10",
    close: 162.8,
    change_pct: 8.64,
    reason: "日涨幅偏离值达7%",
    buy_total: 3.2e8,
    sell_total: 1.1e8,
    net_buy: 2.1e8,
    inst_net_buy: 1.7e8,
    seats: [
      { direction: "BUY", seat_name: "机构专用", seat_tag: "机构", buy_amount: 1.8e8, sell_amount: 0.1e8, net_amount: 1.7e8 },
      { direction: "BUY", seat_name: "国泰君安上海江苏路营业部", seat_tag: "章盟主", buy_amount: 1.4e8, sell_amount: 0, net_amount: 1.4e8 },
    ],
  },
];

describe("LhbDailyTable", () => {
  it("renders tagged seats, expands top-5 breakdown, and triggers seat lookup", () => {
    const onSelectSeat = vi.fn();
    render(<LhbDailyTable records={sampleRecords} onSelectSeat={onSelectSeat} />);

    expect(screen.getByText("中际旭创")).toBeTruthy();
    expect(screen.getByText("榜单日期 2026-12-10")).toBeTruthy();
    expect(screen.getByText(/共 1 只上榜 · 已载入席位 1 只/)).toBeTruthy();
    expect(screen.getByText("章盟主")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /展开席位/ }));
    expect(screen.getByText("国泰君安上海江苏路营业部")).toBeTruthy();

    fireEvent.click(screen.getByText("国泰君安上海江苏路营业部"));
    expect(onSelectSeat).toHaveBeenCalledWith("国泰君安上海江苏路营业部");
  });
});
