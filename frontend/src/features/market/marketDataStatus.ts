import type { MarketDataStatus } from "../../shared/types/domain";

const statusLabels: Record<MarketDataStatus["state"], string> = {
  live: "实时",
  dated: "交易日数据",
  previous: "上一交易日或更早",
  delayed: "行情延迟",
  estimated: "样本估算",
  partial: "部分数据",
  unknown_date: "日期未验证",
  missing: "暂无数据",
};

export function marketDataLabel(status?: MarketDataStatus | null): string {
  if (!status) return "";
  if (status.state === "missing") return statusLabels.missing;

  const coverage = status.covered != null && status.total != null ? `${status.covered}/${status.total}` : "";
  return [
    statusLabels[status.state],
    status.quote_time?.replace("T", " ").slice(0, 19) || status.trade_date,
    coverage,
    status.source,
  ].filter(Boolean).join(" · ");
}
