from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any, Generic, Literal, Optional, TypeVar

from pydantic import BaseModel, Field, field_validator

from app.core.rules import Board, Exchange, normalize_ts_code

T = TypeVar("T")


class Capability(StrEnum):
    STOCK_BASIC = "STOCK_BASIC"
    REALTIME_QUOTE = "REALTIME_QUOTE"
    INTRADAY_MINUTE = "INTRADAY_MINUTE"
    DAILY_BAR = "DAILY_BAR"
    SECTOR_AND_HEATMAP = "SECTOR_AND_HEATMAP"
    SECTOR_HISTORY = "SECTOR_HISTORY"
    FUND_FLOW = "FUND_FLOW"
    LIMIT_UP_POOL = "LIMIT_UP_POOL"
    DRAGON_TIGER = "DRAGON_TIGER"
    DRAGON_TIGER_SEATS = "DRAGON_TIGER_SEATS"
    FINANCIAL_SUMMARY = "FINANCIAL_SUMMARY"
    STOCK_VALUATION = "STOCK_VALUATION"
    NEWS_FLASH = "NEWS_FLASH"
    STOCK_NEWS = "STOCK_NEWS"
    STOCK_ANNOUNCEMENTS = "STOCK_ANNOUNCEMENTS"


class Stock(BaseModel):
    """Single canonical A-share security model across the entire system."""

    ts_code: str
    symbol: str
    name: str
    exchange: Exchange
    board: Board
    industry: str = ""
    concepts: list[str] = Field(default_factory=list)
    list_date: Optional[date] = None
    is_st: bool = False
    status: Literal["LISTED", "SUSPENDED", "DELISTED"] = "LISTED"
    total_mv: Optional[float] = None
    circ_mv: Optional[float] = None
    pe_ttm: Optional[float] = None
    pb: Optional[float] = None

    @field_validator("ts_code", mode="before")
    @classmethod
    def _normalize_code(cls, v: str) -> str:
        return normalize_ts_code(v)


class StockCatalog(BaseModel):
    stocks: list[Stock] = Field(default_factory=list)
    failed_partitions: dict[str, str] = Field(default_factory=dict)


class RealtimeQuote(BaseModel):
    ts_code: str
    name: str = ""
    trade_time: datetime
    trade_time_verified: bool = True
    price: float
    pre_close: float
    open: float
    high: float
    low: float
    change_pct: float
    volume: float
    amount: float
    turnover_rate: Optional[float] = None
    volume_ratio: Optional[float] = None
    bid1_price: Optional[float] = None
    ask1_price: Optional[float] = None
    limit_up_price: Optional[float] = None
    limit_down_price: Optional[float] = None
    is_limit_up: bool = False
    is_limit_down: bool = False

    @field_validator("ts_code", mode="before")
    @classmethod
    def _normalize_code(cls, v: str) -> str:
        return normalize_ts_code(v)


class IntradayPoint(BaseModel):
    time: str  # HH:MM
    price: float
    avg_price: Optional[float] = None
    volume: float = 0.0
    amount: float = 0.0


class DailyBar(BaseModel):
    ts_code: str
    trade_date: date
    open: float
    high: float
    low: float
    close: float
    pre_close: float
    change_pct: float
    volume: float
    amount: Optional[float] = None
    turnover_rate: Optional[float] = None
    adj_factor: float = 1.0

    @field_validator("ts_code", mode="before")
    @classmethod
    def _normalize_code(cls, v: str) -> str:
        return normalize_ts_code(v)


class DailyValuationSnapshot(BaseModel):
    ts_code: str
    trade_date: date
    total_mv: Optional[float] = None
    circ_mv: Optional[float] = None
    pe_ttm: Optional[float] = None
    pb: Optional[float] = None
    is_st: Optional[bool] = None

    @field_validator("ts_code", mode="before")
    @classmethod
    def _normalize_code(cls, v: str) -> str:
        return normalize_ts_code(v)


class IndexQuote(BaseModel):
    code: str
    name: str
    price: float
    pre_close: float
    change_pct: float
    volume: float = 0.0
    amount: float = 0.0
    sparkline: list[float] = Field(default_factory=list)
    trade_time: Optional[datetime] = None


class MarketDataStatus(BaseModel):
    state: Literal["live", "dated", "previous", "delayed", "estimated", "partial", "unknown_date", "missing"]
    trade_date: Optional[date] = None
    quote_time: Optional[datetime] = None
    source: Optional[str] = None
    covered: Optional[int] = None
    total: Optional[int] = None


class MarketOverview(BaseModel):
    timestamp: datetime
    session: str = "POST"
    indices: list[IndexQuote] = Field(default_factory=list)
    total_amount: float = 0.0
    amount_delta_vs_prev: Optional[float] = None
    up_count: int = 0
    down_count: int = 0
    flat_count: int = 0
    limit_up_count: int = 0
    limit_down_count: int = 0
    broken_board_count: Optional[int] = None
    max_consecutive_boards: Optional[int] = None
    sentiment_score: int = 50
    sentiment_label: str = "震荡"
    index_status: Optional[MarketDataStatus] = None
    breadth_status: Optional[MarketDataStatus] = None
    amount_status: Optional[MarketDataStatus] = None
    pool_status: dict[str, MarketDataStatus] = Field(default_factory=dict)


class SectorQuote(BaseModel):
    sector_code: str
    name: str
    sector_type: Literal["INDUSTRY", "CONCEPT"]
    trade_date: Optional[date] = None
    date_basis: Optional[str] = None
    change_pct: float
    amount: Optional[float] = None
    net_inflow: Optional[float] = None
    up_count: int = 0
    down_count: int = 0
    limit_up_count: Optional[int] = None
    leader_ts_code: Optional[str] = None
    leader_name: Optional[str] = None
    leader_change_pct: Optional[float] = None
    constituents: list[str] = Field(default_factory=list)


class FundFlow(BaseModel):
    target_type: Literal["MARKET", "SECTOR", "STOCK", "ETF"]
    target_code: str
    target_name: str = ""
    trade_date: Optional[date] = None
    date_basis: Optional[str] = None
    timestamp: datetime
    main_net_inflow: Optional[float] = None
    super_large_net: Optional[float] = None
    large_net: Optional[float] = None
    medium_net: Optional[float] = None
    small_net: Optional[float] = None
    main_net_ratio: Optional[float] = None


class LimitUpItem(BaseModel):
    ts_code: str
    name: str
    trade_date: Optional[date] = None
    date_basis: Optional[str] = None
    price: float = 0.0
    change_pct: float = 0.0
    first_seal_time: Optional[str] = None
    last_seal_time: Optional[str] = None
    open_times: Optional[int] = None
    consecutive_days: Optional[int] = None
    board_type: Optional[Literal["ONE_WORD", "T_BOARD", "TURNOVER"]] = None
    seal_amount: Optional[float] = None
    reason_tags: list[str] = Field(default_factory=list)
    status: Literal["SEALED", "BROKEN", "LIMIT_DOWN"] = "SEALED"

    @field_validator("ts_code", mode="before")
    @classmethod
    def _normalize_code(cls, v: str) -> str:
        return normalize_ts_code(v)


class LimitUpPoolSnapshot(BaseModel):
    trade_date: Optional[date] = None
    items: list[LimitUpItem] = Field(default_factory=list)
    complete_pools: set[Literal["SEALED", "BROKEN", "LIMIT_DOWN"]] = Field(default_factory=set)


class DragonTigerSeat(BaseModel):
    direction: Literal["BUY", "SELL"]
    seat_name: str
    seat_tag: Optional[str] = None
    buy_amount: float = 0.0
    sell_amount: float = 0.0
    net_amount: float = 0.0


class DragonTigerRecord(BaseModel):
    ts_code: str
    name: str
    trade_date: date
    close: float
    change_pct: Optional[float] = None
    reason: str
    buy_total: Optional[float] = None
    sell_total: Optional[float] = None
    net_buy: Optional[float] = None
    inst_net_buy: Optional[float] = None
    seats: list[DragonTigerSeat] = Field(default_factory=list)

    @field_validator("ts_code", mode="before")
    @classmethod
    def _normalize_code(cls, v: str) -> str:
        return normalize_ts_code(v)


class QuarterlyFinancial(BaseModel):
    period: str  # e.g. 2026Q3
    revenue: float
    net_profit: float
    revenue_yoy: Optional[float] = None
    net_profit_yoy: Optional[float] = None


class RevenueSegment(BaseModel):
    name: str
    share_pct: float
    revenue: Optional[float] = None
    gross_margin: Optional[float] = None


class StockFinancialReport(BaseModel):
    ts_code: str
    report_period: str
    announcement_date: Optional[date] = None
    revenue: float
    revenue_yoy: Optional[float] = None
    net_profit: float
    net_profit_yoy: Optional[float] = None
    deducted_net_profit: Optional[float] = None
    gross_margin: Optional[float] = None
    net_margin: Optional[float] = None
    roe: Optional[float] = None
    ocf_to_net_profit: Optional[float] = None
    debt_ratio: Optional[float] = None
    guidance_summary: Optional[str] = None
    quarters: list[QuarterlyFinancial] = Field(default_factory=list)
    revenue_segments: list[RevenueSegment] = Field(default_factory=list)

    @field_validator("ts_code", mode="before")
    @classmethod
    def _normalize_code(cls, v: str) -> str:
        return normalize_ts_code(v)


class NewsItem(BaseModel):
    news_id: str
    news_type: Literal["FLASH", "NOTICE", "REPORT"] = "FLASH"
    source: str
    published_at: datetime
    title: str
    content: str = ""
    related_codes: list[str] = Field(default_factory=list)
    related_sectors: list[str] = Field(default_factory=list)
    sentiment_hint: Optional[Literal["BULL", "NEUTRAL", "RISK"]] = None


class AnomalyRule(BaseModel):
    rule_id: str
    name: str
    rule_type: Literal[
        "price_above",
        "price_below",
        "change_pct_above",
        "change_pct_below",
        "volume_ratio_above",
    ]
    ts_code: Optional[str] = None
    threshold: float
    severity: Literal["INFO", "WARN", "HIGH"] = "WARN"
    enabled: bool = True


class AnomalyEvent(BaseModel):
    event_id: str
    ts_code: Optional[str] = None
    name: str
    sector_name: Optional[str] = None
    triggered_at: datetime
    rule_id: str
    rule_type: str
    severity: Literal["INFO", "WARN", "HIGH"] = "WARN"
    summary: str
    metrics: dict[str, Any] = Field(default_factory=dict)
    ai_attribution: Optional[str] = None


class NotificationChannel(BaseModel):
    channel_id: str
    name: str
    channel_type: Literal["feishu", "wecom", "dingtalk", "webhook"]
    enabled: bool = True
    webhook_url_masked: str = ""
    has_secret: bool = False


class DataEnvelope(BaseModel, Generic[T]):
    """Uniform response envelope carrying source provenance and degradation status."""

    data: T
    provider_id: str
    upstream_id: Optional[str] = None
    fetched_at: datetime
    is_degraded: bool = False
    degraded_reason: Optional[str] = None
    market_status: Optional[MarketDataStatus] = None
    pool_status: Optional[dict[str, MarketDataStatus]] = None
