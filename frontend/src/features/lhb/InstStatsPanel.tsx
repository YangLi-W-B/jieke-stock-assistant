import React from "react";
import { formatYuan } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";

interface Props {
  days: number;
  onDaysChange: (d: number) => void;
  institutions: Array<{
    ts_code: string;
    name: string;
    appearances: number;
    inst_net_buy: number;
    latest_date: string;
  }>;
  hotMoney: Array<{
    ts_code: string;
    name: string;
    tags: string[];
    net_buy: number;
    latest_date: string;
  }>;
  onSelectSeat: (q: string) => void;
}

export const InstStatsPanel: React.FC<Props> = ({
  days,
  onDaysChange,
  institutions,
  hotMoney,
  onSelectSeat,
}) => {
  const openStockDrawer = useUiStore((s) => s.openStockDrawer);

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
      <div className="t-card p-3 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h2 className="text-[13px] font-semibold t-strong">近 {days} 日机构净买汇总</h2>
            <p className="text-[11px] t-muted">追踪连续获机构专用席位净买入的核心趋势股</p>
          </div>
          <div className="flex items-center gap-1 p-0.5 rounded-lg" style={{ background: "var(--t-elevated)" }}>
            {[3, 5, 10].map((d) => (
              <button
                key={d}
                onClick={() => onDaysChange(d)}
                className={`px-2 py-0.5 rounded text-[11px] ${
                  days === d ? "t-btn-primary" : "t-muted hover:t-strong"
                }`}
              >
                {d}日
              </button>
            ))}
          </div>
        </div>

        {institutions.length === 0 ? (
          <div className="t-subtle py-6 text-center text-xs t-muted">暂无机构净买汇总记录</div>
        ) : (
          <div className="space-y-1.5">
            {institutions.slice(0, 8).map((item) => (
              <button
                key={item.ts_code}
                onClick={() => openStockDrawer(item.ts_code, "lhb", item.name)}
                className="w-full t-subtle px-2.5 py-2 flex items-center justify-between gap-2 hover:border-white/20 transition"
              >
                <div className="text-left">
                  <span className="text-xs font-medium t-strong">{item.name}</span>
                  <span className="mono text-[10px] t-muted ml-1.5">{item.ts_code}</span>
                  <span className="t-badge-accent px-1.5 py-0.2 rounded text-[10px] ml-2">
                    {item.appearances}次上榜
                  </span>
                </div>
                <span className={`mono text-xs font-semibold ${item.inst_net_buy >= 0 ? "t-up" : "t-down"}`}>
                  {formatYuan(item.inst_net_buy)}
                </span>
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="t-card p-3 space-y-2.5">
        <div>
          <h2 className="text-[13px] font-semibold t-strong">知名游资合买榜</h2>
          <p className="text-[11px] t-muted">点击游资标签即可反查该席位近 30 日历史操作与次日胜率</p>
        </div>
        {hotMoney.length === 0 ? (
          <div className="t-subtle py-6 text-center text-xs t-muted">暂无知名游资合买记录</div>
        ) : (
          <div className="space-y-1.5">
            {hotMoney.slice(0, 8).map((item) => (
              <div
                key={item.ts_code}
                onClick={() => openStockDrawer(item.ts_code, "lhb", item.name)}
                className="t-subtle px-2.5 py-2 flex items-center justify-between gap-2 cursor-pointer hover:border-white/20 transition"
              >
                <div className="min-w-0 flex flex-wrap items-center gap-1.5">
                  <span className="text-xs font-medium t-strong">{item.name}</span>
                  {item.tags.map((t) => (
                    <button
                      key={t}
                      onClick={(e) => {
                        e.stopPropagation();
                        onSelectSeat(t);
                      }}
                      className="t-badge-up px-1.5 py-0.2 rounded text-[10px]"
                    >
                      {t}
                    </button>
                  ))}
                </div>
                <span className={`mono text-xs font-semibold shrink-0 ${item.net_buy >= 0 ? "t-up" : "t-down"}`}>
                  {formatYuan(item.net_buy)}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
