import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronUp, Edit3, PlugZap, Plus, Trash2, X } from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import type { LlmCallAudit, LlmProvider, LlmScene } from "../../shared/types/domain";

interface ProvidersResponse {
  providers: LlmProvider[];
  routes: Record<string, string[]>;
  scenes: LlmScene[];
}

interface TestResp {
  provider_id: string;
  ok: boolean;
  ttft_ms: number;
  message: string;
}

const VENDOR_PRESETS = [
  { label: "DeepSeek", protocol: "openai_compatible" as const, base_url: "https://api.deepseek.com/v1", models: "deepseek-chat,deepseek-reasoner" },
  { label: "OpenAI / 兼容中转", protocol: "openai_compatible" as const, base_url: "https://api.openai.com/v1", models: "gpt-4o,gpt-4o-mini" },
  { label: "Anthropic Claude", protocol: "anthropic" as const, base_url: "https://api.anthropic.com", models: "claude-3-7-sonnet-latest,claude-3-5-haiku-latest" },
  { label: "Google Gemini", protocol: "gemini" as const, base_url: "https://generativelanguage.googleapis.com", models: "gemini-2.5-flash,gemini-2.5-pro" },
  { label: "通义千问", protocol: "openai_compatible" as const, base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1", models: "qwen-max,qwen-plus,qwen-turbo" },
  { label: "Kimi (Moonshot)", protocol: "openai_compatible" as const, base_url: "https://api.moonshot.cn/v1", models: "moonshot-v1-32k,moonshot-v1-128k" },
  { label: "硅基流动", protocol: "openai_compatible" as const, base_url: "https://api.siliconflow.cn/v1", models: "deepseek-ai/DeepSeek-V3,Qwen/Qwen2.5-72B-Instruct" },
  { label: "本地 Ollama", protocol: "openai_compatible" as const, base_url: "http://127.0.0.1:11434/v1", models: "qwen2.5:14b,deepseek-r1:14b" },
];

export const LlmProvidersPanel: React.FC = () => {
  const showToast = useUiStore((s) => s.showToast);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<LlmProvider | null>(null);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [probes, setProbes] = useState<Record<string, TestResp>>({});
  const [showAudits, setShowAudits] = useState(false);

  // Modal form state
  const [name, setName] = useState("");
  const [protocol, setProtocol] = useState<LlmProvider["protocol"]>("openai_compatible");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [modelsText, setModelsText] = useState("");
  const [defaultModel, setDefaultModel] = useState("");
  const [supportsTools, setSupportsTools] = useState(true);
  const [supportsCache, setSupportsCache] = useState(true);
  const [saving, setSaving] = useState(false);

  const query = useQuery({
    queryKey: ["llm", "providers"],
    queryFn: () => apiRequest<ProvidersResponse>("/api/llm/providers"),
  });

  const auditsQuery = useQuery({
    queryKey: ["llm", "audits"],
    queryFn: () => apiRequest<{ items: LlmCallAudit[] }>("/api/llm/audits?limit=25"),
    enabled: showAudits,
  });

  const providers = query.data?.providers ?? [];
  const routes = query.data?.routes ?? {};
  const scenes = query.data?.scenes ?? [];

  const openCreate = () => {
    setEditing(null);
    setName("DeepSeek 主力");
    setProtocol("openai_compatible");
    setBaseUrl("https://api.deepseek.com/v1");
    setApiKey("");
    setModelsText("deepseek-chat,deepseek-reasoner");
    setDefaultModel("deepseek-chat");
    setSupportsTools(true);
    setSupportsCache(true);
    setModalOpen(true);
  };

  const openEdit = (p: LlmProvider) => {
    setEditing(p);
    setName(p.name);
    setProtocol(p.protocol);
    setBaseUrl(p.base_url);
    setApiKey("");
    setModelsText(p.models.join(","));
    setDefaultModel(p.default_model);
    setSupportsTools(p.supports_tools);
    setSupportsCache(p.supports_prompt_cache);
    setModalOpen(true);
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    const models = modelsText.split(",").map((x) => x.trim()).filter(Boolean);
    if (!name.trim() || !baseUrl.trim() || models.length === 0) {
      showToast("请填写名称、Base URL 与至少一个模型名");
      return;
    }
    setSaving(true);
    try {
      const payload: Record<string, unknown> = {
        name: name.trim(),
        protocol,
        base_url: baseUrl.trim(),
        models,
        default_model: defaultModel.trim() || models[0],
        supports_tools: supportsTools,
        supports_prompt_cache: supportsCache,
      };
      if (apiKey.trim()) payload.api_key = apiKey.trim();

      if (editing) {
        await apiRequest(`/api/llm/providers/${encodeURIComponent(editing.provider_id)}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
        showToast(`已更新模型供应商：${name.trim()}`);
      } else {
        await apiRequest("/api/llm/providers", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        showToast(`已添加模型供应商：${name.trim()}`);
      }
      setModalOpen(false);
      query.refetch();
    } catch (err) {
      showToast(`保存失败：${err instanceof Error ? err.message : "未知错误"}`);
    } finally {
      setSaving(false);
    }
  };

  const handleToggle = async (p: LlmProvider) => {
    try {
      await apiRequest(`/api/llm/providers/${encodeURIComponent(p.provider_id)}`, {
        method: "PUT",
        body: JSON.stringify({ enabled: !p.enabled }),
      });
      query.refetch();
    } catch {
      showToast("切换状态失败");
    }
  };

  const handleDelete = async (p: LlmProvider) => {
    try {
      await apiRequest(`/api/llm/providers/${encodeURIComponent(p.provider_id)}`, { method: "DELETE" });
      showToast(`已删除：${p.name}`);
      query.refetch();
    } catch {
      showToast("删除失败");
    }
  };

  const handleTest = async (p: LlmProvider) => {
    setTestingId(p.provider_id);
    try {
      const res = await apiRequest<TestResp>(`/api/llm/providers/${encodeURIComponent(p.provider_id)}/test`, {
        method: "POST",
      });
      setProbes((prev) => ({ ...prev, [p.provider_id]: res }));
      showToast(res.ok ? res.message : `测试失败：${res.message}`);
    } catch (err) {
      showToast(`测试失败：${err instanceof Error ? err.message : "网络异常"}`);
    } finally {
      setTestingId(null);
    }
  };

  const handleSceneChange = async (sceneId: string, primaryPid: string) => {
    const others = providers.map((p) => p.provider_id).filter((id) => id !== primaryPid);
    const ordered = primaryPid ? [primaryPid, ...others] : [];
    try {
      await apiRequest(`/api/llm/routes/${encodeURIComponent(sceneId)}`, {
        method: "PUT",
        body: JSON.stringify({ ordered_provider_ids: ordered }),
      });
      showToast("场景模型路由已更新");
      query.refetch();
    } catch {
      showToast("路由保存失败");
    }
  };

  return (
    <div className="space-y-5">
      {/* Provider list */}
      <div className="t-card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold t-strong">多来源大模型网关</h2>
            <p className="text-xs t-muted mt-0.5">
              支持 DeepSeek、OpenAI 兼容中转站、Claude、Gemini、通义千问、Kimi、硅基流动及本地 Ollama，API Key 加密托管
            </p>
          </div>
          <button onClick={openCreate} className="t-btn-primary px-3 py-1.5 text-xs flex items-center gap-1">
            <Plus className="w-3.5 h-3.5" />
            <span>添加模型源</span>
          </button>
        </div>

        {providers.length === 0 ? (
          <div className="t-subtle p-6 text-center text-xs t-muted">
            尚未配置任何大模型供应商。点击右上角「添加模型源」接入您的 API Key 或本地 Ollama 后，即可启用大盘 AI 研判、异动归因与主 Agent 对话。
          </div>
        ) : (
          <div className="space-y-2.5">
            {providers.map((p) => {
              const probe = probes[p.provider_id];
              return (
                <div
                  key={p.provider_id}
                  className="t-subtle p-3 flex flex-col lg:flex-row lg:items-center justify-between gap-3"
                >
                  <div className="space-y-1 min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[13px] font-semibold t-strong">{p.name}</span>
                      <span className="t-badge-accent px-1.5 py-0.2 rounded text-[10px]">{p.protocol}</span>
                      <span className="mono text-[11px] t-muted">默认：{p.default_model}</span>
                      {p.has_api_key && (
                        <span className="mono text-[10px] t-subtle px-1.5 py-0.2 t-muted">
                          Key: {p.api_key_masked}
                        </span>
                      )}
                    </div>
                    <div className="text-[11px] mono t-muted truncate">{p.base_url}</div>
                    <div className="flex flex-wrap gap-1.5 text-[10px] t-muted">
                      <span>模型清单：{p.models.join(" / ")}</span>
                      {p.supports_tools && <span>· 工具调用</span>}
                      {p.supports_prompt_cache && <span>· 缓存加速</span>}
                    </div>
                    {probe && (
                      <div className={`text-[11px] mono ${probe.ok ? "t-down" : "t-up"}`}>
                        {probe.ok ? `连通正常 · 首字延迟 ${probe.ttft_ms} ms` : `失败：${probe.message}`}
                      </div>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                    <button
                      onClick={() => handleTest(p)}
                      disabled={testingId === p.provider_id}
                      className="t-btn-soft px-2.5 py-1.5 text-xs flex items-center gap-1"
                    >
                      <PlugZap className="w-3.5 h-3.5" />
                      <span>{testingId === p.provider_id ? "测试中..." : "测试连通"}</span>
                    </button>
                    <button onClick={() => openEdit(p)} className="t-btn-soft p-1.5" title="编辑">
                      <Edit3 className="w-3.5 h-3.5" />
                    </button>
                    <button
                      onClick={() => handleToggle(p)}
                      className={`px-2.5 py-1.5 rounded-lg text-xs font-medium ${
                        p.enabled ? "t-btn-primary" : "t-btn-soft t-muted"
                      }`}
                    >
                      {p.enabled ? "已开启" : "已关闭"}
                    </button>
                    <button
                      onClick={() => handleDelete(p)}
                      className="t-btn-soft p-1.5 hover:t-up"
                      title="删除"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Scene Routing */}
      {providers.length > 0 && (
        <div className="t-card p-4 space-y-3">
          <div>
            <h2 className="text-sm font-semibold t-strong">按业务场景绑定首选模型</h2>
            <p className="text-xs t-muted mt-0.5">
              首选模型不可用或触发限流时，网关自动无缝降级至其余已启用供应商
            </p>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
            {scenes.map((sc) => {
              const currentPrimary = (routes[sc.id] ?? [])[0] ?? "";
              return (
                <div key={sc.id} className="t-subtle px-3 py-2 flex items-center justify-between gap-3">
                  <span className="text-xs font-medium t-strong">{sc.label}</span>
                  <select
                    value={currentPrimary}
                    onChange={(e) => handleSceneChange(sc.id, e.target.value)}
                    className="t-card px-2 py-1 text-xs min-w-[160px]"
                  >
                    <option value="">自动按优先级选择</option>
                    {providers.map((p) => (
                      <option key={p.provider_id} value={p.provider_id}>
                        {p.name} ({p.default_model})
                      </option>
                    ))}
                  </select>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Collapsible Call Audits */}
      <div className="t-card p-4 space-y-2">
        <button
          onClick={() => setShowAudits((v) => !v)}
          className="w-full flex items-center justify-between text-left"
        >
          <div>
            <h2 className="text-sm font-semibold t-strong">模型调用与缓存审计记录</h2>
            <p className="text-xs t-muted mt-0.5">按需展开查看近期请求耗时（TTFT）、Token 消耗与前缀缓存命中率</p>
          </div>
          {showAudits ? <ChevronUp className="w-4 h-4 t-muted" /> : <ChevronDown className="w-4 h-4 t-muted" />}
        </button>

        {showAudits && (
          <div className="pt-2 overflow-x-auto">
            {(auditsQuery.data?.items ?? []).length === 0 ? (
              <div className="t-subtle p-4 text-center text-xs t-muted">暂无模型调用记录</div>
            ) : (
              <table className="w-full text-xs border-collapse">
                <thead>
                  <tr className="t-hl-b text-[11px] t-muted">
                    <th className="text-left py-1.5 pr-2">时间</th>
                    <th className="text-left py-1.5 px-2">模型 / 场景</th>
                    <th className="text-right py-1.5 px-2">Prompt / Cached</th>
                    <th className="text-right py-1.5 px-2">命中率</th>
                    <th className="text-right py-1.5 px-2">TTFT / 总耗时</th>
                    <th className="text-right py-1.5 pl-2">状态</th>
                  </tr>
                </thead>
                <tbody>
                  {(auditsQuery.data?.items ?? []).map((a) => (
                    <tr key={a.id} className="t-hl-b last:border-b-0">
                      <td className="py-1.5 pr-2 mono text-[11px] t-muted">
                        {a.created_at.replace("T", " ").slice(5, 19)}
                      </td>
                      <td className="py-1.5 px-2">
                        <span className="t-strong">{a.model}</span>
                        <span className="t-muted ml-1.5 text-[10px]">({a.scene})</span>
                      </td>
                      <td className="py-1.5 px-2 text-right mono">
                        {a.prompt_tokens} / {a.cached_tokens}
                      </td>
                      <td className="py-1.5 px-2 text-right mono t-down">{a.cache_hit_rate}%</td>
                      <td className="py-1.5 px-2 text-right mono t-muted">
                        {a.ttft_ms}ms / {a.total_ms}ms
                      </td>
                      <td className={`py-1.5 pl-2 text-right ${a.status === "ok" ? "t-down" : "t-up"}`}>
                        {a.status === "ok" ? "成功" : "失败"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
      </div>

      {/* Add/Edit Provider Modal */}
      {modalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4"
          style={{ background: "rgba(0,0,0,0.55)" }}
          onClick={() => setModalOpen(false)}
        >
          <form
            onSubmit={handleSave}
            onClick={(e) => e.stopPropagation()}
            className="t-card w-full max-w-lg p-4 space-y-3 max-h-[90vh] overflow-y-auto"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold t-strong">
                {editing ? `编辑模型源：${editing.name}` : "新增大模型供应商"}
              </h3>
              <button type="button" onClick={() => setModalOpen(false)} className="t-btn-soft p-1">
                <X className="w-4 h-4" />
              </button>
            </div>

            {!editing && (
              <div className="space-y-1">
                <div className="text-[11px] t-muted">快速填充常用厂商模板</div>
                <div className="flex flex-wrap gap-1.5">
                  {VENDOR_PRESETS.map((vp) => (
                    <button
                      key={vp.label}
                      type="button"
                      onClick={() => {
                        setName(vp.label);
                        setProtocol(vp.protocol);
                        setBaseUrl(vp.base_url);
                        setModelsText(vp.models);
                        setDefaultModel(vp.models.split(",")[0]);
                      }}
                      className="t-btn-soft px-2 py-0.5 text-[11px]"
                    >
                      {vp.label}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs">
              <label className="space-y-1">
                <span className="t-muted text-[11px]">显示名称</span>
                <input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  className="w-full t-subtle px-2.5 py-1.5 focus:outline-none"
                />
              </label>
              <label className="space-y-1">
                <span className="t-muted text-[11px]">协议类型</span>
                <select
                  value={protocol}
                  onChange={(e) => setProtocol(e.target.value as LlmProvider["protocol"])}
                  className="w-full t-subtle px-2.5 py-1.5"
                >
                  <option value="openai_compatible">OpenAI 兼容协议</option>
                  <option value="anthropic">Anthropic Claude 原生</option>
                  <option value="gemini">Google Gemini 原生</option>
                </select>
              </label>
            </div>

            <label className="block space-y-1 text-xs">
              <span className="t-muted text-[11px]">API Base URL</span>
              <input
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder="https://api.deepseek.com/v1"
                className="w-full t-subtle px-2.5 py-1.5 mono focus:outline-none"
              />
            </label>

            <label className="block space-y-1 text-xs">
              <span className="t-muted text-[11px]">
                API Key {editing ? "（留空则保留现有加密密钥）" : "（本地 Ollama 可留空）"}
              </span>
              <input
                type="password"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder={editing?.api_key_masked || "sk-..."}
                className="w-full t-subtle px-2.5 py-1.5 mono focus:outline-none"
              />
            </label>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs">
              <label className="space-y-1">
                <span className="t-muted text-[11px]">可用模型列表（英文逗号分隔）</span>
                <input
                  value={modelsText}
                  onChange={(e) => setModelsText(e.target.value)}
                  className="w-full t-subtle px-2.5 py-1.5 mono focus:outline-none"
                />
              </label>
              <label className="space-y-1">
                <span className="t-muted text-[11px]">默认模型</span>
                <input
                  value={defaultModel}
                  onChange={(e) => setDefaultModel(e.target.value)}
                  className="w-full t-subtle px-2.5 py-1.5 mono focus:outline-none"
                />
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-4 text-xs pt-1">
              <label className="flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={supportsTools}
                  onChange={(e) => setSupportsTools(e.target.checked)}
                />
                <span className="t-strong">支持原生工具调用 (Function Calling)</span>
              </label>
              <label className="flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={supportsCache}
                  onChange={(e) => setSupportsCache(e.target.checked)}
                />
                <span className="t-strong">启用上下文缓存加速</span>
              </label>
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setModalOpen(false)} className="t-btn-soft px-3 py-1.5 text-xs">
                取消
              </button>
              <button type="submit" disabled={saving} className="t-btn-primary px-3.5 py-1.5 text-xs disabled:opacity-50">
                {saving ? "保存中..." : "加密保存"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
};
