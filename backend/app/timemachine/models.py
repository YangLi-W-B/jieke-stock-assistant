from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

AnalogScope = Literal["all", "industry", "concept", "watchlist_group", "self"]
DrillMode = Literal["random", "classic", "custom"]
PredictionDirection = Literal["BULLISH", "NEUTRAL", "BEARISH"]
HorizonDays = Literal[5, 10, 20]
WindowSize = Literal[15, 20, 30, 45]
NoteType = Literal["drill", "analog", "manual"]

HORIZON_THRESHOLDS: dict[int, float] = {
    5: 2.0,
    10: 3.0,
    20: 5.0,
}


def grade_prediction(
    actual_return_pct: float,
    horizon: int,
    prediction: PredictionDirection,
) -> tuple[bool, PredictionDirection]:
    """Grade directional prediction against horizon-specific return thresholds."""
    thr = HORIZON_THRESHOLDS.get(int(horizon), 3.0)
    if actual_return_pct >= thr:
        actual_direction: PredictionDirection = "BULLISH"
    elif actual_return_pct <= -thr:
        actual_direction = "BEARISH"
    else:
        actual_direction = "NEUTRAL"
    return (prediction == actual_direction, actual_direction)


class AnalogSearchRequest(BaseModel):
    ts_code: str
    end_date: Optional[str] = None
    window_size: WindowSize = 20
    scope: AnalogScope = "concept"
    sector_name: str = ""
    watchlist_group: str = ""
    horizon: HorizonDays = 10
    top_k: Literal[10, 20, 30] = 10


class AnalogCaseItem(BaseModel):
    case_id: str
    ts_code: str
    stock_name: str
    industry: str = ""
    start_date: str
    end_date: str
    forward_end_date: str
    similarity: float
    shape_sim: float
    scale_sim: float
    volume_sim: float
    ma_sim: float
    window_path: list[float]
    forward_path: list[float]
    return_5d: Optional[float] = None
    return_10d: Optional[float] = None
    return_20d: Optional[float] = None
    max_drawdown_20d: Optional[float] = None
    max_runup_20d: Optional[float] = None


class FanSeries(BaseModel):
    steps: list[int]
    p25: list[float]
    p50: list[float]
    p75: list[float]
    min_vals: list[float]
    max_vals: list[float]


class HorizonStats(BaseModel):
    horizon: int
    sample_count: int
    win_rate: float
    strong_up_rate: float
    strong_down_rate: float
    median_return: float
    mean_return: float
    median_max_drawdown: float
    median_max_runup: float
    profit_loss_ratio: Optional[float] = None


class AnalogBarPoint(BaseModel):
    trade_date: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    change_pct: float = 0.0


class AnalogSearchResponse(BaseModel):
    ts_code: str
    stock_name: str
    industry: str = ""
    concepts: list[str] = Field(default_factory=list)
    end_date: str
    window_size: int
    horizon: int
    requested_scope: AnalogScope
    effective_scope: AnalogScope
    scope_note: str = ""
    resolved_concepts: list[str] = Field(default_factory=list)
    peer_total: Optional[int] = None
    peer_with_bars: Optional[int] = None
    scanned_stocks: int = 0
    scanned_windows: int = 0
    query_bars: list[AnalogBarPoint] = Field(default_factory=list)
    match_window_start_idx: int = 0
    fan: FanSeries
    horizon_stats: dict[str, HorizonStats] = Field(default_factory=dict)
    cases: list[AnalogCaseItem] = Field(default_factory=list)


class ScopeCatalogResponse(BaseModel):
    industries: list[str] = Field(default_factory=list)
    concepts: list[str] = Field(default_factory=list)
    hot_concepts: list[str] = Field(default_factory=list)
    watchlist_groups: list[str] = Field(default_factory=list)
    local_stock_count: int = 0
    local_bar_rows: int = 0
    max_trade_date: Optional[str] = None


class ClassicScenarioPublic(BaseModel):
    scenario_id: str
    blind_title: str
    difficulty: Literal["easy", "medium", "hard"]
    archetype_tags: list[str]
    blind_background: str
    completed: bool = False


class DrillAnnouncementItem(BaseModel):
    news_id: str
    title: str
    source: str = "巨潮资讯"
    display_date: str
    relative_day: str
    pin_trade_date: Optional[str] = None
    pin_display_date: Optional[str] = None
    url: str = ""


class DrillIndexSnapshot(BaseModel):
    index_code: str
    name: str
    change_1d: Optional[float] = None
    change_20d: Optional[float] = None
    above_ma20: Optional[bool] = None
    ma20_bias_pct: Optional[float] = None


class DrillMarketBreadth(BaseModel):
    up_count: int = 0
    down_count: int = 0
    flat_count: int = 0
    limit_up_est: int = 0
    limit_down_est: int = 0
    median_change_pct: Optional[float] = None
    sample_stocks: int = 0
    low_coverage_note: str = ""


class DrillContextPack(BaseModel):
    market_breadth: DrillMarketBreadth = Field(default_factory=DrillMarketBreadth)
    indices: list[DrillIndexSnapshot] = Field(default_factory=list)
    announcements: list[DrillAnnouncementItem] = Field(default_factory=list)
    announcements_status: str = "ok"
    lhb_records: list[dict[str, Any]] = Field(default_factory=list)
    financial_summary: Optional[dict[str, Any]] = None
    local_news: list[DrillAnnouncementItem] = Field(default_factory=list)
    campaign_card: Optional[dict[str, str]] = None


class DrillBarPoint(BaseModel):
    display_date: str
    trade_date: Optional[str] = None
    open: float
    high: float
    low: float
    close: float
    volume: float
    change_pct: float = 0.0


class DrillStartRequest(BaseModel):
    mode: DrillMode = "random"
    blind_mode: bool = True
    window_size: WindowSize = 20
    scenario_id: Optional[str] = None
    ts_code: Optional[str] = None
    as_of_date: Optional[str] = None
    industry: str = ""
    watchlist_only: bool = False


class DrillRevealRequest(BaseModel):
    horizon: HorizonDays = 10
    prediction: PredictionDirection
    rationale: str = ""
    setup_tags: list[str] = Field(default_factory=list)


class DrillViewResponse(BaseModel):
    drill_id: str
    status: Literal["pending", "revealed"]
    mode: DrillMode
    blind_mode: bool
    counts_for_stats: bool
    is_repeat: bool
    display_name: str
    ts_code: Optional[str] = None
    stock_name: Optional[str] = None
    industry: str = ""
    as_of_date: Optional[str] = None
    window_size: int = 20
    price_scaled: bool = True
    bars: list[DrillBarPoint]
    context: DrillContextPack
    future_bars: Optional[list[DrillBarPoint]] = None
    prediction: Optional[PredictionDirection] = None
    horizon: Optional[int] = None
    rationale: str = ""
    setup_tags: list[str] = Field(default_factory=list)
    actual_returns: Optional[dict[str, Optional[float]]] = None
    actual_return_pct: Optional[float] = None
    actual_direction: Optional[PredictionDirection] = None
    is_correct: Optional[bool] = None
    max_drawdown_pct: Optional[float] = None
    max_runup_pct: Optional[float] = None
    analog_summary: Optional[dict[str, Any]] = None
    revealed_scenario: Optional[dict[str, str]] = None
    note_id: Optional[str] = None
    ai_critique: str = ""


class ReviewNoteRecord(BaseModel):
    note_id: str
    note_type: NoteType
    drill_id: Optional[str] = None
    ts_code: str = ""
    stock_name: str = ""
    trade_date: str = ""
    title: str
    content_md: str = ""
    tags: list[str] = Field(default_factory=list)
    verdict: str = ""
    horizon: Optional[int] = None
    outcome_pct: Optional[float] = None
    is_correct: Optional[bool] = None
    snapshot: dict[str, Any] = Field(default_factory=dict)
    ai_summary: str = ""
    created_at: str
    updated_at: str


class ReviewNoteCreateRequest(BaseModel):
    note_type: NoteType = "manual"
    ts_code: str = ""
    stock_name: str = ""
    trade_date: str = ""
    title: str
    content_md: str = ""
    tags: list[str] = Field(default_factory=list)
    verdict: str = ""
    horizon: Optional[int] = None
    outcome_pct: Optional[float] = None
    is_correct: Optional[bool] = None
    snapshot: dict[str, Any] = Field(default_factory=dict)
    ai_summary: str = ""


class ReviewNoteUpdateRequest(BaseModel):
    title: Optional[str] = None
    content_md: Optional[str] = None
    tags: Optional[list[str]] = None
    ai_summary: Optional[str] = None


class TagWinRateItem(BaseModel):
    tag: str
    sample_count: int
    win_count: int
    win_rate: float
    avg_return_pct: float


class BucketWinRateItem(BaseModel):
    bucket: str
    sample_count: int
    win_count: int
    win_rate: float


class AccuracyPoint(BaseModel):
    index: int
    revealed_at: str
    cumulative_win_rate: float
    is_correct: bool


class TimeMachineStatsResponse(BaseModel):
    blind_only: bool
    total_drills: int
    win_count: int
    win_rate: float
    recent_20_win_rate: float
    current_streak: int
    max_streak: int
    by_direction: list[BucketWinRateItem]
    by_horizon: list[BucketWinRateItem]
    setup_tag_stats: list[TagWinRateItem]
    accuracy_trend: list[AccuracyPoint]


class CoachExplainAnalogRequest(BaseModel):
    ts_code: str
    stock_name: str = ""
    end_date: str
    window_size: int = 20
    horizon: int = 10
    agent_id: str = "master"
    horizon_stats: dict[str, Any] = Field(default_factory=dict)
    cases: list[dict[str, Any]] = Field(default_factory=list)


class CoachExplainDrillRequest(BaseModel):
    agent_id: str = "master"


class CoachExplainResponse(BaseModel):
    agent_id: str
    agent_name: str
    content: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model: str = ""
