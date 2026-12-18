import type { MarketDataStatus } from "../../shared/types/domain";

const statusLabels: Record<MarketDataStatus["state"], string> = {
  live: "实时",
  dated: "",
  previous: "上一交易日",
  delayed: "行情延迟",
  estimated: "样本估算",
  partial: "部分覆盖",
  unknown_date: "日期未确认",
  missing: "暂无数据",
};

/**
 * Clean, user-facing freshness label without noisy internal provider tags (archive:ths / sina / tencent).
 */
export function marketDataLabel(status?: MarketDataStatus | null): string {
  if (!status) return "";
  if (status.state === "missing") return statusLabels.missing;

  const timePart = status.quote_time?.replace("T", " ").slice(0, 19) || status.trade_date || "";
  const label = statusLabels[status.state];
  return [label, timePart].filter(Boolean).join(" · ");
}
