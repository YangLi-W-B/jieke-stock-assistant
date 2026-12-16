import React, { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, KeyRound, PlugZap, RefreshCw, X } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import type { Capability, ProviderStatus, ProvidersListResponse } from "../../shared/types/domain";

const CAPABILITY_LABELS: Record<Capability, string> = {
  REALTIME_QUOTE: "实时行情",
  INTRADAY_MINUTE: "分时走势",
  DAILY_BAR: "历史日线",
  NEWS_FLASH: "市场快讯",
  STOCK_NEWS: "个股资讯",
  STOCK_ANNOUNCEMENTS: "公司公告",
  SECTOR_AND_HEATMAP: "板块热力",
  SECTOR_HISTORY: "板块历史",
  FUND_FLOW: "资金流向",
  LIMIT_UP_POOL: "涨跌停池",
  FINANCIAL_SUMMARY: "营收财务",
  STOCK_VALUATION: "历史估值",
  DRAGON_TIGER: "龙虎榜",
  DRAGON_TIGER_SEATS: "龙虎榜席位",
  STOCK_BASIC: "股票基础库",
};

const PRIORITY_CAPS: Capability[] = [
  "REALTIME_QUOTE",
  "INTRADAY_MINUTE",
  "DAILY_BAR",
  "NEWS_FLASH",
  "STOCK_NEWS",
  "STOCK_ANNOUNCEMENTS",
  "SECTOR_AND_HEATMAP",
  "SECTOR_HISTORY",
  "FUND_FLOW",
  "LIMIT_UP_POOL",
  "FINANCIAL_SUMMARY",
  "STOCK_VALUATION",
  "DRAGON_TIGER",
  "DRAGON_TIGER_SEATS",
  "STOCK_BASIC",
];

interface ProbeResult {
  provider_id: string;
  ok: boolean;
  latency_ms: number;
  message: string;
}

export const DataProvidersPanel: React.FC = () => {
  const showToast = useUiStore((s) => s.showToast);
  const [selectedCap, setSelectedCap] = useState<Capability>("REALTIME_QUOTE");
  const [testingId, setTestingId] = useState<string | null>(null);
  const [probeResults, setProbeResults] = useState<Record<string, ProbeResult>>({});
  const [tokenModalProvider, setTokenModalProvider] = useState<ProviderStatus | null>(null);
  const [tokenInput, setTokenInput] = useState("");
  const [savingToken, setSavingToken] = useState(false);

  const query = useQuery({
    queryKey: ["providers"],
    queryFn: () => apiRequest<ProvidersListResponse>("/api/providers"),
  });

  const providers = query.data?.providers ?? [];
  const priorities = query.data?.priorities ?? {};

  const providerMap = useMemo(
    () => Object.fromEntries(providers.map((p) => [p.provider_id, p])),
    [providers]
  );

  const currentOrder = useMemo(() => {
    const saved = priorities[selectedCap] ?? [];
    const supporting = providers
      .filter((p) => p.capabilities.includes(selectedCap))
      .map((p) => p.provider_id);
    const merged = [...saved.filter((id) => supporting.includes(id))];
    for (const id of supporting) {
      if (!merged.includes(id)) merged.push(id);
    }
    return merged;
  }, [priorities, providers, selectedCap]);

  const handleMovePriority = async (index: number, delta: -1 | 1) => {
    const target = index + delta;
    if (target < 0 || target >= currentOrder.length) return;
    const next = [...currentOrder];
    [next[index], next[target]] = [next[target], next[index]];
    try {
      await apiRequest(`/api/providers/priorities/${selectedCap}`, {
        method: "PUT",
        body: JSON.stringify({ ordered_provider_ids: next }),
      });
      showToast(`已更新「${CAPABILITY_LABELS[selectedCap]}」数据源优先级`);
      query.refetch();
    } catch {
      showToast("优先级保存失败");
    }
  };

  const handleToggleEnabled = async (provider: ProviderStatus) => {
    const nextEnabled = !provider.enabled;
    try {
      await apiRequest(`/api/providers/${provider.provider_id}`, {
        method: "PUT",
        body: JSON.stringify({ enabled: nextEnabled }),
      });
      showToast(`${provider.display_name} 已${nextEnabled ? "开启" : "停用"}`);
      query.refetch();
    } catch {
      showToast("开关状态更新失败");
    }
  };

  const handleTest = async (provider: ProviderStatus) => {
    setTestingId(provider.provider_id);
    try {
      const res = await apiRequest<ProbeResult>(`/api/providers/${provider.provider_id}/test`, {
        method: "POST",
      });
      setProbeResults((prev) => ({ ...prev, [provider.provider_id]: res }));
      showToast(
        res.ok
          ? `${provider.display_name} 连通正常（${res.latency_ms} ms）`
          : `${provider.display_name} 检测异常：${res.message}`
      );
      query.refetch();
    } catch (err) {
      showToast(`检测失败：${err instanceof Error ? err.message : "网络错误"}`);
    } finally {
      setTestingId(null);
    }
  };

  const handleSaveToken = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!tokenModalProvider || !tokenInput.trim()) return;
    setSavingToken(true);
    try {
      await apiRequest(`/api/providers/${tokenModalProvider.provider_id}`, {
        method: "PUT",
        body: JSON.stringify({ config: { token: tokenInput.trim() } }),
      });
      showToast(`${tokenModalProvider.display_name} 凭证已加密保存`);
      setTokenInput("");
      setTokenModalProvider(null);
      query.refetch();
    } catch {
      showToast("凭证保存失败");
    } finally {
      setSavingToken(false);
    }
  };

  return (
    <div className="space-y-5">
      {/* Per-capability priority routing */}
      <div className="t-card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold t-strong">按能力编排数据源优先级</h2>
            <p className="text-xs t-muted mt-0.5">
              实时行情默认腾讯 &gt; 新浪优先防封控，单源异常自动熔断并无缝切换至下一顺位
            </p>
          </div>
          <button
            onClick={() => query.refetch()}
            className="t-btn-soft px-2.5 py-1 text-xs flex items-center gap-1"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${query.isFetching ? "animate-spin" : ""}`} />
            <span>刷新状态</span>
          </button>
        </div>

        <div className="flex flex-wrap gap-1.5">
          {PRIORITY_CAPS.map((cap) => (
            <button
              key={cap}
              onClick={() => setSelectedCap(cap)}
              className={`px-2.5 py-1 rounded-lg text-xs transition ${
                selectedCap === cap ? "t-btn-primary" : "t-btn-soft t-muted"
              }`}
            >
              {CAPABILITY_LABELS[cap]}
            </button>
          ))}
        </div>

        <div className="space-y-1.5">
          {currentOrder.length === 0 ? (
            <div className="t-subtle p-3 text-xs t-muted">当前能力暂无已注册插件</div>
          ) : (
            currentOrder.map((pid, idx) => {
              const p = providerMap[pid];
              if (!p) return null;
              return (
                <div
                  key={pid}
                  className="t-subtle px-3 py-2 flex items-center justify-between gap-3"
                  title={p.upstreams?.[selectedCap]?.last_error || undefined}
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span className="mono text-[11px] font-semibold px-1.5 py-0.5 rounded t-badge-accent">
                      #{idx + 1}
                    </span>
                    <span className="text-xs font-medium t-strong">{p.display_name}</span>
                    <span className="mono text-[11px] t-muted">{p.upstreams?.[selectedCap]?.id ?? pid}</span>
                    {p.upstreams?.[selectedCap]?.cooldown_until && (
                      <span className="t-badge-warn text-[10px]">冷却至 {p.upstreams[selectedCap].cooldown_until?.slice(11, 19)}</span>
                    )}
                    {!p.enabled && (
                      <span className="text-[10px] px-1.5 py-0.5 rounded t-badge-warn">已停用</span>
                    )}
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    <button
                      onClick={() => handleMovePriority(idx, -1)}
                      disabled={idx === 0}
                      aria-label={`上移 ${p.display_name}`}
                      className="t-btn-soft p-1 disabled:opacity-35"
                    >
                      <ArrowUp className="w-3.5 h-3.5" />
                    </button>
                    <button
                      onClick={() => handleMovePriority(idx, 1)}
                      disabled={idx === currentOrder.length - 1}
                      aria-label={`下移 ${p.display_name}`}
                      className="t-btn-soft p-1 disabled:opacity-35"
                    >
                      <ArrowDown className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* All Provider Plugins */}
      <div className="t-card p-4 space-y-3">
        <div>
          <h2 className="text-sm font-semibold t-strong">数据源插件清单</h2>
          <p className="text-xs t-muted mt-0.5">
            支持在线启停、一键测试连通性延迟，以及加密托管第三方 Token
          </p>
        </div>

        <div className="space-y-2.5">
          {providers.map((p) => {
            const probe = probeResults[p.provider_id];
            const statusLabel = !p.enabled
              ? "已停用"
              : p.health.status === "healthy"
              ? "正常"
              : "降级/异常";
            const statusClass = !p.enabled
              ? "t-subtle t-muted"
              : p.health.status === "healthy"
              ? "t-badge-down"
              : "t-badge-warn";

            return (
              <div
                key={p.provider_id}
                className="t-subtle p-3 flex flex-col lg:flex-row lg:items-center justify-between gap-3"
              >
                <div className="space-y-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[13px] font-semibold t-strong">{p.display_name}</span>
                    <span className="mono text-[11px] t-muted">{p.provider_id}</span>
                    <span className={`text-[10px] px-2 py-0.5 rounded-full font-medium ${statusClass}`}>
                      {statusLabel}
                    </span>
                    <span className="text-[10px] px-1.5 py-0.5 rounded t-subtle t-muted">
                      {p.is_free ? "免费免注册" : "需 Token"}
                    </span>
                    {p.has_credentials && (
                      <span className="text-[10px] px-1.5 py-0.5 rounded t-badge-accent">
                        密钥已配置 {p.config_masked.token ? `(${p.config_masked.token})` : ""}
                      </span>
                    )}
                  </div>
                  <p className="text-xs t-muted">{p.description}</p>
                  <div className="flex flex-wrap gap-1 pt-0.5">
                    {p.capabilities.map((cap) => (
                      <span
                        key={cap}
                        className="text-[10px] px-1.5 py-0.5 rounded border border-white/10 t-muted"
                      >
                        {CAPABILITY_LABELS[cap] ?? cap}
                      </span>
                    ))}
                  </div>
                  {(probe || p.health.latency_ms !== null || p.health.last_error) && (
                    <div className="text-[11px] mono pt-0.5 flex flex-wrap items-center gap-3">
                      {probe ? (
                        <span className={probe.ok ? "t-down" : "t-up"}>
                          最新探测：{probe.ok ? "连通成功" : "失败"} · {probe.latency_ms} ms ({probe.message})
                        </span>
                      ) : (
                        <>
                          {p.health.latency_ms !== null && p.health.latency_ms !== undefined && (
                            <span className="t-muted">最近延迟：{p.health.latency_ms} ms</span>
                          )}
                          {p.health.last_error && (
                            <span className="t-warn">最近错误：{p.health.last_error.slice(0, 72)}</span>
                          )}
                        </>
                      )}
                    </div>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-2 shrink-0">
                  {p.requires_token && (
                    <button
                      onClick={() => {
                        setTokenModalProvider(p);
                        setTokenInput("");
                      }}
                      className="t-btn-soft px-2.5 py-1.5 text-xs flex items-center gap-1"
                    >
                      <KeyRound className="w-3.5 h-3.5" />
                      <span>配置密钥</span>
                    </button>
                  )}

                  <button
                    onClick={() => handleTest(p)}
                    disabled={testingId === p.provider_id}
                    className="t-btn-soft px-2.5 py-1.5 text-xs flex items-center gap-1 disabled:opacity-50"
                  >
                    <PlugZap className="w-3.5 h-3.5" />
                    <span>{testingId === p.provider_id ? "检测中..." : "测试连通性"}</span>
                  </button>

                  <button
                    onClick={() => handleToggleEnabled(p)}
                    className={`px-3 py-1.5 rounded-lg text-xs font-medium transition ${
                      p.enabled ? "t-btn-primary" : "t-btn-soft t-muted"
                    }`}
                  >
                    {p.enabled ? "已开启" : "已关闭"}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Masked Token Config Modal */}
      {tokenModalProvider && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4"
          style={{ background: "rgba(0,0,0,0.55)" }}
          onClick={() => setTokenModalProvider(null)}
        >
          <form
            onSubmit={handleSaveToken}
            onClick={(e) => e.stopPropagation()}
            className="t-card w-full max-w-md p-4 space-y-3"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold t-strong">
                配置 {tokenModalProvider.display_name} 凭证
              </h3>
              <button
                type="button"
                onClick={() => setTokenModalProvider(null)}
                className="p-1 rounded hover:bg-white/10 t-muted"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-xs t-muted leading-relaxed">
              凭证将在本地使用对称密钥加密存储，保存后接口仅返回脱敏摘要，不会明文回传。
            </p>
            <input
              type="password"
              value={tokenInput}
              onChange={(e) => setTokenInput(e.target.value)}
              placeholder="粘贴您的 API Token"
              autoFocus
              className="w-full t-subtle px-3 py-2 text-xs mono focus:outline-none focus:border-white/25"
            />
            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setTokenModalProvider(null)}
                className="t-btn-soft px-3 py-1.5 text-xs"
              >
                取消
              </button>
              <button
                type="submit"
                disabled={savingToken || !tokenInput.trim()}
                className="t-btn-primary px-3.5 py-1.5 text-xs disabled:opacity-50"
              >
                {savingToken ? "保存中..." : "加密保存"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
};
