import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  ExternalLink,
  Eye,
  EyeOff,
  FileText,
  Flame,
  Info,
  Play,
  Sparkles,
  Target,
  XCircle,
} from "lucide-react";
import { formatPct } from "../../shared/api/client";
import { useUiStore } from "../../shared/store/useUiStore";
import { MarkdownRenderer } from "../../shared/ui/MarkdownRenderer";
import {
  explainDrill,
  fetchClassicScenarios,
  fetchTimeMachineStats,
  parseTimeMachineError,
  revealDrill,
  startDrill,
  updateReviewNote,
} from "./api";
import { DrillChart } from "./DrillChart";
import type {
  CoachExplainResponse,
  DrillMode,
  DrillViewResponse,
  HorizonDays,
  PredictionDirection,
} from "./types";

const HORIZON_THR: Record<HorizonDays, number> = { 5: 2, 10: 3, 20: 5 };

const PRESET_SETUP_TAGS = [
  "放量突破",
  "缩量回踩",
  "均线粘合",
  "高位放量滞涨",
  "超跌反弹",
  "业绩催化",
  "政策反转",
  "大盘共振",
];

const DIR_LABELS: Record<PredictionDirection, string> = {
  BULLISH: "看涨",
  NEUTRAL: "震荡",
  BEARISH: "看跌",
};

const COACH_STYLES = [
  { id: "master", label: "短线总教官" },
  { id: "livermore_trend", label: "利弗莫尔" },
  { id: "vcp_momentum", label: "VCP突破" },
  { id: "emotion_relay", label: "龙头接力" },
];

export const BlindDrillTab: React.FC = () => {
  const queryClient = useQueryClient();
  const showToast = useUiStore((s) => s.showToast);

  const [mode, setMode] = useState<DrillMode>("classic");
  const [scenarioId, setScenarioId] = useState<string>("");
  const [customCode, setCustomCode] = useState("300308.SZ");
  const [customDate, setCustomDate] = useState("2024-09-25");
  const [blindMode, setBlindMode] = useState(true);

  const [drill, setDrill] = useState<DrillViewResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState("");

  // Judgement form state
  const [horizon, setHorizon] = useState<HorizonDays>(10);
  const [prediction, setPrediction] = useState<PredictionDirection | null>(null);
  const [setupTags, setSetupTags] = useState<string[]>([]);
  const [customTagInput, setCustomTagInput] = useState("");
  const [rationale, setRationale] = useState("");

  // Post-reveal addendum & AI coach state
  const [reflection, setReflection] = useState("");
  const [coachAgentId, setCoachAgentId] = useState("livermore_trend");
  const [coachRes, setCoachRes] = useState<CoachExplainResponse | null>(null);
  const [coachNotice, setCoachNotice] = useState("");

  const scenariosQuery = useQuery({
    queryKey: ["timemachine", "scenarios"],
    queryFn: fetchClassicScenarios,
  });

  const statsQuery = useQuery({
    queryKey: ["timemachine", "stats", "blind"],
    queryFn: () => fetchTimeMachineStats(true),
  });

  const startMutation = useMutation({
    mutationFn: startDrill,
    onSuccess: (data) => {
      setDrill(data);
      setErrorMsg("");
      setPrediction(null);
      setSetupTags([]);
      setRationale("");
      setReflection("");
      setCoachRes(null);
      setCoachNotice("");
    },
    onError: (err) => {
      setErrorMsg(parseTimeMachineError(err).message);
    },
  });

  const revealMutation = useMutation({
    mutationFn: () => {
      if (!drill || !prediction) throw new Error("请先选择看涨、震荡或看跌");
      return revealDrill(drill.drill_id, {
        horizon,
        prediction,
        rationale,
        setup_tags: setupTags,
      });
    },
    onSuccess: (data) => {
      setDrill(data);
      setErrorMsg("");
      queryClient.invalidateQueries({ queryKey: ["timemachine", "stats"] });
      queryClient.invalidateQueries({ queryKey: ["timemachine", "scenarios"] });
      queryClient.invalidateQueries({ queryKey: ["timemachine", "notes"] });
    },
    onError: (err) => {
      setErrorMsg(parseTimeMachineError(err).message);
    },
  });

  const saveReflectionMutation = useMutation({
    mutationFn: async () => {
      if (!drill?.note_id || !reflection.trim()) return;
      return updateReviewNote(drill.note_id, {
        content_md: `### 判断依据\n${drill.rationale || "（未填）"}\n\n### 事后反思\n${reflection.trim()}`,
      });
    },
    onSuccess: () => {
      showToast("反思心得已同步到复盘笔记");
      queryClient.invalidateQueries({ queryKey: ["timemachine", "notes"] });
    },
    onError: (err) => showToast(parseTimeMachineError(err).message),
  });

  const explainMutation = useMutation({
    mutationFn: () => {
      if (!drill) throw new Error("暂无已揭晓题目");
      return explainDrill(drill.drill_id, coachAgentId);
    },
    onSuccess: (data) => {
      setCoachRes(data);
      setCoachNotice("");
      queryClient.invalidateQueries({ queryKey: ["timemachine", "notes"] });
    },
    onError: (err) => {
      setCoachNotice(parseTimeMachineError(err).message);
    },
  });

  const handleStart = () => {
    startMutation.mutate({
      mode,
      blind_mode: blindMode,
      window_size: 20,
      scenario_id: mode === "classic" && scenarioId ? scenarioId : undefined,
      ts_code: mode === "custom" ? customCode.trim() : undefined,
      as_of_date: mode === "custom" ? customDate.trim() : undefined,
    });
  };

  const toggleTag = (tag: string) => {
    setSetupTags((prev) => (prev.includes(tag) ? prev.filter((t) => t !== tag) : [...prev, tag]));
  };

  const addCustomTag = () => {
    const clean = customTagInput.trim();
    if (!clean) return;
    if (!setupTags.includes(clean)) setSetupTags((prev) => [...prev, clean]);
    setCustomTagInput("");
  };

  const thr = HORIZON_THR[horizon];
  const isRevealed = drill?.status === "revealed";
  const stats = statsQuery.data;

  return (
    <div className="space-y-3">
      {/* Mode & Controls Bar */}
      <div className="t-card p-3 flex flex-wrap items-center gap-2 text-xs">
        <div
          className="flex items-center gap-1 p-0.5 rounded-lg"
          style={{ background: "var(--t-elevated)" }}
        >
          {(
            [
              ["random", "随机盲抽"],
              ["classic", "经典战役"],
              ["custom", "自选历史"],
            ] as const
          ).map(([m, label]) => (
            <button
              key={m}
              type="button"
              onClick={() => setMode(m)}
              className={`px-2.5 py-1 rounded-md text-xs font-medium transition ${
                mode === m ? "t-btn-primary" : "t-muted hover:t-strong"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {mode === "classic" && (
          <select
            aria-label="选择经典战役"
            value={scenarioId}
            onChange={(e) => setScenarioId(e.target.value)}
            className="px-2.5 py-1.5 rounded-lg t-input text-xs max-w-[280px]"
          >
            <option value="">自动抽取下一场未完成战役</option>
            {(scenariosQuery.data?.items ?? []).map((sc, idx) => (
              <option key={sc.scenario_id} value={sc.scenario_id}>
                #{idx + 1} {sc.blind_title} {sc.completed ? "(已完成)" : ""}
              </option>
            ))}
          </select>
        )}

        {mode === "custom" && (
          <>
            <input
              aria-label="自选股票代码"
              value={customCode}
              onChange={(e) => setCustomCode(e.target.value)}
              placeholder="代码如 300308.SZ"
              className="px-2.5 py-1.5 rounded-lg t-input text-xs w-32 mono"
            />
            <input
              aria-label="历史截止日期"
              type="date"
              value={customDate}
              onChange={(e) => setCustomDate(e.target.value)}
              className="px-2.5 py-1.5 rounded-lg t-input text-xs mono"
            />
          </>
        )}

        <label className="flex items-center gap-1.5 px-2 py-1 rounded-lg t-subtle cursor-pointer select-none">
          <input
            type="checkbox"
            checked={blindMode}
            onChange={(e) => setBlindMode(e.target.checked)}
          />
          {blindMode ? <EyeOff className="w-3.5 h-3.5 t-muted" /> : <Eye className="w-3.5 h-3.5 t-muted" />}
          <span className="t-strong">隐藏股名与日期</span>
        </label>

        <button
          type="button"
          onClick={handleStart}
          disabled={startMutation.isPending}
          className="t-btn-primary px-3 py-1.5 rounded-lg flex items-center gap-1.5 font-medium"
        >
          <Play className="w-3.5 h-3.5" />
          <span>{startMutation.isPending ? "载入中..." : "开始新题"}</span>
        </button>

        {stats && (
          <div className="ml-auto flex items-center gap-2 text-[11px] px-2.5 py-1 rounded-lg t-subtle">
            <Flame className="w-3.5 h-3.5" style={{ color: "#e8b959" }} />
            <span className="t-muted">
              严格盲测连胜 <strong className="t-strong mono">{stats.current_streak}</strong>
            </span>
            <span className="t-muted">·</span>
            <span className="t-muted">
              胜率 <strong className="t-strong mono">{stats.win_rate.toFixed(1)}%</strong> ({stats.total_drills} 题)
            </span>
          </div>
        )}
      </div>

      {errorMsg && (
        <div
          className="t-card p-3 text-xs flex items-center gap-2"
          style={{ borderColor: "rgba(223,90,102,0.45)", color: "#df5a66" }}
        >
          <Info className="w-4 h-4 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      {/* Workspace */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
        {/* Left: K-line + Announcement Pins */}
        <div className="lg:col-span-7 space-y-3">
          <div className="t-card p-3 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-sm font-semibold t-strong">
                  {drill ? drill.display_name : "盲测 K 线演练场"}
                </h3>
                {drill?.price_scaled && (
                  <span className="t-badge text-[11px]">价格缩放 T0=100 防猜股</span>
                )}
                {drill && !drill.counts_for_stats && (
                  <span
                    className="px-2 py-0.5 rounded text-[11px] font-medium"
                    style={{
                      background: "rgba(232,185,89,0.16)",
                      color: "#e8b959",
                    }}
                  >
                    练习模式（不计入盲测胜率）
                  </span>
                )}
                {isRevealed && drill?.as_of_date && (
                  <span className="t-badge-accent text-[11px] mono">T0 = {drill.as_of_date}</span>
                )}
              </div>
              {drill && (
                <span className="text-[11px] t-muted">
                  图上金色「公」标记为同期巨潮公告节点
                </span>
              )}
            </div>

            <DrillChart
              bars={drill?.bars ?? []}
              futureBars={drill?.future_bars ?? null}
              announcements={drill?.context.announcements ?? []}
              windowSize={drill?.window_size ?? 20}
              revealed={Boolean(isRevealed)}
              fan={drill?.analog_summary?.fan ?? null}
            />
          </div>

          {/* Post-Reveal AI Coach Panel */}
          {isRevealed && drill && (
            <div className="t-card p-3 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Sparkles className="w-4 h-4" style={{ color: "var(--t-accent)" }} />
                  <span className="text-xs font-semibold t-strong">
                    AI 教练复盘点评（按需单次低耗，0 自动调用）
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <select
                    aria-label="选择点评流派"
                    value={coachAgentId}
                    onChange={(e) => setCoachAgentId(e.target.value)}
                    className="px-2 py-1 rounded t-input text-xs"
                  >
                    {COACH_STYLES.map((st) => (
                      <option key={st.id} value={st.id}>
                        {st.label}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    onClick={() => explainMutation.mutate()}
                    disabled={explainMutation.isPending}
                    className="t-btn-primary px-3 py-1 rounded-lg text-xs"
                  >
                    {explainMutation.isPending ? "点评中..." : "AI 教练点评这题"}
                  </button>
                </div>
              </div>
              {coachNotice && <p className="text-xs t-muted">{coachNotice}</p>}
              {(coachRes?.content || drill.ai_critique) && (
                <div className="space-y-1.5 pt-1 t-hl-t">
                  {coachRes && (
                    <div className="flex items-center justify-between text-[11px] t-muted">
                      <span>
                        点评流派：<strong className="t-strong">{coachRes.agent_name}</strong>
                      </span>
                      <span className="mono">
                        {coachRes.model} · 输入 {coachRes.prompt_tokens} / 输出 {coachRes.completion_tokens} tok
                      </span>
                    </div>
                  )}
                  <MarkdownRenderer content={coachRes?.content || drill.ai_critique} />
                </div>
              )}
            </div>
          )}
        </div>

        {/* Right: Historical Context + Verdict / 3-Way Reveal */}
        <div className="lg:col-span-5 space-y-3">
          {/* Historical Context Card */}
          <div className="t-card p-3 space-y-2.5 text-xs">
            <div className="flex items-center justify-between">
              <h4 className="font-semibold t-strong flex items-center gap-1.5">
                <FileText className="w-3.5 h-3.5" style={{ color: "var(--t-accent)" }} />
                <span>历史背景档案（严格截止 T0）</span>
              </h4>
              <span className="text-[11px] t-muted">0 Token 本地组装</span>
            </div>

            {!drill ? (
              <p className="t-muted py-4 text-center">开始一题后，此处展示截止当日的大盘水温、巨潮公告与龙虎榜线索</p>
            ) : (
              <div className="space-y-2.5">
                {/* Campaign Card */}
                {(drill.revealed_scenario || drill.context.campaign_card) && (
                  <div className="p-2.5 rounded-lg t-subtle space-y-1">
                    <div className="font-semibold t-strong">
                      {(isRevealed && drill.revealed_scenario?.title) ||
                        drill.context.campaign_card?.title}
                    </div>
                    <p className="t-muted leading-relaxed">
                      {(isRevealed && drill.revealed_scenario?.body) ||
                        drill.context.campaign_card?.body}
                    </p>
                  </div>
                )}

                {/* Market Breadth & Indices */}
                <div className="p-2.5 rounded-lg t-subtle space-y-1.5">
                  <div className="font-medium t-strong">同期大盘与市场水温</div>
                  {(() => {
                    const validIndices = drill.context.indices.filter(
                      (idx) => idx.change_20d != null || idx.change_1d != null
                    );
                    if (validIndices.length === 0) return null;
                    return (
                      <div className="flex flex-wrap gap-2">
                        {validIndices.map((idx) => (
                          <span key={idx.index_code} className="t-badge text-[11px] mono">
                            {idx.name}: 20日 {formatPct(idx.change_20d)}{" "}
                            {idx.above_ma20 === true
                              ? "(MA20上方)"
                              : idx.above_ma20 === false
                              ? "(MA20下方)"
                              : ""}
                          </span>
                        ))}
                      </div>
                    );
                  })()}
                  <div className="flex flex-wrap items-center gap-3 text-[11px] t-muted mono">
                    <span>
                      涨/跌 {drill.context.market_breadth.up_count}/{drill.context.market_breadth.down_count}
                    </span>
                    <span>估算涨停 {drill.context.market_breadth.limit_up_est}</span>
                    <span>跌停 {drill.context.market_breadth.limit_down_est}</span>
                    {drill.context.market_breadth.median_change_pct != null && (
                      <span>中位 {formatPct(drill.context.market_breadth.median_change_pct)}</span>
                    )}
                  </div>
                  {drill.context.market_breadth.low_coverage_note && (
                    <div className="text-[11px] t-muted">{drill.context.market_breadth.low_coverage_note}</div>
                  )}
                </div>

                {/* Announcements */}
                <div className="space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="font-medium t-strong">
                      巨潮真实历史公告 ({drill.context.announcements.length})
                    </span>
                    {drill.context.announcements.length > 0 &&
                      drill.context.announcements_status !== "ok" && (
                        <span className="text-[11px] t-muted">{drill.context.announcements_status}</span>
                      )}
                  </div>
                  {drill.context.announcements.length === 0 ? (
                    <div className="text-[11px] t-muted t-subtle px-2.5 py-2 rounded">
                      {drill.context.announcements_status === "ok"
                        ? "窗口期内无重要上市公司公告"
                        : drill.context.announcements_status}
                    </div>
                  ) : (
                    <div className="max-h-36 overflow-y-auto space-y-1 pr-0.5">
                      {drill.context.announcements.map((a) => (
                        <div
                          key={a.news_id}
                          className="px-2 py-1.5 rounded t-subtle flex items-start justify-between gap-2 text-[11px]"
                        >
                          <div className="min-w-0">
                            <span className="mono t-badge-accent mr-1.5">{a.display_date}</span>
                            <span className="t-strong">{a.title}</span>
                          </div>
                          {isRevealed && a.url && (
                            <a
                              href={a.url}
                              target="_blank"
                              rel="noreferrer"
                              className="shrink-0 t-muted hover:t-strong"
                              title="打开巨潮原公告"
                            >
                              <ExternalLink className="w-3.5 h-3.5" />
                            </a>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {/* LHB / Financial Hints */}
                {(drill.context.lhb_records.length > 0 || drill.context.financial_summary) && (
                  <div className="p-2 rounded-lg t-subtle text-[11px] space-y-1">
                    {drill.context.lhb_records.length > 0 && (
                      <div className="t-muted">
                        近期龙虎榜上榜 <strong className="t-strong">{drill.context.lhb_records.length}</strong> 次（最近：
                        {String(drill.context.lhb_records[0].trade_date || "")}{" "}
                        {String(drill.context.lhb_records[0].reason || "")}）
                      </div>
                    )}
                    {drill.context.financial_summary && (
                      <div className="t-muted">
                        已披露最近财报（{String(drill.context.financial_summary.report_period || "")}）：营收同比{" "}
                        {formatPct(drill.context.financial_summary.revenue_yoy as number | null)} · 净利同比{" "}
                        {formatPct(drill.context.financial_summary.net_profit_yoy as number | null)}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Pending Verdict Panel vs Post-Reveal 3-Way Card */}
          {drill && !isRevealed && (
            <div className="t-card p-3 space-y-3 text-xs">
              <div className="flex items-center justify-between">
                <h4 className="font-semibold t-strong flex items-center gap-1.5">
                  <Target className="w-3.5 h-3.5" style={{ color: "var(--t-accent)" }} />
                  <span>你的判断</span>
                </h4>
                <div className="flex items-center gap-1">
                  {([5, 10, 20] as HorizonDays[]).map((h) => (
                    <button
                      key={h}
                      type="button"
                      onClick={() => setHorizon(h)}
                      className={`px-2 py-0.5 rounded text-[11px] font-medium ${
                        horizon === h ? "t-btn-primary" : "t-btn-soft t-muted"
                      }`}
                    >
                      {h} 日
                    </button>
                  ))}
                </div>
              </div>

              <div className="grid grid-cols-3 gap-2">
                <button
                  type="button"
                  onClick={() => setPrediction("BULLISH")}
                  className={`py-2 px-2 rounded-lg font-medium border transition ${
                    prediction === "BULLISH" ? "t-btn-primary" : "t-subtle border-transparent"
                  }`}
                >
                  看涨 ≥+{thr}%
                </button>
                <button
                  type="button"
                  onClick={() => setPrediction("NEUTRAL")}
                  className={`py-2 px-2 rounded-lg font-medium border transition ${
                    prediction === "NEUTRAL" ? "t-btn-primary" : "t-subtle border-transparent"
                  }`}
                >
                  震荡 (±{thr}%内)
                </button>
                <button
                  type="button"
                  onClick={() => setPrediction("BEARISH")}
                  className={`py-2 px-2 rounded-lg font-medium border transition ${
                    prediction === "BEARISH" ? "t-btn-primary" : "t-subtle border-transparent"
                  }`}
                >
                  看跌 ≤-{thr}%
                </button>
              </div>

              <div className="space-y-1.5">
                <div className="text-[11px] t-muted">形态/逻辑标签（用于统计你的胜率红黑榜）：</div>
                <div className="flex flex-wrap gap-1">
                  {PRESET_SETUP_TAGS.map((tag) => {
                    const active = setupTags.includes(tag);
                    return (
                      <button
                        key={tag}
                        type="button"
                        onClick={() => toggleTag(tag)}
                        className={`px-2 py-0.5 rounded-full text-[11px] transition ${
                          active ? "t-badge-accent font-medium" : "t-subtle t-muted hover:t-strong"
                        }`}
                      >
                        {tag}
                      </button>
                    );
                  })}
                </div>
                <div className="flex items-center gap-1.5">
                  <input
                    value={customTagInput}
                    onChange={(e) => setCustomTagInput(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && addCustomTag()}
                    placeholder="自定义标签，回车添加..."
                    className="flex-1 px-2 py-1 rounded t-input text-[11px]"
                  />
                  <button type="button" onClick={addCustomTag} className="t-btn-soft px-2 py-1 rounded text-[11px]">
                    添加
                  </button>
                </div>
              </div>

              <textarea
                rows={2}
                value={rationale}
                onChange={(e) => setRationale(e.target.value)}
                placeholder="写一句判断依据（如：放量突破 20 日均线且业绩预增催化）..."
                className="w-full p-2 rounded-lg t-input text-xs resize-none"
              />

              <button
                type="button"
                disabled={!prediction || revealMutation.isPending}
                onClick={() => revealMutation.mutate()}
                className="w-full t-btn-primary py-2 rounded-lg font-semibold text-xs disabled:opacity-50"
              >
                {revealMutation.isPending ? "揭晓中..." : "提交并揭晓走势"}
              </button>
            </div>
          )}

          {drill && isRevealed && (
            <div className="t-card p-3 space-y-3 text-xs">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  {drill.is_correct ? (
                    <CheckCircle2 className="w-5 h-5" style={{ color: "#34b588" }} />
                  ) : (
                    <XCircle className="w-5 h-5" style={{ color: "#df5a66" }} />
                  )}
                  <div>
                    <div className="font-semibold text-sm t-strong">
                      {drill.is_correct ? "判断命中！" : "本次失手，已记入错题复盘"}
                    </div>
                    <div className="text-[11px] t-muted">
                      真相：{drill.stock_name} ({drill.ts_code}) · T0 = {drill.as_of_date}
                    </div>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={handleStart}
                  className="t-btn-primary px-3 py-1.5 rounded-lg text-xs font-medium"
                >
                  下一题
                </button>
              </div>

              {/* 3-Way Comparison Grid */}
              <div className="grid grid-cols-3 gap-2">
                <div className="p-2 rounded-lg t-subtle">
                  <div className="text-[11px] t-muted">① 我的判断</div>
                  <div className="font-semibold t-strong mt-0.5">
                    {drill.horizon}日 {drill.prediction ? DIR_LABELS[drill.prediction] : "--"}
                  </div>
                </div>
                <div className="p-2 rounded-lg t-subtle">
                  <div className="text-[11px] t-muted">② T0 历史分身</div>
                  <div className="font-semibold t-strong mt-0.5 mono">
                    {drill.analog_summary?.available
                      ? `胜率 ${drill.analog_summary.win_rate?.toFixed(0)}%`
                      : "样本不足"}
                  </div>
                  {drill.analog_summary?.available && (
                    <div className="text-[11px] t-muted mono">
                      中位 {formatPct(drill.analog_summary.median_return)}
                    </div>
                  )}
                </div>
                <div className="p-2 rounded-lg t-subtle">
                  <div className="text-[11px] t-muted">③ 真实走势</div>
                  <div
                    className="font-semibold mt-0.5 mono"
                    style={{
                      color: (drill.actual_return_pct ?? 0) >= 0 ? "#df5a66" : "#34b588",
                    }}
                  >
                    {formatPct(drill.actual_return_pct)}
                  </div>
                  <div className="text-[11px] t-muted">
                    {drill.actual_direction ? DIR_LABELS[drill.actual_direction] : "--"}
                  </div>
                </div>
              </div>

              {drill.actual_returns && (
                <div className="flex flex-wrap items-center justify-between gap-2 px-2 py-1.5 rounded t-subtle text-[11px] mono t-muted">
                  <span>5日: {formatPct(drill.actual_returns["5"])}</span>
                  <span>10日: {formatPct(drill.actual_returns["10"])}</span>
                  <span>20日: {formatPct(drill.actual_returns["20"])}</span>
                  <span>最大回撤: {formatPct(drill.max_drawdown_pct)}</span>
                </div>
              )}

              {/* Quick Reflection Addendum */}
              {drill.note_id && (
                <div className="space-y-1.5 pt-1 t-hl-t">
                  <div className="text-[11px] t-muted">已自动生成复盘笔记，补充一条事后反思：</div>
                  <div className="flex gap-1.5">
                    <input
                      value={reflection}
                      onChange={(e) => setReflection(e.target.value)}
                      placeholder="错在哪 / 对在哪，写进个人交易铁律..."
                      className="flex-1 px-2 py-1 rounded t-input text-xs"
                    />
                    <button
                      type="button"
                      disabled={!reflection.trim() || saveReflectionMutation.isPending}
                      onClick={() => saveReflectionMutation.mutate()}
                      className="t-btn-soft px-2.5 py-1 rounded text-xs"
                    >
                      保存反思
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
