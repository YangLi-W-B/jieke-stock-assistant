import React from "react";

interface Props {
  isDegraded: boolean;
  reason?: string | null;
  onOpenSettings: () => void;
}

function friendlyReason(reason?: string | null): string {
  if (!reason) return "";
  if (reason.includes("derived_from_quotes")) return "（已启用实时行情本地推演）";
  if (reason.includes("etf_only_fallback")) return "（板块主力流已降级，保留核心 ETF 实时追踪）";
  if (reason.includes("cooldown")) return "（首选源短暂冷却，已自动切换至备用源）";
  return "（已自动切换至备用数据源）";
}

export const DegradedBanner: React.FC<Props> = ({ isDegraded, reason, onOpenSettings }) => {
  if (!isDegraded) return null;
  return (
    <div
      className="t-badge-warn rounded-lg px-3 py-1.5 text-xs flex flex-wrap items-center justify-between gap-2"
      title={reason ?? undefined}
    >
      <span>
        <strong>数据降级提示：</strong>当前部分盘面数据已自动切换至备用行情推导或最近缓存
        {friendlyReason(reason)}。
      </span>
      <button onClick={onOpenSettings} className="underline font-medium hover:opacity-80">
        检查数据源设置
      </button>
    </div>
  );
};
