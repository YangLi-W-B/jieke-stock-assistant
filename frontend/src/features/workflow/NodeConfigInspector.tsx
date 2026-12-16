import React from "react";
import { SlidersHorizontal, Trash2 } from "lucide-react";
import type { AgentProfile, StrategyRecord, WorkflowNodeData } from "../../shared/types/domain";

interface Props {
  node: WorkflowNodeData | null;
  agents: AgentProfile[];
  strategies: StrategyRecord[];
  onChange: (updated: WorkflowNodeData) => void;
  onDelete: (nodeId: string) => void;
}

const DATASET_OPTIONS = [
  { id: "market_overview", label: "大盘概览" },
  { id: "sectors", label: "热门板块" },
  { id: "limit_ups", label: "连板梯队" },
  { id: "lhb", label: "龙虎榜" },
  { id: "watchlist", label: "我的自选" },
  { id: "news", label: "盘中快讯" },
  { id: "stock_bundle", label: "单股事实包" },
];

export const NodeConfigInspector: React.FC<Props> = ({ node, agents, strategies, onChange, onDelete }) => {
  if (!node) {
    return (
      <div className="t-card p-4 text-xs t-muted space-y-1.5">
        <div className="flex items-center gap-1.5 font-semibold t-strong text-sm">
          <SlidersHorizontal className="w-4 h-4" style={{ color: "var(--t-accent)" }} />
          <span>节点配置</span>
        </div>
        <p className="leading-relaxed">点击画布中的任意节点即可配置参数、提示词模板、多空辩论轮次或条件表达式。</p>
      </div>
    );
  }

  const cfg = node.config ?? {};
  const setCfg = (patch: Record<string, unknown>) =>
    onChange({ ...node, config: { ...cfg, ...patch } });

  const datasets = Array.isArray(cfg.datasets) ? (cfg.datasets as string[]) : [];
  const toggleDataset = (ds: string) => {
    const next = datasets.includes(ds) ? datasets.filter((x) => x !== ds) : [...datasets, ds];
    setCfg({ datasets: next });
  };

  return (
    <div className="t-card p-3.5 space-y-3 text-xs">
      <div className="flex items-center justify-between t-hl-b pb-2">
        <div className="font-semibold t-strong truncate">节点属性 · {node.id}</div>
        <button
          type="button"
          onClick={() => onDelete(node.id)}
          className="t-btn-soft p-1 hover:t-up"
          title="删除节点"
        >
          <Trash2 className="w-3.5 h-3.5" />
        </button>
      </div>

      <label className="block space-y-1">
        <span className="t-muted block">节点名称</span>
        <input
          value={node.label}
          onChange={(e) => onChange({ ...node, label: e.target.value })}
          className="w-full rounded px-2 py-1.5 text-xs t-strong"
          style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
        />
      </label>

      {node.type === "trigger" && (
        <div className="space-y-2">
          <label className="block space-y-1">
            <span className="t-muted block">触发方式</span>
            <select
              value={String(cfg.trigger_mode ?? "manual")}
              onChange={(e) => setCfg({ trigger_mode: e.target.value })}
              className="w-full rounded px-2 py-1.5 text-xs t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            >
              <option value="manual">手动触发（可传股票代码/备注）</option>
              <option value="schedule">定时任务调度触发</option>
              <option value="anomaly">盘中异动事件触发</option>
            </select>
          </label>
          <label className="block space-y-1">
            <span className="t-muted block">默认关注标的（可选）</span>
            <input
              value={String(cfg.default_ts_code ?? "")}
              onChange={(e) => setCfg({ default_ts_code: e.target.value })}
              placeholder="如 300308.SZ"
              className="w-full rounded px-2 py-1.5 text-xs mono t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            />
          </label>
        </div>
      )}

      {node.type === "data_fetch" && (
        <div className="space-y-1.5">
          <span className="t-muted block">前置拉取数据集（自动组成下游共享事实快照）</span>
          <div className="grid grid-cols-2 gap-1.5">
            {DATASET_OPTIONS.map((opt) => (
              <label key={opt.id} className="t-subtle px-2 py-1.5 flex items-center gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={datasets.includes(opt.id)}
                  onChange={() => toggleDataset(opt.id)}
                />
                <span className="t-strong">{opt.label}</span>
              </label>
            ))}
          </div>
        </div>
      )}

      {node.type === "screener" && (
        <label className="block space-y-1">
          <span className="t-muted block">绑定已保存选股策略</span>
          <select
            value={String(cfg.strategy_id ?? "preset_vol_breakout_20d")}
            onChange={(e) => setCfg({ strategy_id: e.target.value })}
            className="w-full rounded px-2 py-1.5 text-xs t-strong"
            style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
          >
            {strategies.map((s) => (
              <option key={s.strategy_id} value={s.strategy_id}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
      )}

      {node.type === "agent" && (
        <div className="space-y-2.5">
          <label className="block space-y-1">
            <span className="t-muted block">执行智能体</span>
            <select
              value={String(cfg.agent_id ?? "chief_editor")}
              onChange={(e) => setCfg({ agent_id: e.target.value })}
              className="w-full rounded px-2 py-1.5 text-xs t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            >
              {agents.map((a) => (
                <option key={a.agent_id} value={a.agent_id}>
                  {a.name}
                </option>
              ))}
            </select>
          </label>

          <label className="block space-y-1">
            <span className="t-muted block">多空对抗辩论轮次（共享前置事实快照）</span>
            <select
              aria-label="多空对抗辩论轮次"
              value={String(Number(cfg.debate_rounds ?? 0))}
              onChange={(e) => setCfg({ debate_rounds: Number(e.target.value) })}
              className="w-full rounded px-2 py-1.5 text-xs t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            >
              <option value="0">0 轮（单 Agent 独立分析）</option>
              <option value="1">1 轮多空辩论 + 主编定调</option>
              <option value="2">2 轮深度辩论 + 主编定调</option>
              <option value="3">3 轮对抗辩论 + 主编定调</option>
            </select>
          </label>

          <label className="block space-y-1">
            <span className="t-muted block">任务提示词模板（支持 {"{{node_id.output}}"}）</span>
            <textarea
              rows={5}
              value={String(cfg.prompt_template ?? "")}
              onChange={(e) => setCfg({ prompt_template: e.target.value })}
              className="w-full rounded p-2 text-xs mono t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            />
          </label>
        </div>
      )}

      {node.type === "condition" && (
        <div className="space-y-1.5">
          <label className="block space-y-1">
            <span className="t-muted block">分支条件表达式（绿色=满足，红色=不满足）</span>
            <input
              value={String(cfg.expression ?? "")}
              onChange={(e) => setCfg({ expression: e.target.value })}
              placeholder="如 screen_pool.candidate_count > 0"
              className="w-full rounded px-2 py-1.5 text-xs mono t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            />
          </label>
          <div className="text-[11px] t-muted">
            示例：<code className="mono">fetch_all.sentiment_score &lt; 35</code>
          </div>
        </div>
      )}

      {node.type === "transform" && (
        <div className="space-y-2">
          <label className="block space-y-1">
            <span className="t-muted block">变换模式</span>
            <select
              value={String(cfg.mode ?? "template")}
              onChange={(e) => setCfg({ mode: e.target.value })}
              className="w-full rounded px-2 py-1.5 text-xs t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            >
              <option value="template">无代码 Markdown 聚合模板</option>
              <option value="python">高级 Python 脚本（隔离进程执行）</option>
            </select>
          </label>
          {String(cfg.mode ?? "template") === "python" ? (
            <textarea
              rows={6}
              value={String(cfg.python_code ?? "def transform(inputs):\n    return {'output': str(inputs)}\n")}
              onChange={(e) => setCfg({ python_code: e.target.value })}
              className="w-full rounded p-2 text-xs mono t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-bg)" }}
            />
          ) : (
            <textarea
              rows={5}
              value={String(cfg.template ?? "")}
              onChange={(e) => setCfg({ template: e.target.value })}
              placeholder="留空则自动合并上游全部输出，或使用 {{node_id.output}}"
              className="w-full rounded p-2 text-xs mono t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            />
          )}
        </div>
      )}

      {node.type === "output_notify" && (
        <div className="space-y-2">
          <label className="block space-y-1">
            <span className="t-muted block">研报标题模板</span>
            <input
              value={String(cfg.title_template ?? "AI 投研复盘报告")}
              onChange={(e) => setCfg({ title_template: e.target.value })}
              className="w-full rounded px-2 py-1.5 text-xs t-strong"
              style={{ border: "1px solid var(--t-border)", background: "var(--t-elevated)" }}
            />
          </label>
          <label className="flex items-center gap-2 cursor-pointer t-strong">
            <input
              type="checkbox"
              checked={Boolean(cfg.archive_report ?? true)}
              onChange={(e) => setCfg({ archive_report: e.target.checked })}
            />
            归档为结构化 AI 研报
          </label>
          <label className="flex items-center gap-2 cursor-pointer t-strong">
            <input
              type="checkbox"
              checked={Boolean(cfg.notify_external ?? false)}
              onChange={(e) => setCfg({ notify_external: e.target.checked })}
            />
            推送至已启用外部渠道（飞书/企微/钉钉/Telegram/邮件）
          </label>
          <label className="flex items-center gap-2 cursor-pointer t-strong">
            <input
              type="checkbox"
              checked={Boolean(cfg.add_to_watchlist ?? false)}
              onChange={(e) => setCfg({ add_to_watchlist: e.target.checked })}
            />
            将选股头部标的写入自选观察池
          </label>
        </div>
      )}
    </div>
  );
};
