import React, { useMemo, useState } from "react";
import type { EChartsCoreOption } from "echarts";
import { ArrowRight, Search } from "lucide-react";
import { formatPct, formatYuan } from "../../shared/api/client";
import type { MarketFundFlowData } from "../../shared/types/domain";
import { useUiStore } from "../../shared/store/useUiStore";
import { EChartBox } from "../../shared/ui/EChartBox";
import { marketDataLabel } from "./marketDataStatus";

interface Props {
  fundFlow: MarketFundFlowData | null;
  loading?: boolean;
  /** "overview" shows concise core card; "full" shows institutional Fund Flow + full 44-ETF research terminal */
  mode?: "overview" | "full";
  onViewAll?: () => void;
}

type EtfGroup = "ALL" | "BROAD" | "TECH" | "SECTOR" | "CONSUMER" | "GLOBAL" | "BOND";
type EtfSortKey = "default" | "change_pct" | "amount" | "amplitude";

const ETF_GROUP_BY_CODE: Record<string, Exclude<EtfGroup, "ALL">> = {
  "510300.SH": "BROAD",
  "510500.SH": "BROAD",
  "512100.SH": "BROAD",
  "563300.SH": "BROAD",
  "588000.SH": "BROAD",
  "159915.SZ": "BROAD",
  "159949.SZ": "BROAD",
  "510050.SH": "BROAD",
  "510880.SH": "BROAD",
  "588200.SH": "TECH",
  "512480.SH": "TECH",
  "159995.SZ": "TECH",
  "515880.SH": "TECH",
  "159819.SZ": "TECH",
  "562500.SH": "TECH",
  "515000.SH": "TECH",
  "159869.SZ": "TECH",
  "512980.SH": "TECH",
  "512000.SH": "SECTOR",
  "512880.SH": "SECTOR",
  "512800.SH": "SECTOR",
  "512660.SH": "SECTOR",
  "515030.SH": "SECTOR",
  "159755.SZ": "SECTOR",
  "515790.SH": "SECTOR",
  "516160.SH": "SECTOR",
  "512400.SH": "SECTOR",
  "515220.SH": "SECTOR",
  "515210.SH": "SECTOR",
  "512200.SH": "SECTOR",
  "512010.SH": "CONSUMER",
  "512170.SH": "CONSUMER",
  "159928.SZ": "CONSUMER",
  "512690.SH": "CONSUMER",
  "518880.SH": "GLOBAL",
  "513180.SH": "GLOBAL",
  "513050.SH": "GLOBAL",
  "513330.SH": "GLOBAL",
  "513060.SH": "GLOBAL",
  "513100.SH": "GLOBAL",
  "513500.SH": "GLOBAL",
  "511090.SH": "BOND",
  "511260.SH": "BOND",
  "511010.SH": "BOND",
};

const ETF_GROUP_LABEL: Record<Exclude<EtfGroup, "ALL">, string> = {
  BROAD: "宽基",
  TECH: "科技成长",
  SECTOR: "周期制造",
  CONSUMER: "医药消费",
  GLOBAL: "跨境/黄金",
  BOND: "国债固收",
};

const FULL_ETF_TABS: Array<{ id: EtfGroup; label: string }> = [
  { id: "ALL", label: "全部" },
  { id: "BROAD", label: "宽基" },
  { id: "TECH", label: "科技" },
  { id: "SECTOR", label: "周期制造" },
  { id: "CONSUMER", label: "医药消费" },
  { id: "GLOBAL", label: "跨境/黄金" },
  { id: "BOND", label: "国债" },
];

function calcAmplitude(high?: number | null, low?: number | null, preClose?: number | null): number | null {
  if (high == null || low == null || preClose == null || preClose <= 0) return null;
  return ((high - low) / preClose) * 100;
}

export const FundFlowPanel: React.FC<Props> = ({ fundFlow, loading = false, mode = "overview", onViewAll }) => {
  const openStockDrawer = useUiStore((s) => s.openStockDrawer);
  const [etfGroup, setEtfGroup] = useState<EtfGroup>("ALL");
  const [etfSort, setEtfSort] = useState<EtfSortKey>("default");
  const [etfSortDir, setEtfSortDir] = useState<"desc" | "asc">("desc");
  const [etfSearch, setEtfSearch] = useState("");
  const [etfView, setEtfView] = useState<"table" | "cards">("table");
  const [flowSearch, setFlowSearch] = useState("");

  const flows = fundFlow?.sector_flows ?? [];
  const etfs = fundFlow?.etfs ?? [];

  const validFlows = useMemo(
    () => flows.filter((row): row is { code: string; name: string; net_inflow: number } => row.net_inflow != null),
    [flows]
  );

  const flowStats = useMemo(() => {
    const inflows = validFlows.filter((r) => r.net_inflow > 0).sort((a, b) => b.net_inflow - a.net_inflow);
    const outflows = validFlows.filter((r) => r.net_inflow < 0).sort((a, b) => a.net_inflow - b.net_inflow);
    const sumIn = inflows.reduce((acc, r) => acc + r.net_inflow, 0);
    const sumOut = outflows.reduce((acc, r) => acc + r.net_inflow, 0);
    return { inflows, outflows, sumIn, sumOut, netTotal: sumIn + sumOut };
  }, [validFlows]);

  const filteredFlows = useMemo(() => {
    const q = flowSearch.trim().toLowerCase();
    if (!q) return validFlows;
    return validFlows.filter((f) => f.name.toLowerCase().includes(q));
  }, [validFlows, flowSearch]);

  const resolveGroup = (item: MarketFundFlowData["etfs"][number]): Exclude<EtfGroup, "ALL"> => {
    const raw = (item.category || ETF_GROUP_BY_CODE[item.ts_code] || "SECTOR") as Exclude<EtfGroup, "ALL">;
    return raw in ETF_GROUP_LABEL ? raw : "SECTOR";
  };

  const filteredEtfs = useMemo(() => {
    const q = etfSearch.trim().toLowerCase();
    const base = etfs.filter((item) => {
      if (etfGroup !== "ALL") {
        const g = resolveGroup(item);
        if (g !== etfGroup) {
          return false;
        }
      }
      if (q) {
        return item.name.toLowerCase().includes(q) || item.ts_code.toLowerCase().includes(q);
      }
      return true;
    });

    if (etfSort === "default") return base;
    return [...base].sort((a, b) => {
      let diff = 0;
      if (etfSort === "change_pct") {
        diff = (b.change_pct ?? -999) - (a.change_pct ?? -999);
      } else if (etfSort === "amount") {
        diff = (b.amount ?? -1) - (a.amount ?? -1);
      } else if (etfSort === "amplitude") {
        diff =
          (calcAmplitude(b.high, b.low, b.pre_close) ?? -1) -
          (calcAmplitude(a.high, a.low, a.pre_close) ?? -1);
      }
      return etfSortDir === "desc" ? diff : -diff;
    });
  }, [etfs, etfGroup, etfSort, etfSortDir, etfSearch, mode]);

  const etfSummary = useMemo(() => {
    const totalAmt = etfs.reduce((s, e) => s + (e.amount ?? 0), 0);
    const upCnt = etfs.filter((e) => (e.change_pct ?? 0) > 0).length;
    const downCnt = etfs.filter((e) => (e.change_pct ?? 0) < 0).length;
    const leader = [...etfs].sort((a, b) => (b.change_pct ?? -999) - (a.change_pct ?? -999))[0] ?? null;
    const topAmt = [...etfs].sort((a, b) => (b.amount ?? -1) - (a.amount ?? -1))[0] ?? null;
    const firstStatus = etfs.find((e) => e.market_status && e.market_status.state !== "missing")?.market_status ?? null;
    return { totalAmt, upCnt, downCnt, leader, topAmt, firstStatus };
  }, [etfs]);

  // Balanced bidirectional bar chart: Top N net inflows + Top N net outflows
  const flowChartOption = useMemo<EChartsCoreOption>(() => {
    const half = mode === "full" ? 10 : 5;
    const topIn = flowStats.inflows.slice(0, half);
    const topOut = flowStats.outflows.slice(0, half).reverse();
    const combined = [...topOut, ...topIn.reverse()];
    return {
      animation: false,
      grid: { left: 78, right: 24, top: 8, bottom: 20 },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        backgroundColor: "rgba(23,26,34,0.95)",
        borderColor: "rgba(255,255,255,0.12)",
        textStyle: { color: "#edf0f6", fontSize: 11 },
        formatter: (params: Array<{ name: string; value: number }>) => {
          const p = params[0];
          if (!p) return "";
          const sign = p.value >= 0 ? "+" : "";
          return `<strong>${p.name}</strong><br/>主力净流入：${sign}${formatYuan(p.value)}`;
        },
      },
      xAxis: {
        type: "value",
        splitLine: { lineStyle: { color: "rgba(131,139,156,0.13)" } },
        axisLabel: {
          color: "#838b9c",
          fontSize: 10,
          formatter: (v: number) => (Math.abs(v) >= 1e8 ? `${(v / 1e8).toFixed(0)}亿` : `${(v / 1e4).toFixed(0)}万`),
        },
      },
      yAxis: {
        type: "category",
        data: combined.map((i) => i.name),
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: "#bfc6d4", fontSize: 11 },
      },
      series: [
        {
          type: "bar",
          barWidth: mode === "full" ? 12 : 10,
          data: combined.map((i) => ({
            value: i.net_inflow,
            itemStyle: {
              color: i.net_inflow >= 0 ? "#df5a66" : "#34b588",
              borderRadius: i.net_inflow >= 0 ? [0, 3, 3, 0] : [3, 0, 0, 3],
            },
          })),
        },
      ],
    };
  }, [flowStats, mode]);

  const hasFlows = validFlows.length > 0;

  // ===================== OVERVIEW MODE (Compact Cockpit Card) =====================
  if (mode === "overview") {
    return (
      <div className="t-card p-3 flex flex-col gap-3 h-full">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-[13px] font-semibold t-strong">主力资金 & 核心 ETF</h2>
            <p className="text-[11px] t-muted">行业主力净流向 · 宽基与主线 ETF 实时追踪</p>
          </div>
          {onViewAll && (
            <button
              type="button"
              onClick={onViewAll}
              className="t-btn-soft px-2 py-1 text-[11px] inline-flex items-center gap-1"
            >
              <span>完整资金与 {etfs.length} 只 ETF</span>
              <ArrowRight className="w-3 h-3" />
            </button>
          )}
        </div>

        {loading && !hasFlows ? (
          <div className="h-[195px] t-subtle flex items-center justify-center text-xs t-muted animate-pulse">
            正在载入行业主力资金流向...
          </div>
        ) : hasFlows ? (
          <div className="space-y-1">
            <div className="flex items-center justify-between text-[11px]">
              <span className="t-muted">
                行业主力净流入 Top 5 / 净流出 Top 5（共 {validFlows.length} 行业）
              </span>
              <span className="mono text-[11px]">
                <span className="t-up">流入 {flowStats.inflows.length}</span>
                <span className="t-muted"> / </span>
                <span className="t-down">流出 {flowStats.outflows.length}</span>
              </span>
            </div>
            <EChartBox option={flowChartOption} height={195} />
          </div>
        ) : (
          <div className="t-subtle px-3 py-2 text-[11px] t-muted flex items-center justify-between">
            <span>行业主力净额暂无数据</span>
            {etfSummary.firstStatus && (
              <span className="text-[10px] mono">{marketDataLabel(etfSummary.firstStatus)}</span>
            )}
          </div>
        )}

        <div className="flex flex-col gap-2 flex-1 min-h-0">
          <div className="flex flex-wrap items-center justify-between gap-1.5">
            <span className="text-[11px] t-strong font-medium">核心 ETF ({filteredEtfs.length})</span>
        <div className="flex items-center gap-1">
          <div className="flex flex-wrap items-center gap-0.5 p-0.5 rounded-md" style={{ background: "var(--t-elevated)" }}>
            {FULL_ETF_TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setEtfGroup(t.id)}
                className={`px-1.5 py-0.5 rounded text-[10px] transition ${
                  etfGroup === t.id ? "t-btn-primary" : "t-muted hover:t-strong"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={() =>
              setEtfSort((prev) =>
                prev === "default" ? "change_pct" : prev === "change_pct" ? "amount" : "default"
              )
            }
            className="t-btn-soft px-1.5 py-0.5 text-[10px] shrink-0"
          >
            {etfSort === "default" ? "默认" : etfSort === "change_pct" ? "涨幅" : "成交"}
          </button>
        </div>
          </div>

          {loading && filteredEtfs.length === 0 ? (
            <div className="h-[140px] t-subtle flex items-center justify-center text-xs t-muted animate-pulse">
              正在载入核心 ETF 实时报价...
            </div>
          ) : filteredEtfs.length === 0 ? (
            <div className="text-xs t-muted py-2">暂无 ETF 行情</div>
          ) : (
            <div className="grid grid-cols-2 gap-1.5 max-h-[220px] overflow-y-auto pr-1">
              {filteredEtfs.map((etf) => {
                const color = etf.change_pct == null ? "t-muted" : etf.change_pct >= 0 ? "t-up" : "t-down";
                return (
                  <button
                    key={etf.ts_code}
                    type="button"
                    onClick={() => openStockDrawer(etf.ts_code, "chips")}
                    className="t-subtle px-2.5 py-1.5 text-left hover:border-white/20 transition flex items-center justify-between gap-1.5"
                  >
                    <div className="min-w-0">
                      <div className="text-xs font-medium t-strong truncate">{etf.name}</div>
                      <div className="mono text-[10px] t-muted truncate">
                        {etf.ts_code.slice(0, 6)} · {formatYuan(etf.amount)}
                      </div>
                    </div>
                    <div className="text-right shrink-0">
                      <div className="mono text-xs font-semibold t-strong">{etf.price?.toFixed(3) ?? "—"}</div>
                      <div className={`mono text-[11px] font-medium ${color}`}>{formatPct(etf.change_pct)}</div>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </div>
    );
  }

  // ===================== FULL TAB MODE (Institutional Research Workspace) =====================
  return (
    <div className="space-y-3">
      {/* Top 4 KPI Summary Strip */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5">
        <div className="t-card px-3.5 py-2.5">
          <div className="text-[11px] t-muted">行业主力资金净流入 / 流出家数</div>
          <div className="mt-1 flex items-baseline justify-between">
            <span className="mono text-base font-semibold">
              <span className="t-up">{flowStats.inflows.length}</span>
              <span className="t-muted mx-1">/</span>
              <span className="t-down">{flowStats.outflows.length}</span>
            </span>
            <span className="text-[11px] t-muted mono">共 {validFlows.length} 行业</span>
          </div>
          {flowStats.inflows[0] && (
            <div className="text-[11px] t-muted mt-0.5 truncate">
              净流入居首：<span className="t-up font-medium">{flowStats.inflows[0].name}</span>{" "}
              <span className="mono t-up">+{formatYuan(flowStats.inflows[0].net_inflow)}</span>
            </div>
          )}
        </div>

        <div className="t-card px-3.5 py-2.5">
          <div className="text-[11px] t-muted">主力净流入合计 vs 净流出合计</div>
          <div className="mt-1 flex items-baseline justify-between gap-2">
            <span className="mono text-sm font-semibold t-up">+{formatYuan(flowStats.sumIn)}</span>
            <span className="mono text-sm font-semibold t-down">{formatYuan(flowStats.sumOut)}</span>
          </div>
          {flowStats.outflows[0] && (
            <div className="text-[11px] t-muted mt-0.5 truncate">
              净流出居首：<span className="t-down font-medium">{flowStats.outflows[0].name}</span>{" "}
              <span className="mono t-down">{formatYuan(flowStats.outflows[0].net_inflow)}</span>
            </div>
          )}
        </div>

        <div className="t-card px-3.5 py-2.5">
          <div className="text-[11px] t-muted">核心 ETF 池总成交额 ({etfs.length} 只)</div>
          <div className="mt-1 flex items-baseline justify-between">
            <span className="mono text-base font-semibold t-strong">{formatYuan(etfSummary.totalAmt)}</span>
            <span className="mono text-[11px]">
              <span className="t-up">{etfSummary.upCnt}涨</span>
              <span className="t-muted mx-1">/</span>
              <span className="t-down">{etfSummary.downCnt}跌</span>
            </span>
          </div>
          {etfSummary.topAmt && (
            <div className="text-[11px] t-muted mt-0.5 truncate">
              成交居首：<span className="t-strong">{etfSummary.topAmt.name}</span>{" "}
              <span className="mono">{formatYuan(etfSummary.topAmt.amount)}</span>
            </div>
          )}
        </div>

        <div className="t-card px-3.5 py-2.5">
          <div className="text-[11px] t-muted">ETF 领涨风向标</div>
          <div className="mt-1 flex items-baseline justify-between gap-2">
            <span className="text-sm font-semibold t-strong truncate">
              {etfSummary.leader?.name ?? "--"}
            </span>
            <span
              className={`mono text-base font-semibold ${
                (etfSummary.leader?.change_pct ?? 0) >= 0 ? "t-up" : "t-down"
              }`}
            >
              {formatPct(etfSummary.leader?.change_pct)}
            </span>
          </div>
          <div className="text-[11px] t-muted mt-0.5 mono">
            {etfSummary.firstStatus ? marketDataLabel(etfSummary.firstStatus) : "点击任意 ETF 查看 K 线与筹码"}
          </div>
        </div>
      </div>

      {/* Section 1: Industry Main Fund Flow (Chart + Full Ranking Table side-by-side) */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
        <div className="xl:col-span-7 t-card p-3 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h2 className="text-[13px] font-semibold t-strong">行业主力资金净流向（Top 10 流入 vs Top 10 流出）</h2>
              <p className="text-[11px] t-muted">红柱代表主力净流入，绿柱代表主力净流出</p>
            </div>
            {fundFlow?.flow_status &&
              fundFlow.flow_status.state !== "missing" &&
              fundFlow.flow_status.state !== "unknown_date" && (
                <span className="text-[11px] t-muted mono">{marketDataLabel(fundFlow.flow_status)}</span>
              )}
          </div>
          {loading && !hasFlows ? (
          <div className="h-[195px] t-subtle flex items-center justify-center text-xs t-muted animate-pulse">
            正在载入行业主力资金流向...
          </div>
        ) : hasFlows ? (
            <EChartBox option={flowChartOption} height={410} />
          ) : (
            <div className="h-[300px] flex items-center justify-center text-xs t-muted t-subtle">
              行业主力净额暂无数据
            </div>
          )}
        </div>

        <div className="xl:col-span-5 t-card p-3 flex flex-col gap-2">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <h3 className="text-[13px] font-semibold t-strong">全部行业资金明细</h3>
              <span className="t-badge text-[10px] mono">{filteredFlows.length} 行业</span>
            </div>
            <div className="flex items-center gap-1.5 px-2 py-1 rounded-md t-input w-36">
              <Search className="w-3 h-3 t-muted shrink-0" />
              <input
                aria-label="搜索行业资金"
                value={flowSearch}
                onChange={(e) => setFlowSearch(e.target.value)}
                placeholder="搜行业..."
                className="w-full bg-transparent text-[11px] focus:outline-none"
              />
            </div>
          </div>

          {filteredFlows.length === 0 ? (
            <div className="py-12 text-center text-xs t-muted t-subtle">暂无行业资金明细</div>
          ) : (
            <div className="overflow-y-auto max-h-[410px] pr-1">
              <table className="w-full text-xs border-collapse">
                <thead className="sticky top-0 z-10" style={{ background: "var(--t-surface)" }}>
                  <tr className="t-hl-b text-[11px] t-muted">
                    <th className="text-left py-1.5 pr-2 font-medium w-8">#</th>
                    <th className="text-left py-1.5 pr-2 font-medium">行业名称</th>
                    <th className="text-right py-1.5 pl-2 font-medium">主力净额</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredFlows.map((f, idx) => (
                    <tr key={f.code} className="t-hl-b last:border-b-0 hover:bg-white/[0.02]">
                      <td className="py-1.5 pr-2 mono text-[11px] t-muted">{idx + 1}</td>
                      <td className="py-1.5 pr-2 font-medium t-strong">{f.name}</td>
                      <td
                        className={`py-1.5 pl-2 text-right mono font-semibold ${
                          f.net_inflow >= 0 ? "t-up" : "t-down"
                        }`}
                      >
                        {f.net_inflow >= 0 ? "+" : ""}
                        {formatYuan(f.net_inflow)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      {/* Section 2: Full Core ETF Matrix (44 ETFs across 6 categories, Table / Card switch) */}
      <div className="t-card p-3 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <h2 className="text-[13px] font-semibold t-strong">核心 ETF 全景行情</h2>
            <span className="t-badge text-[10px] mono">
              {filteredEtfs.length} / {etfs.length} 只
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <div className="flex items-center gap-1.5 px-2 py-1 rounded-md t-input w-44">
              <Search className="w-3 h-3 t-muted shrink-0" />
              <input
                aria-label="搜索ETF名称或代码"
                value={etfSearch}
                onChange={(e) => setEtfSearch(e.target.value)}
                placeholder="搜名称或代码..."
                className="w-full bg-transparent text-[11px] focus:outline-none"
              />
            </div>

            <div className="flex flex-wrap items-center gap-0.5 p-0.5 rounded-lg" style={{ background: "var(--t-elevated)" }}>
              {FULL_ETF_TABS.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setEtfGroup(t.id)}
                  className={`px-2 py-1 rounded-md text-[11px] transition ${
                    etfGroup === t.id ? "t-btn-primary" : "t-muted hover:t-strong"
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>

            <select
              aria-label="ETF排序字段"
              value={etfSort}
              onChange={(e) => setEtfSort(e.target.value as EtfSortKey)}
              className="t-input px-2 py-1 rounded-md text-[11px]"
            >
              <option value="default">默认分类序</option>
              <option value="change_pct">按涨跌幅</option>
              <option value="amount">按成交额</option>
              <option value="amplitude">按振幅</option>
            </select>

            {etfSort !== "default" && (
              <button
                type="button"
                onClick={() => setEtfSortDir((d) => (d === "desc" ? "asc" : "desc"))}
                className="t-btn-soft px-2 py-1 text-[11px]"
              >
                {etfSortDir === "desc" ? "降序" : "升序"}
              </button>
            )}

            <div className="flex items-center gap-0.5 p-0.5 rounded-lg" style={{ background: "var(--t-elevated)" }}>
              <button
                type="button"
                onClick={() => setEtfView("table")}
                className={`px-2 py-1 rounded-md text-[11px] transition ${
                  etfView === "table" ? "t-btn-primary" : "t-muted hover:t-strong"
                }`}
              >
                数据表
              </button>
              <button
                type="button"
                onClick={() => setEtfView("cards")}
                className={`px-2 py-1 rounded-md text-[11px] transition ${
                  etfView === "cards" ? "t-btn-primary" : "t-muted hover:t-strong"
                }`}
              >
                卡片墙
              </button>
            </div>
          </div>
        </div>

        {filteredEtfs.length === 0 ? (
          <div className="py-10 text-center text-xs t-muted t-subtle">暂无匹配的 ETF 行情</div>
        ) : etfView === "table" ? (
          <div className="overflow-x-auto max-h-[560px] overflow-y-auto pr-1">
            <table className="w-full text-xs border-collapse">
              <thead className="sticky top-0 z-10" style={{ background: "var(--t-surface)" }}>
                <tr className="t-hl-b text-[11px] t-muted">
                  <th className="text-left py-2 pr-2 font-medium">名称</th>
                  <th className="text-left py-2 px-2 font-medium">代码</th>
                  <th className="text-left py-2 px-2 font-medium">分类</th>
                  <th className="text-right py-2 px-2 font-medium">最新价</th>
                  <th className="text-right py-2 px-2 font-medium">涨跌幅</th>
                  <th className="text-right py-2 px-2 font-medium">今开 / 昨收</th>
                  <th className="text-right py-2 px-2 font-medium">最高 / 最低</th>
                  <th className="text-right py-2 px-2 font-medium">振幅</th>
                  <th className="text-right py-2 pl-2 font-medium">成交额</th>
                </tr>
              </thead>
              <tbody>
                {filteredEtfs.map((etf) => {
                  const grp = resolveGroup(etf);
                  const color = etf.change_pct == null ? "t-muted" : etf.change_pct >= 0 ? "t-up" : "t-down";
                  const amp = calcAmplitude(etf.high, etf.low, etf.pre_close);
                  return (
                    <tr
                      key={etf.ts_code}
                      onClick={() => openStockDrawer(etf.ts_code, "chips")}
                      className="t-hl-b last:border-b-0 hover:bg-white/[0.03] cursor-pointer"
                    >
                      <td className="py-2 pr-2 font-medium t-strong whitespace-nowrap">{etf.name}</td>
                      <td className="py-2 px-2 mono t-muted whitespace-nowrap">{etf.ts_code}</td>
                      <td className="py-2 px-2 whitespace-nowrap">
                        <span className="t-badge text-[10px]">{ETF_GROUP_LABEL[grp]}</span>
                      </td>
                      <td className="py-2 px-2 text-right mono font-semibold t-strong">
                        {etf.price != null ? etf.price.toFixed(3) : "--"}
                      </td>
                      <td className={`py-2 px-2 text-right mono font-semibold ${color}`}>
                        {formatPct(etf.change_pct)}
                      </td>
                      <td className="py-2 px-2 text-right mono text-[11px] t-muted whitespace-nowrap">
                        {etf.open != null ? etf.open.toFixed(3) : "--"} /{" "}
                        {etf.pre_close != null ? etf.pre_close.toFixed(3) : "--"}
                      </td>
                      <td className="py-2 px-2 text-right mono text-[11px] t-muted whitespace-nowrap">
                        {etf.high != null ? etf.high.toFixed(3) : "--"} /{" "}
                        {etf.low != null ? etf.low.toFixed(3) : "--"}
                      </td>
                      <td className="py-2 px-2 text-right mono text-[11px] t-muted">
                        {amp != null ? `${amp.toFixed(2)}%` : "--"}
                      </td>
                      <td className="py-2 pl-2 text-right mono font-medium t-strong whitespace-nowrap">
                        {formatYuan(etf.amount)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-4 gap-2">
            {filteredEtfs.map((etf) => {
              const grp = resolveGroup(etf);
              const color = etf.change_pct == null ? "t-muted" : etf.change_pct >= 0 ? "t-up" : "t-down";
              const amp = calcAmplitude(etf.high, etf.low, etf.pre_close);
              return (
                <button
                  key={etf.ts_code}
                  type="button"
                  onClick={() => openStockDrawer(etf.ts_code, "chips")}
                  className="t-subtle px-3 py-2 text-left hover:border-white/20 transition space-y-1"
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="text-xs font-semibold t-strong truncate">{etf.name}</span>
                    <span className="t-badge text-[9px] shrink-0">{ETF_GROUP_LABEL[grp]}</span>
                  </div>
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="mono text-sm font-semibold t-strong">
                      {etf.price?.toFixed(3) ?? "—"}
                    </span>
                    <span className={`mono text-xs font-semibold ${color}`}>
                      {formatPct(etf.change_pct)}
                    </span>
                  </div>
                  <div className="flex items-center justify-between text-[10px] t-muted mono">
                    <span>{etf.ts_code.slice(0, 6)}</span>
                    <span>
                      额 {formatYuan(etf.amount)}
                      {amp != null ? ` · 振 ${amp.toFixed(1)}%` : ""}
                    </span>
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
