export type AnalogScope = "all" | "industry" | "concept" | "watchlist_group" | "self";
export type DrillMode = "random" | "classic" | "custom";
export type PredictionDirection = "BULLISH" | "NEUTRAL" | "BEARISH";
export type HorizonDays = 5 | 10 | 20;
export type WindowSize = 15 | 20 | 30 | 45;
export type NoteType = "drill" | "analog" | "manual";

export interface AnalogSearchRequest {
  ts_code: string;
  end_date?: string | null;
  window_size?: WindowSize;
  scope?: AnalogScope;
  sector_name?: string;
  watchlist_group?: string;
  horizon?: HorizonDays;
  top_k?: 10 | 20 | 30;
}

export interface AnalogCaseItem {
  case_id: string;
  ts_code: string;
  stock_name: string;
  industry: string;
  start_date: string;
  end_date: string;
  forward_end_date: string;
  similarity: number;
  shape_sim: number;
  scale_sim: number;
  volume_sim: number;
  ma_sim: number;
  window_path: number[];
  forward_path: number[];
  return_5d: number | null;
  return_10d: number | null;
  return_20d: number | null;
  max_drawdown_20d: number | null;
  max_runup_20d: number | null;
}

export interface FanSeries {
  steps: number[];
  p25: number[];
  p50: number[];
  p75: number[];
  min_vals: number[];
  max_vals: number[];
}

export interface HorizonStats {
  horizon: number;
  sample_count: number;
  win_rate: number;
  strong_up_rate: number;
  strong_down_rate: number;
  median_return: number;
  mean_return: number;
  median_max_drawdown: number;
  median_max_runup: number;
  profit_loss_ratio: number | null;
}

export interface AnalogBarPoint {
  trade_date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  change_pct: number;
}

export interface AnalogSearchResponse {
  ts_code: string;
  stock_name: string;
  industry: string;
  concepts: string[];
  end_date: string;
  window_size: number;
  horizon: number;
  requested_scope: AnalogScope;
  effective_scope: AnalogScope;
  scope_note: string;
  resolved_concepts: string[];
  peer_total: number | null;
  peer_with_bars: number | null;
  scanned_stocks: number;
  scanned_windows: number;
  query_bars: AnalogBarPoint[];
  match_window_start_idx: number;
  fan: FanSeries;
  horizon_stats: Record<string, HorizonStats>;
  cases: AnalogCaseItem[];
}

export interface ScopeCatalogResponse {
  industries: string[];
  concepts: string[];
  hot_concepts: string[];
  watchlist_groups: string[];
  local_stock_count: number;
  local_bar_rows: number;
  max_trade_date: string | null;
}

export interface ClassicScenarioPublic {
  scenario_id: string;
  blind_title: string;
  difficulty: "easy" | "medium" | "hard";
  archetype_tags: string[];
  blind_background: string;
  completed: boolean;
}

export interface DrillAnnouncementItem {
  news_id: string;
  title: string;
  source: string;
  display_date: string;
  relative_day: string;
  pin_trade_date: string | null;
  pin_display_date: string | null;
  url: string;
}

export interface DrillIndexSnapshot {
  index_code: string;
  name: string;
  change_1d: number | null;
  change_20d: number | null;
  above_ma20: boolean | null;
  ma20_bias_pct: number | null;
}

export interface DrillMarketBreadth {
  up_count: number;
  down_count: number;
  flat_count: number;
  limit_up_est: number;
  limit_down_est: number;
  median_change_pct: number | null;
  sample_stocks: number;
  low_coverage_note: string;
}

export interface DrillContextPack {
  market_breadth: DrillMarketBreadth;
  indices: DrillIndexSnapshot[];
  announcements: DrillAnnouncementItem[];
  announcements_status: string;
  lhb_records: Array<Record<string, unknown>>;
  financial_summary: Record<string, unknown> | null;
  local_news: DrillAnnouncementItem[];
  campaign_card: Record<string, string> | null;
}

export interface DrillBarPoint {
  display_date: string;
  trade_date: string | null;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  change_pct: number;
}

export interface DrillStartRequest {
  mode: DrillMode;
  blind_mode?: boolean;
  window_size?: WindowSize;
  scenario_id?: string | null;
  ts_code?: string | null;
  as_of_date?: string | null;
  industry?: string;
  watchlist_only?: boolean;
}

export interface DrillRevealRequest {
  horizon: HorizonDays;
  prediction: PredictionDirection;
  rationale?: string;
  setup_tags?: string[];
}

export interface DrillAnalogSummary {
  available?: boolean;
  note?: string;
  horizon?: number;
  sample_count?: number;
  win_rate?: number;
  median_return?: number;
  mean_return?: number;
  median_max_drawdown?: number;
  profit_loss_ratio?: number | null;
  consensus_direction?: PredictionDirection;
  fan?: FanSeries;
  cases?: AnalogCaseItem[];
  scanned_stocks?: number;
  scanned_windows?: number;
}

export interface DrillViewResponse {
  drill_id: string;
  status: "pending" | "revealed";
  mode: DrillMode;
  blind_mode: boolean;
  counts_for_stats: boolean;
  is_repeat: boolean;
  display_name: string;
  ts_code: string | null;
  stock_name: string | null;
  industry: string;
  as_of_date: string | null;
  window_size: number;
  price_scaled: boolean;
  bars: DrillBarPoint[];
  context: DrillContextPack;
  future_bars: DrillBarPoint[] | null;
  prediction: PredictionDirection | null;
  horizon: number | null;
  rationale: string;
  setup_tags: string[];
  actual_returns: Record<string, number | null> | null;
  actual_return_pct: number | null;
  actual_direction: PredictionDirection | null;
  is_correct: boolean | null;
  max_drawdown_pct: number | null;
  max_runup_pct: number | null;
  analog_summary: DrillAnalogSummary | null;
  revealed_scenario: Record<string, string> | null;
  note_id: string | null;
  ai_critique: string;
}

export interface ReviewNoteRecord {
  note_id: string;
  note_type: NoteType;
  drill_id: string | null;
  ts_code: string;
  stock_name: string;
  trade_date: string;
  title: string;
  content_md: string;
  tags: string[];
  verdict: string;
  horizon: number | null;
  outcome_pct: number | null;
  is_correct: boolean | null;
  snapshot: Record<string, unknown>;
  ai_summary: string;
  created_at: string;
  updated_at: string;
}

export interface ReviewNoteCreateRequest {
  note_type?: NoteType;
  ts_code?: string;
  stock_name?: string;
  trade_date?: string;
  title: string;
  content_md?: string;
  tags?: string[];
  verdict?: string;
  horizon?: number | null;
  outcome_pct?: number | null;
  is_correct?: boolean | null;
  snapshot?: Record<string, unknown>;
  ai_summary?: string;
}

export interface ReviewNoteUpdateRequest {
  title?: string;
  content_md?: string;
  tags?: string[];
  ai_summary?: string;
}

export interface TagWinRateItem {
  tag: string;
  sample_count: number;
  win_count: number;
  win_rate: number;
  avg_return_pct: number;
}

export interface BucketWinRateItem {
  bucket: string;
  sample_count: number;
  win_count: number;
  win_rate: number;
}

export interface AccuracyPoint {
  index: number;
  revealed_at: string;
  cumulative_win_rate: number;
  is_correct: boolean;
}

export interface TimeMachineStatsResponse {
  blind_only: boolean;
  total_drills: number;
  win_count: number;
  win_rate: number;
  recent_20_win_rate: number;
  current_streak: number;
  max_streak: number;
  by_direction: BucketWinRateItem[];
  by_horizon: BucketWinRateItem[];
  setup_tag_stats: TagWinRateItem[];
  accuracy_trend: AccuracyPoint[];
}

export interface CoachExplainAnalogRequest {
  ts_code: string;
  stock_name?: string;
  end_date: string;
  window_size?: number;
  horizon?: number;
  agent_id?: string;
  horizon_stats?: Record<string, unknown>;
  cases?: AnalogCaseItem[];
}

export interface CoachExplainResponse {
  agent_id: string;
  agent_name: string;
  content: string;
  prompt_tokens: number;
  completion_tokens: number;
  model: string;
}
