from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

ConditionOp = Literal[">", ">=", "<", "<=", "==", "!=", "in", "contains"]
LogicOp = Literal["AND", "OR"]
StrategyType = Literal["condition", "python"]
RebalanceFreq = Literal["DAILY", "WEEKLY", "EVERY_N_DAYS"]
PositionSizing = Literal["EQUAL", "SCORE_WEIGHTED"]
MarketTimingAction = Literal["EMPTY", "HALF"]
BacktestStatus = Literal["PENDING", "RUNNING", "COMPLETED", "FAILED", "CANCELLED"]


class ConditionRule(BaseModel):
    field: str
    op: ConditionOp = ">="
    value: Any


class ConditionGroup(BaseModel):
    logic: LogicOp = "AND"
    rules: list[ConditionRule] = Field(default_factory=list)
    groups: list[ConditionGroup] = Field(default_factory=list)


ConditionGroup.model_rebuild()


class SortSpec(BaseModel):
    field: str = "change_pct"
    direction: Literal["asc", "desc"] = "desc"


class FieldMeta(BaseModel):
    name: str
    label: str
    category: Literal["technical", "momentum", "volume", "valuation", "lhb", "snapshot"]
    value_type: Literal["number", "string", "bool"]
    unit: str = ""
    backtest_supported: bool = True
    required_table: str = "daily_bars"
    live_only_reason: Optional[str] = None
    default_op: ConditionOp = ">="
    default_value: Any = 0.0
    choices: list[str] = Field(default_factory=list)


class ValidationReport(BaseModel):
    live_only: bool = False
    live_only_reasons: list[str] = Field(default_factory=list)
    required_tables: list[str] = Field(default_factory=lambda: ["stocks", "daily_bars"])
    available_start_date: Optional[date] = None
    available_end_date: Optional[date] = None
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class StrategyRecord(BaseModel):
    strategy_id: str
    name: str
    description: str = ""
    strategy_type: StrategyType = "condition"
    is_preset: bool = False
    condition_group: ConditionGroup = Field(default_factory=ConditionGroup)
    python_code: str = ""
    sort_spec: SortSpec = Field(default_factory=SortSpec)
    max_candidates: int = 50
    live_only: bool = False
    live_only_reasons: list[str] = Field(default_factory=list)
    version: int = 1
    created_at: datetime
    updated_at: datetime


class StrategyVersionRecord(BaseModel):
    version_id: int
    strategy_id: str
    version: int
    strategy_type: StrategyType
    condition_group: ConditionGroup
    python_code: str
    note: str = ""
    created_at: datetime


class Candidate(BaseModel):
    ts_code: str
    name: str = ""
    board: str = "MAIN"
    industry: str = ""
    close: float = 0.0
    change_pct: float = 0.0
    score: float = 0.0
    rank: int = 1
    weight: float = 0.0
    matched_reasons: list[str] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)


class ScreenerInputCoverage(BaseModel):
    current_catalog_total: int
    daily_bar_date: Optional[date] = None
    daily_bar_count: int
    historical_request: bool = False
    fields: dict[str, int] = Field(default_factory=dict)
    dependencies_known: bool = True
    incomplete: bool = False


class ScreenerRunResult(BaseModel):
    strategy_id: Optional[str] = None
    strategy_name: str = ""
    as_of_date: date
    elapsed_ms: int = 0
    total_scanned: int = 0
    validation: ValidationReport
    candidates: list[Candidate] = Field(default_factory=list)
    coverage: Optional[ScreenerInputCoverage] = None


class NlTranslateResult(BaseModel):
    name: str
    explanation: str
    target_mode: StrategyType
    condition_group: Optional[ConditionGroup] = None
    python_code: str = ""
    sort_spec: SortSpec = Field(default_factory=SortSpec)
    validation: ValidationReport
    used_llm: bool = False
    auto_executed: bool = False


class BacktestConfig(BaseModel):
    strategy_id: str
    start_date: date
    end_date: date
    initial_cash: float = Field(default=1_000_000.0, gt=0)
    rebalance_freq: RebalanceFreq = "EVERY_N_DAYS"
    holding_days: int = Field(default=5, ge=1, le=250)
    max_positions: int = Field(default=5, ge=1, le=50)
    position_sizing: PositionSizing = "EQUAL"
    stop_loss_pct: Optional[float] = Field(default=0.08, ge=0.0, le=0.95)
    take_profit_pct: Optional[float] = Field(default=0.20, ge=0.0, le=5.0)
    trailing_stop_pct: Optional[float] = Field(default=None, ge=0.0, le=0.95)
    market_timing_enabled: bool = False
    market_timing_ma: Literal[20, 60] = 20
    market_timing_action: MarketTimingAction = "EMPTY"
    benchmark_code: str = "000300.SH"
    commission_rate: float = Field(default=0.00025, ge=0.0, le=0.02)
    min_commission: float = Field(default=5.0, ge=0.0, le=100.0)
    stamp_duty_rate: float = Field(default=0.0005, ge=0.0, le=0.02)
    transfer_fee_rate: float = Field(default=0.00001, ge=0.0, le=0.01)
    slippage_bps: float = Field(default=5.0, ge=0.0, le=200.0)


class BacktestMetrics(BaseModel):
    total_return_pct: float = 0.0
    annual_return_pct: float = 0.0
    benchmark_return_pct: float = 0.0
    excess_alpha_pct: float = 0.0
    max_drawdown_pct: float = 0.0
    max_drawdown_start: Optional[str] = None
    max_drawdown_end: Optional[str] = None
    sharpe_ratio: float = 0.0
    calmar_ratio: float = 0.0
    win_rate_pct: float = 0.0
    profit_loss_ratio: float = 0.0
    turnover_rate_pct: float = 0.0
    total_trades: int = 0
    rejected_buys: int = 0
    deferred_sells: int = 0
    final_equity: float = 0.0


class EquityPoint(BaseModel):
    trade_date: str
    equity: float
    benchmark: float
    drawdown_pct: float
    exposure_pct: float


class MonthlyReturnCell(BaseModel):
    year: int
    month: int
    return_pct: float


class BacktestTrade(BaseModel):
    trade_date: str
    ts_code: str
    name: str
    side: Literal["BUY", "SELL"]
    price: float
    shares: int
    amount: float
    fee: float
    pnl_pct: Optional[float] = None
    reason: str = ""


class BacktestRunRecord(BaseModel):
    run_id: str
    strategy_id: str
    strategy_name: str = ""
    status: BacktestStatus = "PENDING"
    progress_pct: float = 0.0
    progress_message: str = ""
    benchmark_is_synthetic: bool = False
    config: BacktestConfig
    metrics: BacktestMetrics = Field(default_factory=BacktestMetrics)
    equity_curve: list[EquityPoint] = Field(default_factory=list)
    monthly_returns: list[MonthlyReturnCell] = Field(default_factory=list)
    trades: list[BacktestTrade] = Field(default_factory=list)
    error: str = ""
    created_at: datetime
    completed_at: Optional[datetime] = None
