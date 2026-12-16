import React, { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { LayoutGrid, RefreshCw, Rows3 } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { wsClient } from "../../shared/api/wsClient";
import { useUiStore } from "../../shared/store/useUiStore";
import type {
  DataEnvelope,
  LimitUpItem,
  MarketFundFlowData,
  MarketOverview,
  RealtimeQuote,
  SectorQuote,
  SectorRotationResponse,
  WatchlistItem,
} from "../../shared/types/domain";
import { DegradedBanner } from "../../shared/ui/DegradedBanner";
import { MarketTape } from "./MarketTape";
import { AiRibbon } from "./AiRibbon";
import { SectorHeatmap } from "./SectorHeatmap";
import { SectorRotationMatrix } from "./SectorRotationMatrix";
import { FundFlowPanel } from "./FundFlowPanel";
import { LimitUpLadder } from "./LimitUpLadder";
import { WatchlistCard } from "./WatchlistCard";
import { AnomalyFeedCard } from "../anomalies/AnomalyFeedCard";

export const MarketOverviewPage: React.FC = () => {
  const navigate = useNavigate();
  const layout = useUiStore((s) => s.layout);
  const setLayout = useUiStore((s) => s.setLayout);

  const [sectorType, setSectorType] = useState<"CONCEPT" | "INDUSTRY">("CONCEPT");
  const [liveOverview, setLiveOverview] = useState<MarketOverview | null>(null);
  const [liveQuotes, setLiveQuotes] = useState<Record<string, RealtimeQuote>>({});
  const forceRefreshRef = React.useRef(false);

  const consumeForceParam = (prefix: string) => (forceRefreshRef.current ? `${prefix}force_refresh=true` : "");

  const overviewQuery = useQuery({
    queryKey: ["market", "overview"],
    queryFn: () => apiRequest<DataEnvelope<MarketOverview>>(`/api/market/overview${consumeForceParam("?")}`),
    refetchInterval: 30_000,
  });

  const sectorsQuery = useQuery({
    queryKey: ["market", "sectors", sectorType],
    queryFn: () =>
      apiRequest<DataEnvelope<SectorQuote[]>>(
        `/api/market/sectors?type=${sectorType}${consumeForceParam("&")}`
      ),
    refetchInterval: 45_000,
  });

  const rotationQuery = useQuery({
    queryKey: ["market", "rotation", sectorType],
    queryFn: () => apiRequest<SectorRotationResponse>(`/api/market/rotation?type=${sectorType}&days=5`),
    refetchInterval: 60_000,
  });

  const fundFlowQuery = useQuery({
    queryKey: ["market", "fund-flow"],
    queryFn: () => apiRequest<DataEnvelope<MarketFundFlowData>>(`/api/market/fund-flow${consumeForceParam("?")}`),
    refetchInterval: 45_000,
  });

  const limitUpQuery = useQuery({
    queryKey: ["market", "limit-ups"],
    queryFn: () => apiRequest<DataEnvelope<LimitUpItem[]>>(`/api/market/limit-ups${consumeForceParam("?")}`),
    refetchInterval: 45_000,
  });

  const watchlistQuery = useQuery({
    queryKey: ["watchlist"],
    queryFn: () => apiRequest<{ groups: string[]; items: WatchlistItem[] }>("/api/watchlist"),
    refetchInterval: 30_000,
  });

  const watchlistCodes = useMemo(
    () => Array.from(new Set((watchlistQuery.data?.items ?? []).map((i) => i.ts_code))),
    [watchlistQuery.data]
  );

  useEffect(() => {
    const unsubOverview = wsClient.subscribe("market.overview", (msg) => {
      if (msg.type === "overview_update" && msg.payload && typeof msg.payload.data === "object" && msg.payload.data !== null) {
        setLiveOverview(msg.payload.data as MarketOverview);
      } else if (msg.type === "snapshot" && msg.payload && "indices" in msg.payload) {
        setLiveOverview(msg.payload as unknown as MarketOverview);
      }
    });
    return () => unsubOverview();
  }, []);

  const codesKey = watchlistCodes.join(",");
  useEffect(() => {
    if (!watchlistCodes.length) return;
    const unsubQuotes = wsClient.subscribe(
      "market.quotes",
      (msg) => {
        if (msg.type === "quote_update" && msg.payload && typeof msg.payload.ts_code === "string") {
          const q = msg.payload as unknown as RealtimeQuote;
          setLiveQuotes((prev) => ({ ...prev, [q.ts_code]: q }));
        } else if (msg.type === "batch" && Array.isArray(msg.payload?.items)) {
          setLiveQuotes((prev) => {
            const next = { ...prev };
            for (const q of msg.payload.items as RealtimeQuote[]) {
              if (q?.ts_code) next[q.ts_code] = q;
            }
            return next;
          });
        }
      },
      watchlistCodes
    );
    return () => unsubQuotes();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [codesKey]);

  const overview = liveOverview ?? overviewQuery.data?.data ?? null;
  const sectors = sectorsQuery.data?.data ?? [];
  const limitUps = limitUpQuery.data?.data ?? [];
  const fundFlow = fundFlowQuery.data?.data ?? null;

  const degradedReasons = [
    overviewQuery.data?.is_degraded ? overviewQuery.data.degraded_reason : null,
    sectorsQuery.data?.is_degraded ? sectorsQuery.data.degraded_reason : null,
    fundFlowQuery.data?.is_degraded ? fundFlowQuery.data.degraded_reason : null,
    limitUpQuery.data?.is_degraded ? limitUpQuery.data.degraded_reason : null,
  ].filter(Boolean) as string[];
  const isDegraded =
    Boolean(overviewQuery.data?.is_degraded) ||
    Boolean(sectorsQuery.data?.is_degraded) ||
    Boolean(fundFlowQuery.data?.is_degraded) ||
    Boolean(limitUpQuery.data?.is_degraded);

  const handleRefreshAll = () => {
    forceRefreshRef.current = true;
    Promise.allSettled([
      overviewQuery.refetch(),
      sectorsQuery.refetch(),
      rotationQuery.refetch(),
      fundFlowQuery.refetch(),
      limitUpQuery.refetch(),
      watchlistQuery.refetch(),
    ]).finally(() => {
      forceRefreshRef.current = false;
    });
  };

  return (
    <div className={layout === "compact" ? "space-y-3" : "space-y-4"}>
      {/* Top utility header */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-[15px] font-semibold t-strong">A 股盘面驾驶舱</h1>
          <p className="text-[11px] t-muted">
            实时追踪大盘脉搏、板块轮动、主力资金与自选标的
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="flex items-center gap-0.5 p-0.5 rounded-lg" style={{ background: "var(--t-elevated)" }}>
            <button
              onClick={() => setLayout("compact")}
              className={`px-2 py-1 rounded-md text-[11px] flex items-center gap-1 transition ${
                layout === "compact" ? "t-btn-primary" : "t-muted hover:t-strong"
              }`}
            >
              <Rows3 className="w-3.5 h-3.5" />
              <span>紧凑盯盘</span>
            </button>
            <button
              onClick={() => setLayout("editorial")}
              className={`px-2 py-1 rounded-md text-[11px] flex items-center gap-1 transition ${
                layout === "editorial" ? "t-btn-primary" : "t-muted hover:t-strong"
              }`}
            >
              <LayoutGrid className="w-3.5 h-3.5" />
              <span>舒展阅读</span>
            </button>
          </div>
          <button
            onClick={handleRefreshAll}
            className="t-btn-soft px-2.5 py-1.5 text-xs flex items-center gap-1.5"
            title="立即刷新盘面数据"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${overviewQuery.isFetching ? "animate-spin" : ""}`} />
            <span>刷新</span>
          </button>
        </div>
      </div>

      <DegradedBanner
        isDegraded={isDegraded}
        reason={degradedReasons[0] ?? null}
        onOpenSettings={() => navigate("/settings?tab=providers")}
      />

      <MarketTape overview={overview} layout={layout} loading={overviewQuery.isLoading} />

      <AiRibbon overview={overview} sectors={sectors} sectorStatus={sectorsQuery.data?.market_status} />

      {layout === "compact" ? (
        <>
          <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
            <div className="xl:col-span-7">
              <SectorHeatmap
                sectors={sectors}
                sectorType={sectorType}
                onSectorTypeChange={setSectorType}
                height={290}
                status={sectorsQuery.data?.market_status}
              />
            </div>
            <div className="xl:col-span-5">
              <FundFlowPanel fundFlow={fundFlow} />
            </div>
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
            <div className="xl:col-span-5">
              <LimitUpLadder items={limitUps} compact={true} status={limitUpQuery.data?.pool_status} />
            </div>
            <div className="xl:col-span-7">
              <SectorRotationMatrix rotation={rotationQuery.data ?? null} />
            </div>
          </div>

          <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
            <div className="xl:col-span-7">
              <WatchlistCard
                groups={watchlistQuery.data?.groups ?? ["核心主线", "打板观察", "波段持仓"]}
                items={watchlistQuery.data?.items ?? []}
                liveQuotes={liveQuotes}
              />
            </div>
            <div className="xl:col-span-5">
              <AnomalyFeedCard />
            </div>
          </div>
        </>
      ) : (
        <>
          <SectorHeatmap
            sectors={sectors}
            sectorType={sectorType}
            onSectorTypeChange={setSectorType}
            height={340}
            status={sectorsQuery.data?.market_status}
          />
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
            <FundFlowPanel fundFlow={fundFlow} />
            <LimitUpLadder items={limitUps} compact={false} status={limitUpQuery.data?.pool_status} />
          </div>
          <SectorRotationMatrix rotation={rotationQuery.data ?? null} />
          <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
            <div className="xl:col-span-7">
              <WatchlistCard
                groups={watchlistQuery.data?.groups ?? ["核心主线", "打板观察", "波段持仓"]}
                items={watchlistQuery.data?.items ?? []}
                liveQuotes={liveQuotes}
              />
            </div>
            <div className="xl:col-span-5">
              <AnomalyFeedCard />
            </div>
          </div>
        </>
      )}
    </div>
  );
};
