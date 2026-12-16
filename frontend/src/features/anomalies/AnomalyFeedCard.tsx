import React, { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { BellRing, Radar, SlidersHorizontal, Sparkles } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { wsClient } from "../../shared/api/wsClient";
import { useUiStore } from "../../shared/store/useUiStore";
import type { AnomalyEvent } from "../../shared/types/domain";
import { AnomalyRuleModal } from "./AnomalyRuleModal";

const SEVERITY_STYLE: Record<string, string> = {
  HIGH: "t-badge-up",
  WARN: "t-badge-warn",
  INFO: "t-badge-accent",
};

export const AnomalyFeedCard: React.FC = () => {
  const [scope, setScope] = useState<"ALL" | "WATCHLIST">("ALL");
  const [ruleModalOpen, setRuleModalOpen] = useState(false);
  const [liveEvents, setLiveEvents] = useState<AnomalyEvent[]>([]);
  const [attributingId, setAttributingId] = useState<string | null>(null);
  const [attributions, setAttributions] = useState<Record<string, string>>({});
  const [scanning, setScanning] = useState(false);

  const openStockDrawer = useUiStore((s) => s.openStockDrawer);
  const showToast = useUiStore((s) => s.showToast);

  const query = useQuery({
    queryKey: ["anomalies", scope],
    queryFn: () =>
      apiRequest<{ scope: string; items: AnomalyEvent[] }>(
        `/api/anomalies?scope=${scope}&limit=25`
      ),
    refetchInterval: 30_000,
  });

  const watchlistQuery = useQuery({
    queryKey: ["watchlist"],
    queryFn: () => apiRequest<{ items: Array<{ ts_code: string }> }>("/api/watchlist"),
    enabled: scope === "WATCHLIST",
  });

  useEffect(() => {
    const unsub = wsClient.subscribe("anomaly.alert", (msg) => {
      if (msg.type === "anomaly_event" && msg.payload && typeof msg.payload.event_id === "string") {
        const ev = msg.payload as unknown as AnomalyEvent;
        setLiveEvents((prev) => [ev, ...prev.filter((x) => x.event_id !== ev.event_id)].slice(0, 20));
        showToast(`异动提醒：${ev.summary.slice(0, 42)}`);
      }
    });
    return () => unsub();
  }, [showToast]);

  const mergedEvents = React.useMemo(() => {
    const wlSet =
      scope === "WATCHLIST"
        ? new Set((watchlistQuery.data?.items ?? []).map((x) => x.ts_code))
        : null;
    const map = new Map<string, AnomalyEvent>();
    for (const e of query.data?.items ?? []) {
      map.set(e.event_id, e);
    }
    for (const e of liveEvents) {
      if (wlSet && (!e.ts_code || !wlSet.has(e.ts_code))) continue;
      if (!map.has(e.event_id)) map.set(e.event_id, e);
    }
    return Array.from(map.values())
      .sort((a, b) => b.triggered_at.localeCompare(a.triggered_at))
      .slice(0, 20);
  }, [liveEvents, query.data, scope, watchlistQuery.data]);

  const handleScanNow = async () => {
    setScanning(true);
    try {
      const res = await apiRequest<{ evaluated: number; triggered: AnomalyEvent[] }>(
        "/api/anomalies/evaluate",
        { method: "POST" }
      );
      showToast(`已扫描 ${res.evaluated} 只标的，新触发 ${res.triggered.length} 条异动`);
      query.refetch();
    } catch {
      showToast("扫描异动失败");
    } finally {
      setScanning(false);
    }
  };

  const handleAttribute = async (ev: AnomalyEvent) => {
    setAttributingId(ev.event_id);
    try {
      const res = await apiRequest<{ event_id: string; attribution: string }>(
        `/api/ai/anomaly-attribution/${encodeURIComponent(ev.event_id)}`,
        { method: "POST" }
      );
      setAttributions((prev) => ({ ...prev, [ev.event_id]: res.attribution }));
    } catch (err) {
      showToast(err instanceof Error ? err.message : "AI 归因失败，请先在系统设置配置大模型");
    } finally {
      setAttributingId(null);
    }
  };

  return (
    <div className="t-card p-3 flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <BellRing className="w-3.5 h-3.5" style={{ color: "var(--t-accent)" }} />
          <div>
            <h2 className="text-[13px] font-semibold t-strong">盘中异动提醒</h2>
            <p className="text-[11px] t-muted">实时捕获急拉急跌、封板炸板与自定义阈值信号</p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <div className="flex items-center gap-0.5 p-0.5 rounded-lg" style={{ background: "var(--t-elevated)" }}>
            {(
              [
                ["ALL", "全部"],
                ["WATCHLIST", "我的关注"],
              ] as const
            ).map(([k, lbl]) => (
              <button
                key={k}
                onClick={() => setScope(k)}
                className={`px-2 py-0.5 rounded text-[11px] ${
                  scope === k ? "t-btn-primary" : "t-muted hover:t-strong"
                }`}
              >
                {lbl}
              </button>
            ))}
          </div>
          <button
            onClick={handleScanNow}
            disabled={scanning}
            className="t-btn-soft px-2 py-1 text-[11px] flex items-center gap-1"
            title="立即扫描当前关注池异动"
          >
            <Radar className={`w-3.5 h-3.5 ${scanning ? "animate-spin" : ""}`} />
            <span>扫描</span>
          </button>
          <button
            onClick={() => setRuleModalOpen(true)}
            className="t-btn-soft px-2 py-1 text-[11px] flex items-center gap-1"
          >
            <SlidersHorizontal className="w-3.5 h-3.5" />
            <span>规则</span>
          </button>
        </div>
      </div>

      {mergedEvents.length === 0 ? (
        <div className="t-subtle py-6 px-3 text-center text-xs t-muted">
          当前暂无盘中异动事件，可点击「规则」添加价格/涨跌幅阈值，或点击「扫描」即时检测。
        </div>
      ) : (
        <div className="space-y-2 max-h-[290px] overflow-y-auto pr-1">
          {mergedEvents.map((ev) => {
            const attrText = attributions[ev.event_id] ?? ev.ai_attribution;
            const timeStr = ev.triggered_at ? ev.triggered_at.slice(11, 19) : "";
            return (
              <div key={ev.event_id} className="t-subtle p-2.5 space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span className={`px-1.5 py-0.2 rounded text-[10px] font-medium ${SEVERITY_STYLE[ev.severity] ?? "t-badge-accent"}`}>
                      {ev.severity === "HIGH" ? "高" : ev.severity === "WARN" ? "中" : "低"}
                    </span>
                    {ev.ts_code ? (
                      <button
                        onClick={() => openStockDrawer(ev.ts_code!, "chips", ev.name)}
                        className="text-xs font-semibold t-strong hover:underline truncate"
                      >
                        {ev.name} <span className="mono text-[10px] t-muted">{ev.ts_code}</span>
                      </button>
                    ) : (
                      <span className="text-xs font-semibold t-strong">{ev.name}</span>
                    )}
                    <span className="mono text-[10px] t-muted">{timeStr}</span>
                  </div>

                  <button
                    onClick={() => handleAttribute(ev)}
                    disabled={attributingId === ev.event_id}
                    className="t-btn-soft px-2 py-0.5 text-[11px] flex items-center gap-1 shrink-0 disabled:opacity-50"
                  >
                    <Sparkles className="w-3 h-3" style={{ color: "var(--t-accent)" }} />
                    <span>{attributingId === ev.event_id ? "归因中..." : "AI 归因"}</span>
                  </button>
                </div>

                <div className="text-xs t-strong leading-snug">{ev.summary}</div>

                {attrText && (
                  <div className="t-accent-box px-2.5 py-2 text-[11px] leading-relaxed whitespace-pre-wrap t-strong">
                    {attrText}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      <AnomalyRuleModal open={ruleModalOpen} onClose={() => setRuleModalOpen(false)} />
    </div>
  );
};
