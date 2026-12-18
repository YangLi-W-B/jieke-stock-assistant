import React, { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { RefreshCw, Search } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import type { DataEnvelope, DragonTigerRecord } from "../../shared/types/domain";
import { DegradedBanner } from "../../shared/ui/DegradedBanner";
import { LhbDailyTable } from "./LhbDailyTable";
import { InstStatsPanel } from "./InstStatsPanel";
import { SeatExplorerDrawer } from "./SeatExplorerDrawer";

export const LhbPage: React.FC = () => {
  const navigate = useNavigate();
  const [tradeDate, setTradeDate] = useState("");
  const [statsDays, setStatsDays] = useState(5);
  const [seatSearchInput, setSeatSearchInput] = useState("");
  const [activeSeatQuery, setActiveSeatQuery] = useState<string | null>(null);

  const dailyQuery = useQuery({
    queryKey: ["lhb", "daily", tradeDate],
    queryFn: () =>
      apiRequest<DataEnvelope<DragonTigerRecord[]>>(
        tradeDate ? `/api/lhb/daily?trade_date=${encodeURIComponent(tradeDate)}` : "/api/lhb/daily"
      ),
  });

  const statsQuery = useQuery({
    queryKey: ["lhb", "stats", statsDays],
    queryFn: () =>
      apiRequest<{
        days: number;
        institutions: Array<{ ts_code: string; name: string; appearances: number; inst_net_buy: number; latest_date: string }>;
        hot_money: Array<{ ts_code: string; name: string; tags: string[]; net_buy: number; latest_date: string }>;
      }>(`/api/lhb/stats/institutions?days=${statsDays}`),
  });

  const resolvedDate = dailyQuery.data?.data?.[0]?.trade_date ?? "";

  const handleSeatSearch = (e: React.FormEvent) => {
    e.preventDefault();
    const q = seatSearchInput.trim();
    if (q) setActiveSeatQuery(q);
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-[15px] font-semibold t-strong">龙虎榜与游资席位</h1>
          <p className="text-[11px] t-muted">
            追踪每日机构净买、知名游资席位合力与历史次日溢价表现
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <input
            type="date"
            value={tradeDate || resolvedDate}
            onChange={(e) => setTradeDate(e.target.value)}
            className="t-subtle px-2.5 py-1.5 text-xs mono"
            title="选择交易日期（默认最近有榜单交易日）"
          />
          <form onSubmit={handleSeatSearch} className="relative flex items-center gap-1">
            <Search className="w-3.5 h-3.5 t-muted absolute left-2.5" />
            <input
              value={seatSearchInput}
              onChange={(e) => setSeatSearchInput(e.target.value)}
              placeholder="反查席位如 章盟主 / 机构..."
              className="t-subtle pl-8 pr-2.5 py-1.5 text-xs w-[195px] focus:outline-none"
            />
            <button type="submit" className="t-btn-soft px-2.5 py-1.5 text-xs">
              反查
            </button>
          </form>
          <button
            onClick={() => {
              dailyQuery.refetch();
              statsQuery.refetch();
            }}
            className="t-btn-soft px-2.5 py-1.5 text-xs flex items-center gap-1"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${dailyQuery.isFetching ? "animate-spin" : ""}`} />
            <span>刷新</span>
          </button>
        </div>
      </div>

      <DegradedBanner
        isDegraded={Boolean(dailyQuery.data?.is_degraded)}
        reason={dailyQuery.data?.degraded_reason}
        onOpenSettings={() => navigate("/settings?tab=providers")}
      />

      {dailyQuery.isLoading ? (
        <div className="t-card p-8 text-center text-xs t-muted animate-pulse">正在载入每日龙虎榜...</div>
      ) : (
        <LhbDailyTable records={dailyQuery.data?.data ?? []} onSelectSeat={setActiveSeatQuery} />
      )}

      <InstStatsPanel
        days={statsDays}
        onDaysChange={setStatsDays}
        institutions={statsQuery.data?.institutions ?? []}
        hotMoney={statsQuery.data?.hot_money ?? []}
        onSelectSeat={setActiveSeatQuery}
      />

      <SeatExplorerDrawer seatQuery={activeSeatQuery} onClose={() => setActiveSeatQuery(null)} />
    </div>
  );
};
