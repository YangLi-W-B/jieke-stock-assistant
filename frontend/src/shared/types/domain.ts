export type ThemeMode = "graphite" | "charcoal" | "paper";
export type LayoutMode = "compact" | "editorial";

export type Capability =
  | "STOCK_BASIC"
  | "REALTIME_QUOTE"
  | "INTRADAY_MINUTE"
  | "DAILY_BAR"
  | "SECTOR_AND_HEATMAP"
  | "SECTOR_HISTORY"
  | "FUND_FLOW"
  | "LIMIT_UP_POOL"
  | "DRAGON_TIGER"
  | "DRAGON_TIGER_SEATS"
  | "FINANCIAL_SUMMARY"
  | "STOCK_VALUATION"
  | "STOCK_NEWS"
  | "STOCK_ANNOUNCEMENTS"
  | "NEWS_FLASH";

export interface DataEnvelope<T> {
  data: T;
  provider_id: string;
  upstream_id?: string | null;
  fetched_at: string;
  is_degraded: boolean;
  degraded_reason?: string | null;
  market_status?: MarketDataStatus | null;
  pool_status?: PoolDataStatus | null;
}

export interface MarketDataStatus {
  state: "live" | "dated" | "previous" | "delayed" | "estimated" | "partial" | "unknown_date" | "missing";
  trade_date?: string | null;
  quote_time?: string | null;
  source?: string | null;
  covered?: number | null;
  total?: number | null;
}

export type PoolDataStatus = Partial<Record<"SEALED" | "BROKEN" | "LIMIT_DOWN", MarketDataStatus>>;

export interface IndexQuote {
  code: string;
  name: string;
  price: number;
  pre_close: number;
  change_pct: number;
  volume: number;
  amount: number;
  sparkline?: number[];
  trade_time?: string | null;
}

export interface MarketOverview {
  timestamp: string;
  session: string;
  indices: IndexQuote[];
  total_amount: number;
  amount_delta_vs_prev?: number | null;
  up_count: number;
  down_count: number;
  flat_count: number;
  limit_up_count: number;
  limit_down_count: number;
  broken_board_count?: number | null;
  max_consecutive_boards?: number | null;
  sentiment_score: number;
  sentiment_label: string;
  index_status?: MarketDataStatus | null;
  breadth_status?: MarketDataStatus | null;
  amount_status?: MarketDataStatus | null;
  pool_status?: PoolDataStatus;
}

export interface SectorQuote {
  sector_code: string;
  name: string;
  sector_type: "INDUSTRY" | "CONCEPT";
  trade_date: string | null;
  change_pct: number;
  amount: number | null;
  net_inflow?: number | null;
  up_count: number;
  down_count: number;
  limit_up_count?: number | null;
  leader_ts_code?: string | null;
  leader_name?: string | null;
  leader_change_pct?: number | null;
  constituents: string[];
}

export interface SectorRotationResponse {
  dates: string[];
  missing_dates?: string[];
  requested_days?: number;
  sectors: Array<{
    sector_code: string;
    name: string;
    daily: Record<string, number>;
    cumulative_pct: number | null;
    latest_flow?: number | null;
  }>;
}

export interface LimitUpItem {
  ts_code: string;
  name: string;
  trade_date: string | null;
  price: number;
  change_pct: number;
  first_seal_time?: string | null;
  open_times?: number | null;
  consecutive_days: number | null;
  board_type?: "ONE_WORD" | "T_BOARD" | "TURNOVER" | null;
  seal_amount?: number | null;
  reason_tags: string[];
  status: "SEALED" | "BROKEN" | "LIMIT_DOWN";
}

export interface StockListItem {
  ts_code: string;
  symbol: string;
  name: string;
  exchange: "SH" | "SZ" | "BJ";
  board: "MAIN" | "CHINEXT" | "STAR" | "BSE";
  industry: string;
  concepts: string[];
  is_st: boolean;
  total_mv?: number | null;
  circ_mv?: number | null;
  pe_ttm?: number | null;
  pb?: number | null;
  price?: number | null;
  change_pct?: number | null;
  turnover_rate?: number | null;
  volume_ratio?: number | null;
  amount?: number | null;
  is_limit_up?: boolean;
  is_limit_down?: boolean;
}

export interface StockListResponse {
  total: number;
  filtered_total: number;
  page: number;
  page_size: number;
  total_pages: number;
  cached_at?: string;
  quote_time?: string;
  cache_ttl_seconds: number;
  snapshot_source: string;
  snapshot_version?: number;
  coverage_pct?: number;
  exchange_coverage?: Record<string, { quoted: number; total: number }>;
  is_degraded: boolean;
  items: StockListItem[];
}

export interface RealtimeQuote {
  ts_code: string;
  name: string;
  trade_time: string;
  price: number;
  pre_close: number;
  open: number;
  high: number;
  low: number;
  change_pct: number;
  volume: number;
  amount: number;
  turnover_rate?: number | null;
  volume_ratio?: number | null;
  limit_up_price?: number | null;
  limit_down_price?: number | null;
  is_limit_up: boolean;
  is_limit_down: boolean;
}

export interface DailyBar {
  ts_code: string;
  trade_date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  pre_close: number;
  change_pct: number;
  volume: number;
  amount: number | null;
  turnover_rate?: number | null;
  adj_factor: number;
}

export interface IntradayPoint {
  time: string;
  price: number;
  avg_price?: number | null;
  volume: number;
  amount: number;
}

export interface QuarterlyFinancial {
  period: string;
  revenue: number;
  net_profit: number;
  revenue_yoy?: number | null;
  net_profit_yoy?: number | null;
}

export interface RevenueSegment {
  name: string;
  share_pct: number;
  revenue?: number | null;
  gross_margin?: number | null;
}

export interface StockFinancialReport {
  ts_code: string;
  report_period: string;
  announcement_date?: string | null;
  revenue: number;
  revenue_yoy?: number | null;
  net_profit: number;
  net_profit_yoy?: number | null;
  deducted_net_profit?: number | null;
  gross_margin?: number | null;
  net_margin?: number | null;
  roe?: number | null;
  ocf_to_net_profit?: number | null;
  debt_ratio?: number | null;
  guidance_summary?: string | null;
  quarters: QuarterlyFinancial[];
  revenue_segments: RevenueSegment[];
}

export interface NewsItem {
  news_id: string;
  news_type: "FLASH" | "NOTICE" | "REPORT";
  source: string;
  published_at: string;
  title: string;
  content: string;
  related_codes: string[];
  related_sectors: string[];
  sentiment_hint?: "BULL" | "NEUTRAL" | "RISK" | null;
}

export interface WatchlistItem {
  id: number;
  ts_code: string;
  group_name: string;
  note: string;
  tags: string[];
  name: string;
  industry: string;
  board: string;
  price?: number | null;
  change_pct?: number | null;
  turnover_rate?: number | null;
  volume_ratio?: number | null;
  is_limit_up?: boolean;
}

export interface ProviderStatus {
  provider_id: string;
  display_name: string;
  description: string;
  is_free: boolean;
  requires_token: boolean;
  enabled: boolean;
  capabilities: Capability[];
  disabled_capabilities: string[];
  upstreams?: Record<string, { id: string; cooldown_until?: string | null; last_error?: string }>;
  config_masked: Record<string, string>;
  has_credentials: boolean;
  health: {
    status: "healthy" | "degraded" | "disabled";
    latency_ms?: number | null;
    success_rate?: number | null;
    last_error: string;
  };
}

export interface ProvidersListResponse {
  providers: ProviderStatus[];
  priorities: Record<string, string[]>;
}

export interface MarketFundFlowData {
  timestamp: string;
  total_main_net?: number | null;
  flow_status?: MarketDataStatus | null;
  sector_flows: Array<{ code: string; name: string; net_inflow: number | null }>;
  etfs: Array<{
    ts_code: string;
    name: string;
    category?: string;
    price: number | null;
    pre_close?: number | null;
    open?: number | null;
    high?: number | null;
    low?: number | null;
    change_pct: number | null;
    amount: number | null;
    volume?: number | null;
    turnover_rate?: number | null;
    volume_ratio?: number | null;
    market_status?: MarketDataStatus;
  }>;
}

export interface DragonTigerSeat {
  direction: "BUY" | "SELL";
  seat_name: string;
  seat_tag?: string | null;
  buy_amount: number;
  sell_amount: number;
  net_amount: number;
}

export interface DragonTigerRecord {
  ts_code: string;
  name: string;
  trade_date: string;
  close: number;
  change_pct: number | null;
  reason: string;
  buy_total: number | null;
  sell_total: number | null;
  net_buy: number | null;
  inst_net_buy?: number | null;
  seats: DragonTigerSeat[];
}

export interface LhbHistoryItem extends DragonTigerRecord {
  next_1d_pct?: number | null;
  next_3d_pct?: number | null;
  next_5d_pct?: number | null;
}

export interface SeatActivityResponse {
  seat_query: string;
  seat_tag?: string | null;
  days: number;
  trade_count: number;
  total_net_buy: number;
  win_rate_1d?: number | null;
  avg_next_1d_pct?: number | null;
  avg_next_3d_pct?: number | null;
  trades: Array<{
    ts_code: string;
    name: string;
    trade_date: string;
    change_pct: number;
    seat_name: string;
    direction: "BUY" | "SELL";
    seat_net_amount: number;
    next_1d_pct?: number | null;
    next_3d_pct?: number | null;
    next_5d_pct?: number | null;
  }>;
}

export interface AnomalyRule {
  rule_id: string;
  name: string;
  rule_type: "price_above" | "price_below" | "change_pct_above" | "change_pct_below" | "volume_ratio_above";
  ts_code?: string | null;
  threshold: number;
  severity: "INFO" | "WARN" | "HIGH";
  enabled: boolean;
}

export interface AnomalyEvent {
  event_id: string;
  ts_code?: string | null;
  name: string;
  sector_name?: string | null;
  triggered_at: string;
  rule_id: string;
  rule_type: string;
  severity: "INFO" | "WARN" | "HIGH";
  summary: string;
  metrics: Record<string, unknown>;
  ai_attribution?: string | null;
}

export interface NotificationChannel {
  channel_id: string;
  name: string;
  channel_type: "feishu" | "wecom" | "dingtalk" | "webhook" | "telegram" | "email";
  enabled: boolean;
  webhook_url_masked: string;
  has_secret: boolean;
  extra_masked?: Record<string, string | number>;
}

export interface LlmProvider {
  provider_id: string;
  name: string;
  protocol: "openai_compatible" | "anthropic" | "gemini";
  base_url: string;
  models: string[];
  default_model: string;
  supports_tools: boolean;
  supports_prompt_cache: boolean;
  context_window: number;
  enabled: boolean;
  priority: number;
  has_api_key: boolean;
  api_key_masked: string;
}

export interface LlmScene {
  id: string;
  label: string;
}

export interface LlmCallAudit {
  id: number;
  provider_id: string;
  model: string;
  scene: string;
  prompt_tokens: number;
  cached_tokens: number;
  completion_tokens: number;
  cache_hit_rate: number;
  ttft_ms: number;
  total_ms: number;
  status: string;
  error: string;
  created_at: string;
}

export interface ToolCatalogItem {
  name: string;
  domain: string;
  display_name: string;
  description: string;
}

export interface AgentProfile {
  agent_id: string;
  name: string;
  mention_key: string;
  description: string;
  is_preset: boolean;
  category?: "master" | "trading_style" | "specialist" | "custom" | string;
  style_tag?: string;
  preset_version?: number;
  is_customized?: boolean;
  has_preset_update?: boolean;
  scene: string;
  provider_id?: string | null;
  model?: string | null;
  role_prompt: string;
  rubric_prompt: string;
  tool_protocol_prompt: string;
  falsification_prompt: string;
  output_contract_prompt: string;
  tools: string[];
  max_steps: number;
  timeout_seconds: number;
  temperature: number;
}

export interface ToolTraceItem {
  tool_name: string;
  arguments?: Record<string, unknown>;
  latency_ms?: number;
  is_degraded?: boolean;
  duplicate_blocked?: boolean;
  summary_line?: string;
  artifact_id?: string;
}

export interface PanelUsageStats {
  prompt_tokens: number;
  cached_tokens: number;
  completion_tokens: number;
  cache_hit_rate: number;
  ttft_ms: number;
}

export interface PanelMemberResult {
  agent_id: string;
  agent_name: string;
  style_tag: string;
  status: "completed" | "error" | "aborted" | "running" | "pending" | string;
  output: string;
  usage: PanelUsageStats;
  latency_ms: number;
  truncated?: boolean;
  error: string;
}

export interface PanelVerdictResult {
  agent_id: string;
  agent_name: string;
  status: "completed" | "error" | "running" | "pending" | string;
  output: string;
  usage: PanelUsageStats;
  latency_ms: number;
  truncated?: boolean;
  error: string;
}

export interface PanelTotalUsage {
  prompt_tokens: number;
  cached_tokens: number;
  completion_tokens: number;
  cache_hit_rate: number;
  total_latency_ms: number;
}

export interface PanelAnalysisResult {
  run_id: string;
  status: "completed" | "aborted" | "error" | string;
  target_type: "stock" | "market";
  ts_code?: string | null;
  stock_name?: string | null;
  snapshot_trace: ToolTraceItem[];
  snapshot_latency_ms: number;
  members: PanelMemberResult[];
  verdict?: PanelVerdictResult | null;
  total_usage: PanelTotalUsage;
}

export interface ChatSession {
  session_id: string;
  title: string;
  agent_id: string;
  compaction_anchor: string;
  compacted_count: number;
  last_prompt_tokens: number;
  last_cached_tokens: number;
  last_cache_hit_rate: number;
  last_ttft_ms: number;
  created_at: string;
  updated_at: string;
}

export interface ChatMessage {
  id: number;
  session_id: string;
  role: "user" | "assistant";
  content: string;
  agent_id?: string | null;
  tool_trace: ToolTraceItem[];
  is_compacted: boolean;
  created_at: string;
}

export interface ChatDiagnostics {
  estimated_tokens: number;
  high_watermark: number;
  low_watermark: number;
  watermark_pct: number;
  compacted_count: number;
  compaction_anchor: string;
  last_prompt_tokens: number;
  last_cached_tokens: number;
  last_cache_hit_rate: number;
  last_ttft_ms: number;
}

// ---------- Phase 3: Strategy Screener & Backtest ----------
export type ConditionOp = ">" | ">=" | "<" | "<=" | "==" | "!=" | "in" | "contains";
export type LogicOp = "AND" | "OR";
export type StrategyType = "condition" | "python";

export interface ConditionRule {
  field: string;
  op: ConditionOp;
  value: string | number | boolean;
}

export interface ConditionGroup {
  logic: LogicOp;
  rules: ConditionRule[];
  groups: ConditionGroup[];
}

export interface SortSpec {
  field: string;
  direction: "asc" | "desc";
}

export interface ScreenerFieldMeta {
  name: string;
  label: string;
  category: "technical" | "momentum" | "volume" | "valuation" | "lhb" | "snapshot";
  value_type: "number" | "string" | "bool";
  unit: string;
  backtest_supported: boolean;
  required_table: string;
  live_only_reason?: string | null;
  default_op: ConditionOp;
  default_value: string | number | boolean;
  choices: string[];
}

export interface ValidationReport {
  live_only: boolean;
  live_only_reasons: string[];
  required_tables: string[];
  available_start_date?: string | null;
  available_end_date?: string | null;
  warnings: string[];
  errors: string[];
}

export interface StrategyRecord {
  strategy_id: string;
  name: string;
  description: string;
  strategy_type: StrategyType;
  is_preset: boolean;
  condition_group: ConditionGroup;
  python_code: string;
  sort_spec: SortSpec;
  max_candidates: number;
  live_only: boolean;
  live_only_reasons: string[];
  version: number;
  created_at: string;
  updated_at: string;
}

export interface StrategyVersionRecord {
  version_id: number;
  strategy_id: string;
  version: number;
  strategy_type: StrategyType;
  condition_group: ConditionGroup;
  python_code: string;
  note: string;
  created_at: string;
}

export interface ScreenerCandidate {
  ts_code: string;
  name: string;
  board: string;
  industry: string;
  close: number;
  change_pct: number;
  score: number;
  rank: number;
  weight: number;
  matched_reasons: string[];
  metrics: Record<string, number | null | undefined>;
}

export interface ScreenerRunResult {
  strategy_id?: string | null;
  strategy_name: string;
  as_of_date: string;
  elapsed_ms: number;
  total_scanned: number;
  validation: ValidationReport;
  candidates: ScreenerCandidate[];
  coverage?: {
    current_catalog_total: number;
    daily_bar_date?: string | null;
    daily_bar_count: number;
    historical_request: boolean;
    fields: Record<string, number>;
    dependencies_known: boolean;
    incomplete: boolean;
  } | null;
}

export interface NlTranslateResult {
  name: string;
  explanation: string;
  target_mode: StrategyType;
  condition_group?: ConditionGroup | null;
  python_code: string;
  sort_spec: SortSpec;
  validation: ValidationReport;
  used_llm: boolean;
  auto_executed: boolean;
}

export type RebalanceFreq = "DAILY" | "WEEKLY" | "EVERY_N_DAYS";
export type PositionSizing = "EQUAL" | "SCORE_WEIGHTED";
export type MarketTimingAction = "EMPTY" | "HALF";
export type BacktestStatus = "PENDING" | "RUNNING" | "COMPLETED" | "FAILED" | "CANCELLED";

export interface BacktestConfig {
  strategy_id: string;
  start_date: string;
  end_date: string;
  initial_cash: number;
  rebalance_freq: RebalanceFreq;
  holding_days: number;
  max_positions: number;
  position_sizing: PositionSizing;
  stop_loss_pct?: number | null;
  take_profit_pct?: number | null;
  trailing_stop_pct?: number | null;
  market_timing_enabled: boolean;
  market_timing_ma: 20 | 60;
  market_timing_action: MarketTimingAction;
  benchmark_code: string;
  commission_rate: number;
  min_commission: number;
  stamp_duty_rate: number;
  transfer_fee_rate: number;
  slippage_bps: number;
}

export interface BacktestMetrics {
  total_return_pct: number;
  annual_return_pct: number;
  benchmark_return_pct: number;
  excess_alpha_pct: number;
  max_drawdown_pct: number;
  max_drawdown_start?: string | null;
  max_drawdown_end?: string | null;
  sharpe_ratio: number;
  calmar_ratio: number;
  win_rate_pct: number;
  profit_loss_ratio: number;
  turnover_rate_pct: number;
  total_trades: number;
  rejected_buys: number;
  deferred_sells: number;
  final_equity: number;
}

export interface EquityPoint {
  trade_date: string;
  equity: number;
  benchmark: number;
  drawdown_pct: number;
  exposure_pct: number;
}

export interface MonthlyReturnCell {
  year: number;
  month: number;
  return_pct: number;
}

export interface BacktestTrade {
  trade_date: string;
  ts_code: string;
  name: string;
  side: "BUY" | "SELL";
  price: number;
  shares: number;
  amount: number;
  fee: number;
  pnl_pct?: number | null;
  reason: string;
}

export interface BacktestRunRecord {
  run_id: string;
  strategy_id: string;
  strategy_name: string;
  status: BacktestStatus;
  progress_pct: number;
  progress_message: string;
  benchmark_is_synthetic: boolean;
  config: BacktestConfig;
  metrics: BacktestMetrics;
  equity_curve: EquityPoint[];
  monthly_returns: MonthlyReturnCell[];
  trades: BacktestTrade[];
  error: string;
  created_at: string;
  completed_at?: string | null;
}

// ---------- Phase 4: Visual DAG Workflows & A-Share Scheduler ----------
export type WorkflowNodeType =
  | "trigger"
  | "data_fetch"
  | "screener"
  | "agent"
  | "condition"
  | "transform"
  | "output_notify";

export type NodeExecStatus = "IDLE" | "RUNNING" | "COMPLETED" | "SKIPPED" | "FAILED" | "CANCELLED";
export type WorkflowRunStatus = "PENDING" | "RUNNING" | "COMPLETED" | "FAILED" | "CANCELLED";

export interface WorkflowNodeData {
  id: string;
  type: WorkflowNodeType;
  label: string;
  position: { x: number; y: number };
  config: Record<string, unknown>;
}

export interface WorkflowEdgeData {
  id: string;
  source: string;
  target: string;
  source_handle?: string | null;
  label?: string;
}

export interface WorkflowGraph {
  nodes: WorkflowNodeData[];
  edges: WorkflowEdgeData[];
}

export interface WorkflowRecord {
  workflow_id: string;
  name: string;
  description: string;
  category: string;
  is_template: boolean;
  graph: WorkflowGraph;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface NodeExecutionState {
  node_id: string;
  node_type: WorkflowNodeType;
  label: string;
  status: NodeExecStatus;
  started_at?: string | null;
  finished_at?: string | null;
  duration_ms: number;
  input_summary: string;
  output_text: string;
  output_data: Record<string, unknown>;
  error: string;
}

export interface WorkflowRunRecord {
  run_id: string;
  workflow_id: string;
  workflow_name: string;
  trigger_source: string;
  trigger_input: Record<string, unknown>;
  status: WorkflowRunStatus;
  node_states: Record<string, NodeExecutionState>;
  final_output: string;
  report_id?: string | null;
  error: string;
  created_at: string;
  completed_at?: string | null;
}

export interface WorkflowReportRecord {
  report_id: string;
  workflow_id: string;
  run_id: string;
  title: string;
  category: string;
  summary: string;
  content_markdown: string;
  related_codes: string[];
  created_at: string;
}

export type ScheduledJobType = "DATA_SYNC" | "SCREENER_SCAN" | "WORKFLOW_RUN";
export type CalendarMode = "TRADING_DAY_ONLY" | "CALENDAR_DAY" | "WEEKLY_REVIEW";

export interface ScheduledJobRecord {
  job_id: string;
  name: string;
  description: string;
  job_type: ScheduledJobType;
  cron_expr: string;
  calendar_mode: CalendarMode;
  config: Record<string, unknown>;
  enabled: boolean;
  is_preset: boolean;
  max_retries: number;
  next_run_at?: string | null;
  last_run_at?: string | null;
  last_status?: string | null;
  last_summary: string;
  created_at: string;
  updated_at: string;
}

export interface SchedulerRunRecord {
  run_id: string;
  job_id: string;
  job_name: string;
  job_type: ScheduledJobType;
  trigger_mode: "schedule" | "manual";
  status: "RUNNING" | "COMPLETED" | "FAILED";
  attempts: number;
  duration_ms: number;
  summary: string;
  error: string;
  started_at: string;
  finished_at?: string | null;
}

export interface ScreenerSnapshotRecord {
  snapshot_id: string;
  trade_date: string;
  strategy_id: string;
  strategy_name: string;
  candidate_count: number;
  candidates: Array<{
    ts_code: string;
    name: string;
    close: number;
    change_pct: number;
    matched_reasons?: string[];
  }>;
  created_at: string;
}

export interface CalendarStatus {
  current_time: string;
  today: string;
  is_trading_day: boolean;
  market_session: string;
  next_trading_day: string;
  scheduler_running: boolean;
}
