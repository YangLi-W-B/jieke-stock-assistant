from __future__ import annotations

import asyncio
import math
import re
import time
from datetime import date, datetime, time as dt_time, timedelta
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Optional

import httpx

if TYPE_CHECKING:
    from app.quant.backtest_service import BacktestService
    from app.quant.screener_service import ScreenerService

from app.ai.tools.base import BaseToolProvider, ToolResult, ToolSpec
from app.ai.tools.indicators import compute_technical_summary
from app.ai.tools.short_term_analytics import (
    compute_emotion_cycle,
    compute_pivot_and_vcp,
    compute_rps_rankings,
)
from app.core.calendar import SHANGHAI_TZ
from app.core.rules import infer_board, normalize_ts_code, split_ts_code
from app.domain.models import Capability, DailyBar, NewsItem, RealtimeQuote, Stock
from app.market.aggregator import MarketAggregator
from app.market.lhb_service import LhbService
from app.market.stock_news import load_stock_news
from app.market.watchlist_service import WatchlistService
from app.providers.router import DataRouter, ProviderUnavailableError
from app.storage.duckdb_store import DuckDBWarehouse

SectorMetadataFetcher = Callable[[str, str], Awaitable[Optional[dict[str, Any]]]]

_RPS_CACHE_TTL_SECONDS = 600.0  # 10 minutes
_SECTOR_NEG_CACHE_TTL_SECONDS = 86400.0  # 24 hours
_SECTOR_FETCHED_CACHE_TTL_SECONDS = 1800.0  # 30 minutes
_RISK_CHECK_CACHE_TTL_SECONDS = 1800.0  # 30 minutes
_RISK_KEYWORDS: tuple[str, ...] = (
    "ST",
    "退市",
    "减持",
    "问询函",
    "警示函",
    "立案",
    "业绩预亏",
    "预减",
    "巨额解禁",
    "质押",
)
_ST_NAME_RE = re.compile(r"^\*?S?\*?ST", re.IGNORECASE)
_ST_RISK_RE = re.compile(
    r"(?<![A-Za-z0-9])\*?S?\*?ST(?![A-Za-z0-9])|退市风险警示",
    re.IGNORECASE,
)


def _matches_risk_keyword(keyword: str, text: str) -> bool:
    if keyword == "ST":
        return bool(_ST_RISK_RE.search(text))
    return keyword in text
_BUNDLE_MAX_CHARS = 6500

BUILTIN_TOOL_NAMES: tuple[str, ...] = (
    # 大盘与情绪 (4)
    "get_market_overview",
    "get_limit_up_ladder",
    "get_market_fund_flow",
    "get_emotion_cycle_metrics",
    # 板块与轮动 (3)
    "get_sector_rankings",
    "get_sector_rotation",
    "get_sector_constituents",
    # 个股与技术 (6)
    "get_stock_profile",
    "get_stock_quote_and_intraday",
    "get_stock_technical_summary",
    "get_stock_fund_flow",
    "get_stock_financials",
    "get_stock_valuation_and_risk_check",
    # 短线实战与全景 (5)
    "get_stock_short_term_snapshot",
    "get_batch_stock_snapshots",
    "get_market_rps_leaders",
    "get_stock_pivot_and_vcp",
    "get_sector_leader_and_sisters",
    # 龙虎榜游资 (3)
    "get_dragon_tiger_daily",
    "get_stock_dragon_tiger_history",
    "get_seat_activity",
    # 选股回测资讯与自选 (4)
    "run_saved_screener",
    "query_backtest_report",
    "search_market_news",
    "get_watchlist",
)


def _aware_shanghai(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


def _clean_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


class BuiltinResearchToolProvider(BaseToolProvider):
    """Implements the 25 canonical read-only A-share research tools consuming only canonical domain models."""

    provider_name = "builtin_a_share"

    def __init__(
        self,
        aggregator: MarketAggregator,
        lhb: LhbService,
        watchlist: WatchlistService,
        router: DataRouter,
        warehouse: DuckDBWarehouse,
        screener: Optional[ScreenerService] = None,
        backtest: Optional[BacktestService] = None,
        sector_metadata_fetcher: Optional[SectorMetadataFetcher] = None,
        *,
        on_demand_sector_timeout: float = 4.0,
        on_demand_risk_timeout: float = 3.5,
    ) -> None:
        self.aggregator = aggregator
        self.lhb = lhb
        self.watchlist = watchlist
        self.router = router
        self.warehouse = warehouse
        self.screener = screener
        self.backtest = backtest
        self._sector_metadata_fetcher = sector_metadata_fetcher
        self._on_demand_sector_timeout = float(on_demand_sector_timeout)
        self._on_demand_risk_timeout = float(on_demand_risk_timeout)

        # Instance-scoped memory caches (isolated per warehouse/provider lifecycle)
        self._rps_frame_cache: Optional[tuple[float, Optional[date], list[dict[str, Any]]]] = None
        self._rps_ranked_cache: dict[tuple[str, int, float], tuple[float, list[dict[str, Any]]]] = {}
        self._sector_neg_cache: dict[str, float] = {}
        self._sector_fetched_cache: dict[str, float] = {}
        self._risk_check_cache: dict[str, float] = {}

    def get_specs(self) -> list[ToolSpec]:
        return [
            # --- 大盘与情绪 ---
            ToolSpec(
                name="get_market_overview",
                domain="大盘与情绪",
                display_name="大盘概览快照",
                description="获取A股6大核心指数、两市成交额、涨跌家数、涨跌停数量与情绪温度(0-100)。",
                parameters={"type": "object", "properties": {}, "required": []},
            ),
            ToolSpec(
                name="get_limit_up_ladder",
                domain="大盘与情绪",
                display_name="连板梯队与涨跌停池",
                description="获取当日连板天梯、涨停家数、最高连板高度、炸板池与跌停池摘要。",
                parameters={
                    "type": "object",
                    "properties": {"top_n": {"type": "integer", "description": "返回最多条数，默认20"}},
                    "required": [],
                },
            ),
            ToolSpec(
                name="get_market_fund_flow",
                domain="大盘与情绪",
                display_name="大盘与ETF资金流",
                description="获取行业主力净流入排行以及核心宽基/行业ETF实时量价追踪。",
                parameters={"type": "object", "properties": {}, "required": []},
            ),
            ToolSpec(
                name="get_emotion_cycle_metrics",
                domain="大盘与情绪",
                display_name="短线情绪周期与连板晋级率",
                description="基于归档涨跌停与次日表现计算连板晋级率(1进2/2板+)、昨涨停平均溢价、核按钮占比、情绪周期阶段与建议仓位上限。",
                parameters={
                    "type": "object",
                    "properties": {"days": {"type": "integer", "description": "统计近N个交易日，范围3-15，默认5"}},
                    "required": [],
                },
            ),
            # --- 板块与轮动 ---
            ToolSpec(
                name="get_sector_rankings",
                domain="板块与轮动",
                display_name="板块涨跌与领涨排行",
                description="按概念或行业获取当前强势/弱势板块涨跌幅、成交额与领涨龙头股。",
                parameters={
                    "type": "object",
                    "properties": {
                        "sector_type": {"type": "string", "enum": ["CONCEPT", "INDUSTRY"], "description": "板块维度"},
                        "top_n": {"type": "integer", "description": "返回前N个，默认15"},
                    },
                    "required": [],
                },
            ),
            ToolSpec(
                name="get_sector_rotation",
                domain="板块与轮动",
                display_name="近N日板块轮动矩阵",
                description="获取近5-10个交易日主线板块强度演变与累计涨幅，判断持续性还是电风扇轮动。",
                parameters={
                    "type": "object",
                    "properties": {
                        "sector_type": {"type": "string", "enum": ["CONCEPT", "INDUSTRY"]},
                        "days": {"type": "integer", "description": "天数，默认5"},
                    },
                    "required": [],
                },
            ),
            ToolSpec(
                name="get_sector_constituents",
                domain="板块与轮动",
                display_name="板块成分与龙头梯队",
                description="查询指定板块名称或关键词关联的成分股列表及实时涨跌幅。",
                parameters={
                    "type": "object",
                    "properties": {"sector_name": {"type": "string", "description": "板块名称，如算力CPO/半导体"}},
                    "required": ["sector_name"],
                },
            ),
            # --- 个股与技术 ---
            ToolSpec(
                name="get_stock_profile",
                domain="个股与技术",
                display_name="个股基本资料",
                description="查询个股所属板块(主板/创业板/科创板/北交所)、行业、概念、总市值与PE/PB估值。",
                parameters={
                    "type": "object",
                    "properties": {"ts_code": {"type": "string", "description": "股票代码，如300308.SZ或300308"}},
                    "required": ["ts_code"],
                },
            ),
            ToolSpec(
                name="get_stock_quote_and_intraday",
                domain="个股与技术",
                display_name="个股实时盘口与分时",
                description="查询个股实时现价、涨跌幅、换手率、量比、涨跌停价及当日分时走势要点。",
                parameters={
                    "type": "object",
                    "properties": {"ts_code": {"type": "string", "description": "股票代码"}},
                    "required": ["ts_code"],
                },
            ),
            ToolSpec(
                name="get_stock_technical_summary",
                domain="个股与技术",
                display_name="确定性技术指标摘要",
                description="由确定性算法计算个股MA5/10/20/60/120/250、MACD、KDJ、RSI14、布林带、ATR14、20日支撑阻力位与量价信号。",
                parameters={
                    "type": "object",
                    "properties": {"ts_code": {"type": "string", "description": "股票代码"}},
                    "required": ["ts_code"],
                },
            ),
            ToolSpec(
                name="get_stock_fund_flow",
                domain="个股与技术",
                display_name="个股量能与筹码区间",
                description="基于近20日量价数据估算个股平均成交成本、20日区间分位与近5日成交额变化。",
                parameters={
                    "type": "object",
                    "properties": {"ts_code": {"type": "string", "description": "股票代码"}},
                    "required": ["ts_code"],
                },
            ),
            ToolSpec(
                name="get_stock_financials",
                domain="个股与技术",
                display_name="个股营收与财务摘要",
                description="查询个股最新报告期营收及同比、归母净利及同比、毛利率、ROE、历期趋势及主营业务营收构成。",
                parameters={
                    "type": "object",
                    "properties": {"ts_code": {"type": "string", "description": "股票代码"}},
                    "required": ["ts_code"],
                },
            ),
            ToolSpec(
                name="get_stock_valuation_and_risk_check",
                domain="个股与技术",
                display_name="历史估值分位与公告排雷体检",
                description="核查历史PE/PB分位、营收与现金流质量，并对近60日公告做减持/问询函/警示函/立案/预亏/解禁/质押排雷（冷门股按需补拉写回）。",
                parameters={
                    "type": "object",
                    "properties": {"ts_code": {"type": "string", "description": "股票代码"}},
                    "required": ["ts_code"],
                },
            ),
            # --- 短线实战与全景 ---
            ToolSpec(
                name="get_stock_short_term_snapshot",
                domain="短线实战与全景",
                display_name="个股短线全景快照（一调多合）",
                description="单股研究首选！一次并行返回基础资料、实时盘口、均线/ATR技术、VCP/枢轴风控、全市场RPS、20日筹码、估值排雷、近30日龙虎榜与最新资讯。",
                parameters={
                    "type": "object",
                    "properties": {"ts_code": {"type": "string", "description": "股票代码，如300308.SZ或300308"}},
                    "required": ["ts_code"],
                },
                max_result_chars=5200,
            ),
            ToolSpec(
                name="get_batch_stock_snapshots",
                domain="短线实战与全景",
                display_name="批量个股短线全景对比",
                description="多股筛选对比首选（最多12只）！一次并行获取实时涨跌/换手、5日量比、趋势状态、RPS20/60、距60日新高%、ATR14%、PE与30日龙虎榜标记。",
                parameters={
                    "type": "object",
                    "properties": {
                        "ts_codes": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "股票代码列表（最多12只）",
                        }
                    },
                    "required": ["ts_codes"],
                },
                max_result_chars=5200,
            ),
            ToolSpec(
                name="get_market_rps_leaders",
                domain="短线实战与全景",
                display_name="全市场 RPS 相对强度榜",
                description="计算A股非ST且满足日均成交额门槛个股的欧奈尔RPS(0-100)及米勒维尼第二阶段趋势模板标记，支持全市场排行或指定代码精准查询。",
                parameters={
                    "type": "object",
                    "properties": {
                        "window_days": {"type": "integer", "enum": [20, 60, 120], "description": "RPS统计周期，默认60"},
                        "industry": {"type": "string", "description": "可选按行业过滤"},
                        "ts_codes": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "可选指定股票代码列表",
                        },
                        "min_avg_amount_yi": {"type": "number", "description": "20日均成交额下限（亿元），默认1.0"},
                        "top_n": {"type": "integer", "description": "返回前N名，默认20"},
                    },
                    "required": [],
                },
            ),
            ToolSpec(
                name="get_stock_pivot_and_vcp",
                domain="短线实战与全景",
                display_name="VCP 波动收缩与关键点风报比",
                description="基于最多250日复权日线与最新实时报价，计算第二阶段趋势模板、VCP收缩序列与地量比、20/60/120日枢轴位、ATR结构止损、2R/3R目标与金字塔加仓梯。",
                parameters={
                    "type": "object",
                    "properties": {"ts_code": {"type": "string", "description": "股票代码"}},
                    "required": ["ts_code"],
                },
            ),
            ToolSpec(
                name="get_sector_leader_and_sisters",
                domain="短线实战与全景",
                display_name="板块领涨龙头与姐妹股确认",
                description="利弗莫尔领涨板块与姐妹股同步确认分析：识别领涨龙头、容量中军、同板块共振度及目标股定位评级，冷门股缺少行业时自动按需补拉并写回缓存。",
                parameters={
                    "type": "object",
                    "properties": {
                        "ts_code": {"type": "string", "description": "股票代码（优先使用）"},
                        "sector_name": {"type": "string", "description": "可选板块/行业名称"},
                    },
                    "required": [],
                },
            ),
            # --- 龙虎榜游资 ---
            ToolSpec(
                name="get_dragon_tiger_daily",
                domain="龙虎榜游资",
                display_name="每日龙虎榜总览",
                description="获取指定交易日（默认最近交易日）龙虎榜上榜股票、上榜原因、净买额、机构净买及知名席位标签。",
                parameters={
                    "type": "object",
                    "properties": {"trade_date": {"type": "string", "description": "可选YYYY-MM-DD"}},
                    "required": [],
                },
            ),
            ToolSpec(
                name="get_stock_dragon_tiger_history",
                domain="龙虎榜游资",
                display_name="个股龙虎榜历史与溢价",
                description="查询个股近90日龙虎榜登榜明细、机构与游资席位，以及上榜次日/3日/5日真实涨跌幅。",
                parameters={
                    "type": "object",
                    "properties": {
                        "ts_code": {"type": "string", "description": "股票代码"},
                        "days": {"type": "integer", "description": "回看天数，默认90"},
                    },
                    "required": ["ts_code"],
                },
            ),
            ToolSpec(
                name="get_seat_activity",
                domain="龙虎榜游资",
                display_name="营业部/游资席位反查",
                description="反查某营业部或知名游资标签（如章盟主、机构、呼家楼、拉萨散户）近期操作个股与次日胜率。",
                parameters={
                    "type": "object",
                    "properties": {
                        "seat_query": {"type": "string", "description": "席位关键词或标签"},
                        "days": {"type": "integer", "description": "回看天数，默认30"},
                    },
                    "required": ["seat_query"],
                },
            ),
            # --- 选股回测资讯与自选 ---
            ToolSpec(
                name="run_saved_screener",
                domain="选股回测资讯",
                display_name="运行已保存选股策略",
                description="运行本地已保存的选股策略并获取当前候选股池及 live_only 防前视状态。",
                parameters={
                    "type": "object",
                    "properties": {"strategy_name": {"type": "string", "description": "策略 ID、名称或关键词（留空运行默认策略）"}},
                    "required": [],
                },
            ),
            ToolSpec(
                name="query_backtest_report",
                domain="选股回测资讯",
                display_name="查询策略回测报告",
                description="查询已归档的 A 股历史回测绩效摘要（总收益、年化、最大回撤、夏普、超额 Alpha 与近期成交）。",
                parameters={
                    "type": "object",
                    "properties": {"strategy_name": {"type": "string", "description": "策略 ID、名称、回测 run_id 或关键词（留空返回最近一条）"}},
                    "required": [],
                },
            ),
            ToolSpec(
                name="search_market_news",
                domain="选股回测资讯",
                display_name="检索快讯与公司公告",
                description="检索财联社/新浪盘中快讯或指定个股的公告与新闻摘要。",
                parameters={
                    "type": "object",
                    "properties": {
                        "ts_code": {"type": "string", "description": "可选股票代码"},
                        "keyword": {"type": "string", "description": "可选检索关键词"},
                        "limit": {"type": "integer", "description": "最多返回条数，默认12"},
                    },
                    "required": [],
                },
            ),
            ToolSpec(
                name="get_watchlist",
                domain="选股回测资讯",
                display_name="我的自选关注池",
                description="获取用户多分组自选股列表、实时价格涨跌幅与研究备注。",
                parameters={
                    "type": "object",
                    "properties": {"group_name": {"type": "string", "description": "可选分组过滤"}},
                    "required": [],
                },
            ),
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        now_iso = datetime.now(SHANGHAI_TZ).isoformat()
        try:
            handler = getattr(self, f"_tool_{name}")
            return await handler(arguments or {}, now_iso)
        except Exception as exc:
            return ToolResult(
                tool_name=name,
                data={"error": str(exc)},
                as_of=now_iso,
                source_provider="error",
                is_degraded=True,
                summary_line=f"{name} 执行异常: {str(exc)[:60]}",
            )

    # ---------- Shared Helpers ----------

    def _is_live_session(self, dt: datetime) -> bool:
        cal = getattr(self.aggregator, "calendar", None)
        return bool(cal.is_live_polling_session(dt)) if cal is not None else False

    async def _fetch_single_quote(self, canon: str) -> tuple[Optional[RealtimeQuote], str, bool]:
        try:
            qenv = await self.aggregator.refresh_quotes([canon])
            matched = next((q for q in qenv.data if q.ts_code == canon), qenv.data[0] if qenv.data else None)
            if matched is not None:
                return matched, qenv.provider_id, qenv.is_degraded
        except (ProviderUnavailableError, asyncio.TimeoutError):
            pass
        cached = getattr(self.aggregator, "_latest_quotes", {}).get(canon)
        if cached is not None:
            return cached, "cache:latest", True
        return None, "none", True

    async def _load_daily_bars(self, canon: str, limit: int = 120) -> tuple[list[DailyBar], str, bool]:
        bars = await self.warehouse.query_daily_bars(canon, adjust="qfq", limit=limit)
        if len(bars) >= 20:
            return bars, "duckdb", False
        end_dt = datetime.now(SHANGHAI_TZ).date()
        lookback_days = 420 if limit > 120 else 365
        start_dt = end_dt - timedelta(days=lookback_days)
        try:
            env = await self.router.fetch(
                Capability.DAILY_BAR, "fetch_daily_bars", canon, start_dt, end_dt, accept=bool,
            )
            if env.data:
                await self.warehouse.upsert_daily_bars(env.data)
                bars = await self.warehouse.query_daily_bars(canon, adjust="qfq", limit=limit)
                return bars, env.provider_id, env.is_degraded
        except (ProviderUnavailableError, asyncio.TimeoutError):
            pass
        return bars, "duckdb", len(bars) < 5

    @staticmethod
    def _compute_fund_flow_20d(bars: list[DailyBar]) -> dict[str, Any]:
        recent = bars[-20:]
        if not recent:
            return {"has_data": False}
        hi20 = max(b.high for b in recent)
        lo20 = min(b.low for b in recent)
        cur = recent[-1].close
        pos_pct = round((cur - lo20) / (hi20 - lo20) * 100.0, 1) if hi20 > lo20 else 50.0

        # Pair only bars with valid positive amount AND volume so missing amounts never distort VWAP
        paired = [b for b in recent if b.amount is not None and float(b.amount) > 0 and b.volume > 0]
        valid_amts = [float(b.amount) for b in recent if b.amount is not None and float(b.amount) > 0]
        avg_daily_amount: Optional[float] = (
            round(sum(valid_amts) / len(valid_amts), 2) if valid_amts else None
        )

        min_px = lo20 * 0.5 if lo20 > 0 else 0.0
        max_px = hi20 * 2.0 if hi20 > 0 else float("inf")
        vwap: Optional[float] = None
        vwap_method = "typical_price_vwap"

        if paired and len(paired) >= max(1, math.ceil(len(recent) * 0.8)):
            p_amt = sum(float(b.amount) for b in paired)
            p_vol = sum(float(b.volume) for b in paired)
            if p_vol > 0 and p_amt > 0:
                raw_vwap = p_amt / p_vol
                if min_px <= raw_vwap <= max_px:
                    vwap = round(raw_vwap, 2)
                    vwap_method = "amount_volume"
                elif min_px <= raw_vwap / 100.0 <= max_px:
                    vwap = round(raw_vwap / 100.0, 2)
                    vwap_method = "amount_volume_lot_adjusted"
                elif min_px <= raw_vwap * 100.0 <= max_px:
                    vwap = round(raw_vwap * 100.0, 2)
                    vwap_method = "amount_volume_unit_adjusted"

        if vwap is None:
            vol_bars = [b for b in recent if b.volume > 0]
            if vol_bars:
                w_sum = sum(((b.high + b.low + b.close) / 3.0) * float(b.volume) for b in vol_bars)
                v_sum = sum(float(b.volume) for b in vol_bars)
                vwap = round(w_sum / v_sum, 2) if v_sum > 0 else round(cur, 2)
                vwap_method = "typical_price_vwap"
            else:
                vwap = round(cur, 2)
                vwap_method = "latest_close"

        return {
            "has_data": True,
            "vwap_20d": vwap,
            "vwap_method": vwap_method,
            "amount_coverage_days": len(valid_amts),
            "sample_days": len(recent),
            "range_20d_low": lo20,
            "range_20d_high": hi20,
            "position_20d_pct": pos_pct,
            "avg_daily_amount_20d": avg_daily_amount,
            "recent_5d": [
                {"date": b.trade_date.isoformat(), "change_pct": b.change_pct, "amount": b.amount}
                for b in recent[-5:]
            ],
        }

    async def _get_rps_rankings(
        self,
        *,
        window_days: int = 60,
        min_avg_amount_yi: float = 1.0,
    ) -> tuple[Optional[date], list[dict[str, Any]], bool]:
        win = window_days if window_days in (20, 60, 120) else 60
        min_amt = max(0.0, float(min_avg_amount_yi))
        now_mono = time.monotonic()

        frame_hit = False
        as_of_date: Optional[date] = None
        frame_rows: list[dict[str, Any]] = []
        if self._rps_frame_cache is not None:
            cached_mono, cached_date, cached_rows = self._rps_frame_cache
            if cached_rows and (now_mono - cached_mono) <= _RPS_CACHE_TTL_SECONDS:
                as_of_date = cached_date
                frame_rows = cached_rows
                frame_hit = True

        if not frame_hit:
            as_of_date, frame_rows = await self.warehouse.query_market_rps_frame()
            if frame_rows:
                prev_date = self._rps_frame_cache[1] if self._rps_frame_cache else None
                if prev_date != as_of_date:
                    self._rps_ranked_cache.clear()
                self._rps_frame_cache = (time.monotonic(), as_of_date, frame_rows)

        date_key = as_of_date.isoformat() if as_of_date else "none"
        r_key = (date_key, win, round(min_amt, 4))
        cached_ranked = self._rps_ranked_cache.get(r_key)
        if cached_ranked is not None and (now_mono - cached_ranked[0]) <= _RPS_CACHE_TTL_SECONDS and frame_hit:
            return as_of_date, cached_ranked[1], True

        ranked = compute_rps_rankings(frame_rows, window_days=win, min_avg_amount_yi=min_amt)
        if ranked:
            self._rps_ranked_cache[r_key] = (time.monotonic(), ranked)
        return as_of_date, ranked, frame_hit

    async def _default_sector_metadata_fetcher(self, ts_code: str, sector_name: str) -> Optional[dict[str, Any]]:
        """Bounded free-source industry/concept & constituent resolver via EastMoney / AkShare."""
        board_name = sector_name.strip()
        stock_name = ""
        resolved_from_stock = False

        if ts_code and not board_name:
            sym, ex = split_ts_code(ts_code)
            try:
                import akshare as ak  # type: ignore[import-untyped]

                df = await asyncio.to_thread(ak.stock_individual_info_em, symbol=sym)
                for row in df.to_dict("records"):
                    key = str(row.get("item") or "").strip()
                    val = str(row.get("value") or "").strip()
                    if key == "行业" and val and val != "-":
                        board_name = val
                        resolved_from_stock = True
                    elif key == "股票简称" and val:
                        stock_name = val
            except Exception:
                pass

            if not board_name:
                try:
                    secid = f"{'1' if ex == 'SH' else '0'}.{sym}"
                    async with httpx.AsyncClient(timeout=3.0, follow_redirects=True) as client:
                        resp = await client.get(
                            f"https://push2.eastmoney.com/api/qt/stock/get?secid={secid}&fields=f57,f58,f127",
                            headers={"Referer": "https://quote.eastmoney.com/"},
                        )
                        resp.raise_for_status()
                        d = resp.json().get("data") or {}
                        ind_val = str(d.get("f127") or "").strip()
                        if ind_val and ind_val != "-":
                            board_name = ind_val
                            resolved_from_stock = True
                        if not stock_name:
                            stock_name = str(d.get("f58") or "").strip()
                except Exception:
                    pass

        if not board_name:
            return None

        board_type = "INDUSTRY" if resolved_from_stock else ""
        peers: list[dict[str, Any]] = []
        try:
            import akshare as ak  # type: ignore[import-untyped]

            cons_df = None
            try:
                cons_df = await asyncio.to_thread(ak.stock_board_industry_cons_em, symbol=board_name)
                if cons_df is not None and len(cons_df) > 0:
                    board_type = "INDUSTRY"
            except Exception:
                cons_df = None
            if (cons_df is None or len(cons_df) == 0) and sector_name:
                try:
                    cons_df = await asyncio.to_thread(ak.stock_board_concept_cons_em, symbol=board_name)
                    if cons_df is not None and len(cons_df) > 0:
                        board_type = "CONCEPT"
                except Exception:
                    cons_df = None
            if cons_df is not None and len(cons_df) > 0:
                for row in cons_df.to_dict("records")[:30]:
                    raw_code = str(row.get("代码") or "").strip()
                    if not raw_code:
                        continue
                    try:
                        canon_peer = normalize_ts_code(raw_code)
                    except ValueError:
                        continue
                    peer_entry: dict[str, Any] = {
                        "ts_code": canon_peer,
                        "name": str(row.get("名称") or canon_peer).strip(),
                    }
                    if board_type == "CONCEPT":
                        peer_entry["concepts"] = [board_name]
                    else:
                        peer_entry["industry"] = board_name
                    peers.append(peer_entry)
        except Exception:
            pass

        if not board_type:
            return None

        if board_type == "CONCEPT":
            return {
                "board_type": "CONCEPT",
                "sector_name": board_name,
                "industry": "",
                "stock_name": stock_name,
                "concepts": [board_name],
                "peers": peers,
                "source": "akshare+eastmoney",
            }
        return {
            "board_type": "INDUSTRY",
            "sector_name": board_name,
            "industry": board_name,
            "stock_name": stock_name,
            "concepts": [],
            "peers": peers,
            "source": "akshare+eastmoney",
        }

    async def _write_through_sector_metadata(
        self,
        *,
        canon: Optional[str],
        target_stock: Optional[Stock],
        board_type: str = "INDUSTRY",
        industry: str,
        concepts: list[str],
        stock_name: str,
        raw_peers: list[Any],
    ) -> None:
        is_concept = board_type.upper() == "CONCEPT"
        write_ind = "" if is_concept else industry
        new_stocks: list[Stock] = []
        updates: list[tuple[str, str, list[str]]] = []

        if canon:
            if target_stock is None:
                sym, ex = split_ts_code(canon)
                new_stocks.append(
                    Stock(
                        ts_code=canon,
                        symbol=sym,
                        name=stock_name or canon,
                        exchange=ex,
                        board=infer_board(canon),
                        industry=write_ind,
                        concepts=concepts,
                    )
                )
            else:
                updates.append((canon, write_ind, concepts))

        parsed_peers: list[tuple[str, str, str, list[str], Optional[float], Optional[float], Optional[float]]] = []
        for item in raw_peers:
            if isinstance(item, Stock):
                p_code = item.ts_code
                p_name = item.name or p_code
                p_ind = item.industry if is_concept else (item.industry or write_ind)
                p_concepts = list(dict.fromkeys(list(item.concepts) + (concepts if is_concept else [])))
                p_mv = item.total_mv
                p_pe = item.pe_ttm
                p_pb = item.pb
            elif isinstance(item, dict):
                raw_c = str(item.get("ts_code") or item.get("code") or "").strip()
                if not raw_c:
                    continue
                try:
                    p_code = normalize_ts_code(raw_c)
                except ValueError:
                    continue
                p_name = str(item.get("name") or p_code).strip()
                raw_item_ind = str(item.get("industry") or "").strip()
                p_ind = raw_item_ind if is_concept else (raw_item_ind or write_ind)
                item_concepts = [str(c).strip() for c in (item.get("concepts") or []) if str(c).strip()]
                p_concepts = list(dict.fromkeys(item_concepts + (concepts if is_concept else [])))
                p_mv = _clean_float(item.get("total_mv"))
                p_pe = _clean_float(item.get("pe_ttm"))
                p_pb = _clean_float(item.get("pb"))
            else:
                continue
            parsed_peers.append((p_code, p_name, p_ind, p_concepts, p_mv, p_pe, p_pb))

        if parsed_peers:
            existing_rows = await asyncio.gather(*(self.warehouse.get_stock(p[0]) for p in parsed_peers))
            for (p_code, p_name, p_ind, p_concepts, p_mv, p_pe, p_pb), existing in zip(parsed_peers, existing_rows, strict=True):
                if existing is None:
                    sym, ex = split_ts_code(p_code)
                    new_stocks.append(
                        Stock(
                            ts_code=p_code,
                            symbol=sym,
                            name=p_name,
                            exchange=ex,
                            board=infer_board(p_code),
                            industry=p_ind,
                            concepts=p_concepts,
                            total_mv=p_mv,
                            pe_ttm=p_pe,
                            pb=p_pb,
                        )
                    )
                else:
                    updates.append((p_code, p_ind, p_concepts))

        if new_stocks:
            await self.warehouse.upsert_stocks(new_stocks)
        if updates:
            await self.warehouse.update_stock_sector_metadata(updates)

    async def _collect_sector_leader_and_sisters_data(
        self,
        canon: Optional[str],
        sector_name: str,
        now_dt: datetime,
    ) -> tuple[dict[str, Any], str, bool]:
        if canon is None and not sector_name:
            return (
                {
                    "ts_code": None,
                    "sector_name": "",
                    "sector_coverage": "missing",
                    "peer_count": 0,
                    "leader": None,
                    "core": None,
                    "sister_confirmation": {"status": "数据缺失", "up_5d_ratio_pct": None, "up_1d_ratio_pct": None, "rps80_ratio_pct": None},
                    "target_role": None,
                    "target_rank": None,
                    "peers": [],
                    "degraded_reason": "必须提供 ts_code 或 sector_name",
                },
                "local",
                True,
            )

        target_stock = await self.warehouse.get_stock(canon) if canon else None
        resolved_sector = (
            target_stock.industry.strip() if target_stock and target_stock.industry else ""
        ) or sector_name

        peers: list[Stock] = []
        if resolved_sector:
            peers = await self.warehouse.query_stocks(industry=resolved_sector, limit=50, offset=0)
            if not peers and not (target_stock and target_stock.industry.strip()):
                all_cand = await self.warehouse.query_stocks(search=resolved_sector, limit=50, offset=0)
                peers = [
                    s for s in all_cand
                    if resolved_sector in s.industry or any(resolved_sector in c for c in s.concepts)
                ]

        sector_coverage = "local"
        prov_parts: list[str] = ["duckdb"] if peers else []
        degraded_reasons: list[str] = []

        needs_fetch = (canon is not None and not (target_stock and target_stock.industry.strip())) or len(peers) < 3
        cache_id = f"code:{canon}" if canon else f"sec:{resolved_sector}"
        now_mono = time.monotonic()

        if needs_fetch:
            neg_hit = (
                (cache_id in self._sector_neg_cache and (now_mono - self._sector_neg_cache[cache_id]) < _SECTOR_NEG_CACHE_TTL_SECONDS)
                or (
                    bool(resolved_sector)
                    and f"sec:{resolved_sector}" in self._sector_neg_cache
                    and (now_mono - self._sector_neg_cache[f"sec:{resolved_sector}"]) < _SECTOR_NEG_CACHE_TTL_SECONDS
                )
            )
            fetched_recently = (
                cache_id in self._sector_fetched_cache
                and (now_mono - self._sector_fetched_cache[cache_id]) < _SECTOR_FETCHED_CACHE_TTL_SECONDS
            )

            if neg_hit:
                degraded_reasons.append("24小时负缓存命中（上游行业补拉暂不可用）")
            elif not fetched_recently:
                fetcher = self._sector_metadata_fetcher or self._default_sector_metadata_fetcher
                fetched: Optional[dict[str, Any]] = None
                fetch_err: Optional[str] = None
                try:
                    fetched = await asyncio.wait_for(
                        fetcher(canon or "", resolved_sector),
                        timeout=self._on_demand_sector_timeout,
                    )
                except asyncio.TimeoutError:
                    fetch_err = f"行业元数据补拉超时({self._on_demand_sector_timeout}s)"
                except Exception as exc:
                    fetch_err = f"行业元数据补拉失败({exc})"

                raw_ind = str((fetched or {}).get("industry") or "").strip()
                raw_concepts = [str(c).strip() for c in ((fetched or {}).get("concepts") or []) if str(c).strip()]
                raw_peers = list((fetched or {}).get("peers") or [])
                fetched_board_type = str((fetched or {}).get("board_type") or "").upper()
                if not fetched_board_type:
                    fetched_board_type = "CONCEPT" if (not raw_ind and raw_concepts) else "INDUSTRY"
                if fetched_board_type == "CONCEPT":
                    fetched_ind = ""
                    resolved_board = str(
                        (fetched or {}).get("sector_name") or (raw_concepts[0] if raw_concepts else resolved_sector)
                    ).strip()
                    if resolved_board and resolved_board not in raw_concepts:
                        raw_concepts = [resolved_board, *raw_concepts]
                else:
                    fetched_ind = raw_ind or resolved_sector
                    resolved_board = str((fetched or {}).get("sector_name") or fetched_ind).strip()

                if fetch_err or not fetched or (not fetched_ind and not raw_concepts and not raw_peers):
                    self._sector_neg_cache[cache_id] = time.monotonic()
                    if resolved_sector:
                        self._sector_neg_cache[f"sec:{resolved_sector}"] = time.monotonic()
                    degraded_reasons.append(fetch_err or "上游未返回有效行业归属与成分股")
                else:
                    stock_name = str(fetched.get("stock_name") or "").strip()
                    await self._write_through_sector_metadata(
                        canon=canon,
                        target_stock=target_stock,
                        board_type=fetched_board_type,
                        industry=fetched_ind,
                        concepts=raw_concepts,
                        stock_name=stock_name,
                        raw_peers=raw_peers,
                    )
                    resolved_sector = resolved_board or resolved_sector
                    target_stock = await self.warehouse.get_stock(canon) if canon else None
                    if fetched_board_type == "CONCEPT":
                        all_cand = await self.warehouse.query_stocks(search=resolved_sector, limit=50, offset=0)
                        peers = [
                            s for s in all_cand
                            if any(resolved_sector in c for c in s.concepts) or resolved_sector in s.industry
                        ]
                    else:
                        peers = await self.warehouse.query_stocks(industry=resolved_sector, limit=50, offset=0)
                    has_sister_peers = len(peers) >= 2 if canon else bool(peers)
                    if has_sister_peers:
                        self._sector_fetched_cache[cache_id] = time.monotonic()
                        sector_coverage = "fetched"
                    else:
                        self._sector_neg_cache[cache_id] = time.monotonic()
                        degraded_reasons.append("已写入板块元数据但暂未获取到同板块姐妹股成分")
                    prov_parts.append(str(fetched.get("source") or "on_demand"))

        if not resolved_sector or not peers or (canon is not None and not any(s.ts_code != canon for s in peers)):
            return (
                {
                    "ts_code": canon,
                    "sector_name": resolved_sector,
                    "sector_coverage": "missing",
                    "peer_count": 0,
                    "leader": None,
                    "core": None,
                    "sister_confirmation": {
                        "status": "数据缺失",
                        "up_5d_ratio_pct": None,
                        "up_1d_ratio_pct": None,
                        "rps80_ratio_pct": None,
                    },
                    "target_role": None,
                    "target_rank": None,
                    "peers": [],
                    "degraded_reason": "; ".join(degraded_reasons) or "本地缺少所属行业与同板块成分股",
                },
                "+".join(dict.fromkeys(prov_parts)) or "duckdb",
                True,
            )

        if target_stock is not None and all(s.ts_code != target_stock.ts_code for s in peers):
            peers = [target_stock, *peers]
        peer_subset = peers[:30]
        peer_codes = [s.ts_code for s in peer_subset]

        async def _load_quotes() -> tuple[dict[str, RealtimeQuote], str, bool]:
            try:
                qenv = await self.aggregator.refresh_quotes(peer_codes)
                return {q.ts_code: q for q in qenv.data}, qenv.provider_id, qenv.is_degraded
            except (ProviderUnavailableError, asyncio.TimeoutError):
                latest = getattr(self.aggregator, "_latest_quotes", {})
                return {c: latest[c] for c in peer_codes if c in latest}, "duckdb_bars", True

        (qmap, q_prov, quotes_degraded), bars_map, (_, rps_rows, _) = await asyncio.gather(
            _load_quotes(),
            self.warehouse.query_daily_bars_batch(peer_codes, adjust="qfq", limit_per_stock=25),
            self._get_rps_rankings(window_days=60, min_avg_amount_yi=1.0),
        )
        rps_by_code = {r["ts_code"]: r for r in rps_rows}
        if q_prov and q_prov not in prov_parts:
            prov_parts.append(q_prov)

        enriched_peers: list[dict[str, Any]] = []
        for s in peer_subset:
            bars = bars_map.get(s.ts_code) or []
            q = qmap.get(s.ts_code)
            use_quote = q is not None and (
                not bars or _aware_shanghai(q.trade_time).date() > bars[-1].trade_date
                or (
                    _aware_shanghai(q.trade_time).date() == bars[-1].trade_date
                    and self._is_live_session(now_dt)
                    and now_dt.time() < datetime.strptime("15:00", "%H:%M").time()
                )
            )
            latest_px = float(q.price) if (use_quote and q is not None and q.price > 0) else (bars[-1].close if bars else None)
            chg_1d = round(float(q.change_pct), 2) if (use_quote and q is not None) else (round(bars[-1].change_pct, 2) if bars else None)

            chg_5d: Optional[float] = None
            if latest_px is not None and bars:
                if use_quote and len(bars) >= 5 and bars[-5].close > 0:
                    chg_5d = round((latest_px / bars[-5].close - 1.0) * 100.0, 2)
                elif len(bars) >= 6 and bars[-6].close > 0:
                    chg_5d = round((bars[-1].close / bars[-6].close - 1.0) * 100.0, 2)
                elif len(bars) >= 2 and bars[0].close > 0:
                    chg_5d = round((latest_px / bars[0].close - 1.0) * 100.0, 2)

            chg_20d: Optional[float] = None
            if latest_px is not None and len(bars) >= 21 and bars[-21].close > 0:
                chg_20d = round((latest_px / bars[-21].close - 1.0) * 100.0, 2)

            bar_amts = [float(b.amount) for b in bars[-20:] if b.amount is not None and b.amount > 0]
            avg_amt_20d = (sum(bar_amts) / len(bar_amts)) if bar_amts else (float(q.amount) if q and q.amount > 0 else 0.0)
            rps_entry = rps_by_code.get(s.ts_code)
            rps_60 = rps_entry["rps_60"] if rps_entry else None
            enriched_peers.append(
                {
                    "ts_code": s.ts_code,
                    "name": s.name,
                    "price": round(latest_px, 2) if latest_px is not None else None,
                    "change_1d_pct": chg_1d,
                    "change_5d_pct": chg_5d,
                    "change_20d_pct": chg_20d,
                    "avg_amount_yi": round(avg_amt_20d / 1e8, 2) if avg_amt_20d > 0 else None,
                    "total_mv_yi": round(s.total_mv / 1e8, 2) if s.total_mv else None,
                    "rps_60": rps_60,
                    "_amt_raw": avg_amt_20d,
                    "_mv_raw": float(s.total_mv or 0.0),
                }
            )

        def _momentum_key(item: dict[str, Any]) -> tuple[float, float, float, str]:
            c5 = item["change_5d_pct"] if item["change_5d_pct"] is not None else -999.0
            c1 = item["change_1d_pct"] if item["change_1d_pct"] is not None else -999.0
            r60 = item["rps_60"] if item["rps_60"] is not None else -1.0
            return (-c5, -c1, -r60, item["ts_code"])

        ranked_peers = sorted(enriched_peers, key=_momentum_key)
        leader = dict(ranked_peers[0]) if ranked_peers else None
        core_pool = sorted(
            enriched_peers,
            key=lambda it: (-(it["_amt_raw"] if it["_amt_raw"] > 0 else it["_mv_raw"]), -it["_mv_raw"], it["ts_code"]),
        )
        core = dict(core_pool[0]) if core_pool else None

        # Sister confirmation metrics
        c5_vals = [it["change_5d_pct"] for it in ranked_peers if it["change_5d_pct"] is not None]
        c1_vals = [it["change_1d_pct"] for it in ranked_peers if it["change_1d_pct"] is not None]
        rps_vals = [it["rps_60"] for it in ranked_peers if it["rps_60"] is not None]

        up_5d_ratio = round(sum(1 for v in c5_vals if v > 0) / len(c5_vals) * 100.0, 1) if c5_vals else None
        up_1d_ratio = round(sum(1 for v in c1_vals if v > 0) / len(c1_vals) * 100.0, 1) if c1_vals else None
        rps80_ratio = round(sum(1 for v in rps_vals if v >= 80.0) / len(rps_vals) * 100.0, 1) if rps_vals else None

        primary_up_ratio = up_5d_ratio if up_5d_ratio is not None else up_1d_ratio
        if primary_up_ratio is None:
            sister_status = "分化"
        elif primary_up_ratio >= 60.0 or (up_1d_ratio is not None and up_1d_ratio >= 60.0 and (rps80_ratio or 0.0) >= 30.0):
            sister_status = "强共振"
        elif primary_up_ratio < 30.0 and (up_1d_ratio is None or up_1d_ratio < 35.0):
            sister_status = "孤军奋战"
        else:
            sister_status = "分化"

        target_role: Optional[str] = None
        target_rank: Optional[int] = None
        if canon:
            for idx, item in enumerate(ranked_peers, start=1):
                if item["ts_code"] == canon:
                    target_rank = idx
                    c5 = item["change_5d_pct"] or 0.0
                    c1 = item["change_1d_pct"] or 0.0
                    r60 = item["rps_60"] or 0.0
                    if idx == 1 and (c5 > 0 or c1 > 0):
                        target_role = "真龙头"
                    elif idx <= max(2, math.ceil(len(ranked_peers) * 0.35)) and (c5 > 0 or c1 > 0 or r60 >= 75.0):
                        target_role = "前排强势"
                    elif c5 >= 0 or c1 > 0:
                        target_role = "后排补涨"
                    else:
                        target_role = "掉队杂毛"
                    break

        def _strip_internal(item: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
            if item is None:
                return None
            return {k: v for k, v in item.items() if not k.startswith("_")}

        clean_peers = [_strip_internal(p) for p in ranked_peers[:10]]
        is_degraded = (
            sector_coverage == "missing"
            or (quotes_degraded and not any(p["change_1d_pct"] is not None for p in ranked_peers))
            or bool(degraded_reasons)
        )
        return (
            {
                "ts_code": canon,
                "sector_name": resolved_sector,
                "sector_coverage": sector_coverage,
                "peer_count": len(ranked_peers),
                "leader": _strip_internal(leader),
                "core": _strip_internal(core),
                "sister_confirmation": {
                    "status": sister_status,
                    "up_5d_ratio_pct": up_5d_ratio,
                    "up_1d_ratio_pct": up_1d_ratio,
                    "rps80_ratio_pct": rps80_ratio,
                },
                "target_role": target_role,
                "target_rank": target_rank,
                "peers": clean_peers,
                "degraded_reason": "; ".join(degraded_reasons) if degraded_reasons else None,
            },
            "+".join(dict.fromkeys(prov_parts)) or "duckdb",
            is_degraded,
        )

    async def _collect_valuation_and_risk_data(
        self,
        canon: str,
        now_dt: datetime,
    ) -> tuple[dict[str, Any], str, bool]:
        stock, val_pct, fin_rep, all_notices = await asyncio.gather(
            self.warehouse.get_stock(canon),
            self.warehouse.query_valuation_percentiles(canon),
            self.warehouse.query_latest_financial(canon),
            self.warehouse.query_news(ts_code=canon, news_type="NOTICE", limit=30),
        )

        cutoff_180d = now_dt - timedelta(days=180)
        cutoff_60d = now_dt - timedelta(days=60)
        notices_180d = [n for n in all_notices if _aware_shanghai(n.published_at) >= cutoff_180d]

        prov_parts: list[str] = []
        degraded_reasons: list[str] = []
        now_mono = time.monotonic()

        # 1) On-demand announcements write-through if local 180d notices are missing
        if notices_180d:
            announcements_coverage = "local_fresh"
            prov_parts.append("duckdb")
        else:
            ann_key = f"ann:{canon}"
            last_check = self._risk_check_cache.get(ann_key)
            if last_check is not None and (now_mono - last_check) < _RISK_CHECK_CACHE_TTL_SECONDS:
                announcements_coverage = "missing"
                degraded_reasons.append("30分钟内已探测过公告源但仍无近180日公告")
            else:
                self._risk_check_cache[ann_key] = now_mono
                announcements_coverage = "missing"
                try:
                    env = await asyncio.wait_for(
                        self.router.fetch(
                            Capability.STOCK_ANNOUNCEMENTS,
                            "fetch_stock_announcements",
                            canon,
                            20,
                            cache_key=f"ann:{canon}:20",
                            ttl_seconds=_RISK_CHECK_CACHE_TTL_SECONDS,
                            per_attempt_timeout=self._on_demand_risk_timeout,
                            accept=bool,
                        ),
                        timeout=self._on_demand_risk_timeout,
                    )
                    if env.data:
                        normalized_items: list[NewsItem] = []
                        for item in env.data:
                            codes = list(item.related_codes or [])
                            if canon not in codes:
                                codes.append(canon)
                            normalized_items.append(item.model_copy(update={"related_codes": codes, "news_type": "NOTICE"}))
                        await self.warehouse.upsert_news(normalized_items)
                        all_notices = await self.warehouse.query_news(ts_code=canon, news_type="NOTICE", limit=30)
                        notices_180d = [n for n in all_notices if _aware_shanghai(n.published_at) >= cutoff_180d]
                        if notices_180d:
                            announcements_coverage = "fetched"
                            prov_parts.append(env.provider_id)
                        else:
                            degraded_reasons.append("上游未返回近180日有效公告")
                except (ProviderUnavailableError, asyncio.TimeoutError, Exception) as exc:
                    degraded_reasons.append(f"公告补拉失败({exc})")

        # 2) On-demand financial report write-through if missing
        if fin_rep is not None:
            financial_coverage = "local"
            prov_parts.append("duckdb")
        else:
            fin_key = f"fin:{canon}"
            last_check = self._risk_check_cache.get(fin_key)
            if last_check is not None and (now_mono - last_check) < _RISK_CHECK_CACHE_TTL_SECONDS:
                financial_coverage = "missing"
                degraded_reasons.append("30分钟内已探测过财报源但仍缺失")
            else:
                self._risk_check_cache[fin_key] = now_mono
                financial_coverage = "missing"
                try:
                    env = await asyncio.wait_for(
                        self.router.fetch(
                            Capability.FINANCIAL_SUMMARY,
                            "fetch_financial_report",
                            canon,
                            cache_key=f"fin:{canon}",
                            ttl_seconds=_RISK_CHECK_CACHE_TTL_SECONDS,
                            per_attempt_timeout=self._on_demand_risk_timeout,
                            accept=lambda rep: rep is not None,
                        ),
                        timeout=self._on_demand_risk_timeout,
                    )
                    if env.data is not None:
                        await self.warehouse.upsert_financial_report(env.data)
                        fin_rep = env.data
                        financial_coverage = "fetched"
                        prov_parts.append(env.provider_id)
                except (ProviderUnavailableError, asyncio.TimeoutError, Exception) as exc:
                    degraded_reasons.append(f"财报补拉失败({exc})")

        # 3) Risk keyword & financial red-flag scanning
        risk_tags: list[str] = []
        matched_risk_notices: list[dict[str, Any]] = []

        def _add_tag(tag: str) -> None:
            if tag not in risk_tags:
                risk_tags.append(tag)

        if stock is not None:
            if stock.is_st or bool(_ST_NAME_RE.match(stock.name.strip())):
                _add_tag("ST")
            if "退市" in stock.name:
                _add_tag("退市")

        if fin_rep is not None:
            if fin_rep.net_profit < 0:
                _add_tag("业绩亏损")
            if fin_rep.net_profit_yoy is not None and fin_rep.net_profit_yoy <= -30.0:
                _add_tag("业绩大幅下滑")
            if fin_rep.debt_ratio is not None and fin_rep.debt_ratio >= 75.0:
                _add_tag("高资产负债率")
            if fin_rep.guidance_summary:
                for kw in _RISK_KEYWORDS:
                    if _matches_risk_keyword(kw, fin_rep.guidance_summary):
                        _add_tag(kw)

        notices_60d = [n for n in notices_180d if _aware_shanghai(n.published_at) >= cutoff_60d]
        for notice in notices_60d:
            body_text = "" if (notice.content or "").startswith(("http://", "https://")) else (notice.content or "")
            scan_text = f"{notice.title} {body_text}"
            for kw in _RISK_KEYWORDS:
                if _matches_risk_keyword(kw, scan_text):
                    _add_tag(kw)
                    matched_risk_notices.append(
                        {
                            "date": _aware_shanghai(notice.published_at).date().isoformat(),
                            "keyword": kw,
                            "title": notice.title,
                            "source": notice.source,
                        }
                    )

        if announcements_coverage == "missing":
            risk_status = "unverified_announcements_missing"
        elif risk_tags:
            risk_status = "flagged"
        else:
            risk_status = "clear"

        is_degraded = (announcements_coverage == "missing") or (financial_coverage == "missing")
        valuation_block = {
            "has_data": val_pct["has_data"],
            "latest_trade_date": val_pct["latest_trade_date"],
            "pe_ttm": val_pct["latest_pe_ttm"] if val_pct["latest_pe_ttm"] is not None else (stock.pe_ttm if stock else None),
            "pb": val_pct["latest_pb"] if val_pct["latest_pb"] is not None else (stock.pb if stock else None),
            "total_mv": val_pct["latest_total_mv"] if val_pct["latest_total_mv"] is not None else (stock.total_mv if stock else None),
            "circ_mv": val_pct["latest_circ_mv"] if val_pct["latest_circ_mv"] is not None else (stock.circ_mv if stock else None),
            "pe_pct_1y": val_pct["pe_pct_1y"],
            "pe_pct_all": val_pct["pe_pct_all"],
            "pb_pct_1y": val_pct["pb_pct_1y"],
            "pb_pct_all": val_pct["pb_pct_all"],
            "sample_count_1y": val_pct["sample_count_1y"],
            "sample_count_all": val_pct["sample_count_all"],
        }
        financial_quality = (
            {
                "report_period": fin_rep.report_period,
                "announcement_date": fin_rep.announcement_date.isoformat() if fin_rep.announcement_date else None,
                "revenue": fin_rep.revenue,
                "revenue_yoy": fin_rep.revenue_yoy,
                "net_profit": fin_rep.net_profit,
                "net_profit_yoy": fin_rep.net_profit_yoy,
                "deducted_net_profit": fin_rep.deducted_net_profit,
                "gross_margin": fin_rep.gross_margin,
                "net_margin": fin_rep.net_margin,
                "roe": fin_rep.roe,
                "ocf_to_net_profit": fin_rep.ocf_to_net_profit,
                "debt_ratio": fin_rep.debt_ratio,
                "guidance_summary": fin_rep.guidance_summary,
            }
            if fin_rep is not None
            else None
        )
        as_of = val_pct["latest_trade_date"] or (fin_rep.report_period if fin_rep else now_dt.date().isoformat())
        payload = {
            "ts_code": canon,
            "name": stock.name if stock else canon,
            "is_st": bool(stock.is_st) if stock else False,
            "as_of": as_of,
            "announcements_coverage": announcements_coverage,
            "financial_coverage": financial_coverage,
            "valuation": valuation_block,
            "financial_quality": financial_quality,
            "risk_status": risk_status,
            "risk_tags": risk_tags,
            "matched_risk_notices": matched_risk_notices[:10],
            "recent_notices": [
                {
                    "date": _aware_shanghai(n.published_at).date().isoformat(),
                    "title": n.title,
                    "source": n.source,
                }
                for n in notices_180d[:5]
            ],
            "degraded_reason": "; ".join(degraded_reasons) if degraded_reasons else None,
        }
        return payload, "+".join(dict.fromkeys(prov_parts)) or "duckdb", is_degraded

    async def _collect_emotion_cycle_data(self, days: int = 5) -> dict[str, Any]:
        daily_limit_ups, next_day_returns = await self.warehouse.query_limit_up_history(days=days)
        return compute_emotion_cycle(daily_limit_ups, next_day_returns, days=days)

    async def _collect_stock_snapshot_core(
        self,
        canon: str,
        now_dt: datetime,
        *,
        lhb_days: int = 30,
    ) -> dict[str, Any]:
        async def _safe_news() -> tuple[list[NewsItem], str, bool]:
            try:
                return await load_stock_news(
                    self.router, self.warehouse, canon, news_type="FLASH", limit=6, ttl_seconds=120.0
                )
            except Exception:
                return await self.warehouse.query_news(ts_code=canon, news_type="FLASH", limit=6), "duckdb", True

        async def _safe_lhb() -> list[dict[str, Any]]:
            try:
                return await self.lhb.get_stock_history(canon, days=lhb_days)
            except Exception:
                return []

        (
            (live_quote, quote_prov, quote_degraded),
            stock,
            (bars, bars_prov, bars_degraded),
            (rps_as_of, rps_rows, _),
            (val_risk, val_prov, val_degraded),
            lhb_items,
            (news_items, news_prov, news_degraded),
        ) = await asyncio.gather(
            self._fetch_single_quote(canon),
            self.warehouse.get_stock(canon),
            self._load_daily_bars(canon, limit=250),
            self._get_rps_rankings(window_days=60, min_avg_amount_yi=1.0),
            self._collect_valuation_and_risk_data(canon, now_dt),
            _safe_lhb(),
            _safe_news(),
        )

        tech = compute_technical_summary(bars)
        vcp_pivot = compute_pivot_and_vcp(bars, live_quote=live_quote, now=now_dt)
        fund_flow = self._compute_fund_flow_20d(bars)

        rps_match = next((r for r in rps_rows if r["ts_code"] == canon), None)
        rps_summary = {
            "as_of_date": rps_as_of.isoformat() if rps_as_of else None,
            "eligible": rps_match is not None,
            "rank": rps_match["rank"] if rps_match else None,
            "universe_count": len(rps_rows),
            "rps_20": rps_match["rps_20"] if rps_match else None,
            "rps_60": rps_match["rps_60"] if rps_match else None,
            "rps_120": rps_match["rps_120"] if rps_match else None,
            "stage2_passed": rps_match["stage2_passed"] if rps_match else None,
        }

        price_basis = vcp_pivot.get("price_basis", "none")

        def _live_quote_payload(lq: RealtimeQuote) -> dict[str, Any]:
            dist_up: Optional[float] = None
            if lq.limit_up_price and lq.price > 0:
                dist_up = round((lq.limit_up_price - lq.price) / lq.price * 100.0, 2)
            return {
                "price": lq.price,
                "change_pct": lq.change_pct,
                "turnover_rate": lq.turnover_rate,
                "volume_ratio": lq.volume_ratio,
                "amount_yi": round(lq.amount / 1e8, 2) if lq.amount else None,
                "limit_up_price": lq.limit_up_price,
                "dist_to_limit_up_pct": dist_up,
                "is_limit_up": lq.is_limit_up,
                "trade_time": _aware_shanghai(lq.trade_time).isoformat(),
                "price_basis": price_basis,
            }

        if price_basis == "intraday_quote" and live_quote is not None:
            quote_summary = _live_quote_payload(live_quote)
        elif bars:
            latest_bar = bars[-1]
            quote_summary = {
                "price": latest_bar.close,
                "change_pct": latest_bar.change_pct,
                "turnover_rate": latest_bar.turnover_rate,
                "volume_ratio": None,
                "amount_yi": round(latest_bar.amount / 1e8, 2) if latest_bar.amount else None,
                "limit_up_price": None,
                "dist_to_limit_up_pct": None,
                "is_limit_up": False,
                "trade_time": latest_bar.trade_date.isoformat(),
                "price_basis": price_basis,
            }
        elif live_quote is not None:
            quote_summary = _live_quote_payload(live_quote)
        else:
            quote_summary = {
                "price": None,
                "change_pct": None,
                "turnover_rate": None,
                "volume_ratio": None,
                "amount_yi": None,
                "limit_up_price": None,
                "dist_to_limit_up_pct": None,
                "is_limit_up": False,
                "trade_time": None,
                "price_basis": price_basis,
            }

        inst_total = round(
            sum(float(it["inst_net_buy"]) for it in lhb_items if it.get("inst_net_buy") is not None),
            2,
        )
        lhb_summary = {
            "count": len(lhb_items),
            "inst_net_buy_total": inst_total if lhb_items else 0.0,
            "latest": [
                {
                    "trade_date": it.get("trade_date"),
                    "reason": it.get("reason"),
                    "net_buy": it.get("net_buy"),
                    "inst_net_buy": it.get("inst_net_buy"),
                }
                for it in lhb_items[:2]
            ],
        }

        merged_news: list[tuple[datetime, dict[str, Any]]] = []
        seen_titles: set[str] = set()
        for n in news_items:
            pub = _aware_shanghai(n.published_at)
            if n.title not in seen_titles:
                seen_titles.add(n.title)
                merged_news.append(
                    (pub, {"date": pub.date().isoformat(), "type": n.news_type, "title": n.title})
                )
        for rn in val_risk.get("recent_notices") or []:
            title = str(rn.get("title") or "")
            if title and title not in seen_titles:
                seen_titles.add(title)
                try:
                    dt_val = datetime.fromisoformat(f"{rn['date']}T00:00:00+08:00")
                except Exception:
                    dt_val = now_dt
                merged_news.append((dt_val, {"date": rn["date"], "type": "NOTICE", "title": title}))
        merged_news.sort(key=lambda item: item[0], reverse=True)
        news_summary = [entry for _, entry in merged_news[:3]]

        profile_summary = (
            {
                "ts_code": stock.ts_code,
                "name": stock.name,
                "board": stock.board,
                "industry": stock.industry,
                "concepts": stock.concepts[:6],
                "is_st": stock.is_st,
                "total_mv_yi": round(stock.total_mv / 1e8, 1) if stock.total_mv else None,
                "circ_mv_yi": round(stock.circ_mv / 1e8, 1) if stock.circ_mv else None,
                "pe_ttm": stock.pe_ttm,
                "pb": stock.pb,
            }
            if stock is not None
            else {
                "ts_code": canon,
                "name": live_quote.name if live_quote and live_quote.name else canon,
                "found": False,
                "industry": "",
                "concepts": [],
            }
        )

        degraded_parts: list[str] = []
        if quote_degraded:
            degraded_parts.append("quote")
        if bars_degraded or not bars:
            degraded_parts.append("daily_bars")
        if val_degraded:
            degraded_parts.append("valuation_or_risk")
        if news_degraded:
            degraded_parts.append("news")

        return {
            "canon": canon,
            "stock": stock,
            "live_quote": live_quote,
            "quote_prov": quote_prov,
            "quote_degraded": quote_degraded,
            "bars_prov": bars_prov,
            "bars_degraded": bars_degraded,
            "val_prov": val_prov,
            "val_degraded": val_degraded,
            "news_prov": news_prov,
            "news_degraded": news_degraded,
            "profile": profile_summary,
            "quote": quote_summary,
            "tech": tech,
            "vcp_pivot": vcp_pivot,
            "rps": rps_summary,
            "fund_flow": fund_flow,
            "val_risk": val_risk,
            "lhb_summary": lhb_summary,
            "news_summary": news_summary,
            "degraded_parts": degraded_parts,
        }

    # ---------- Multi-Style Panel Stage 1 Bundle Builder ----------

    async def build_stock_snapshot_bundle(self, ts_code: str) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
        """Prefetch all single-stock & market facts once with unified live-quote pricing (<= 6500 chars)."""
        canon = normalize_ts_code(ts_code)
        now_dt = datetime.now(SHANGHAI_TZ)
        t0 = time.perf_counter()

        core, (sector_data, _sec_prov, sec_degraded), emo_data = await asyncio.gather(
            self._collect_stock_snapshot_core(canon, now_dt, lhb_days=90),
            self._collect_sector_leader_and_sisters_data(canon, "", now_dt),
            self._collect_emotion_cycle_data(5),
        )
        total_ms = int((time.perf_counter() - t0) * 1000)

        profile = core["profile"]
        stock_name = str(profile.get("name") or canon)
        q = core["quote"]
        tech = core["tech"]
        vcp_pivot = core["vcp_pivot"]
        tt = vcp_pivot.get("trend_template") or {}
        vcp = vcp_pivot.get("vcp") or {}
        piv = vcp_pivot.get("pivots") or {}
        risk_plan = vcp_pivot.get("risk_plan") or {}
        pyr = vcp_pivot.get("pyramid_levels") or {}
        rps = core["rps"]
        ff = core["fund_flow"]
        vr = core["val_risk"]
        val_blk = vr.get("valuation") or {}
        fin_blk = vr.get("financial_quality") or {}
        lhb_blk = core["lhb_summary"]
        sisters = sector_data.get("sister_confirmation") or {}
        leader = sector_data.get("leader") or {}
        core_stock = sector_data.get("core") or {}

        header_price = vcp_pivot.get("reference_price") if vcp_pivot.get("reference_price") is not None else q.get("price")
        snap_lines = [
            f"### {stock_name}({canon}) 短线实战共享事实快照 | price_basis={vcp_pivot.get('price_basis')} | as_of={vcp_pivot.get('as_of_date') or now_dt.date().isoformat()}",
            "",
            "【标的档案与实时盘口】",
            (
                f"- 行业:{profile.get('industry') or '未知'} | 板块:{profile.get('board') or '-'} | "
                f"总市值:{profile.get('total_mv_yi')}亿 | 档案PE_TTM(基础表):{profile.get('pe_ttm')} | 档案PB:{profile.get('pb')} | ST:{profile.get('is_st')}"
            ),
            (
                f"- 报价基准({q.get('price_basis')}): 现价/基准={header_price} | 涨跌幅={q.get('change_pct')}% | "
                f"换手={q.get('turnover_rate')}% | 量比={q.get('volume_ratio')} | 距涨停={q.get('dist_to_limit_up_pct')}% | "
                f"报价时间={q.get('trade_time')}"
            ),
            "",
            "【均线技术、RPS与20日筹码】",
            (
                f"- 均线(完成日线): MA5={tech.get('ma5')} MA10={tech.get('ma10')} MA20={tech.get('ma20')} "
                f"MA60={tech.get('ma60')} MA250={tech.get('ma250')} | MACD_hist={((tech.get('macd') or {}).get('hist'))} | "
                f"RSI14={tech.get('rsi14')} | 信号={','.join(tech.get('signals') or [])}"
            ),
            (
                f"- 波动与成本: ATR14={tech.get('atr14')}({tech.get('atr14_pct')}%) | 20日VWAP={ff.get('vwap_20d')} | "
                f"20日区间分位={ff.get('position_20d_pct')}% | RPS20={rps.get('rps_20')} RPS60={rps.get('rps_60')} "
                f"RPS120={rps.get('rps_120')} (全市场{rps.get('rank')}/{rps.get('universe_count')}, Stage2={rps.get('stage2_passed')})"
            ),
            "",
            "【VCP形态、关键枢轴与风控计划】",
            (
                f"- 第二阶段模板={tt.get('passed')}({tt.get('passed_count')}/{tt.get('total_checks')}) | "
                f"VCP收缩={vcp.get('contractions_pct')} 收敛={vcp.get('is_contracting')} | "
                f"完成日线地量比={vcp.get('vcp_dryup_vol_ratio')}(窒息量={vcp.get('is_dryup')}) | "
                f"盘中预估量比={vcp_pivot.get('intraday_projected_vol_ratio')}"
            ),
            (
                f"- 枢轴={piv.get('pivot_price')} (20d={piv.get('pivot_20d')}, 60d={piv.get('pivot_60d')}) | "
                f"偏离={piv.get('pivot_distance_pct')}% ({piv.get('buy_zone_status')}) | "
                f"结构止损={risk_plan.get('stop_loss_price')}({risk_plan.get('stop_loss_pct')}%, 锚={risk_plan.get('stop_basis')}, <=8%:{risk_plan.get('stop_loss_within_8pct')})"
            ),
            (
                f"- 目标梯: 2R={risk_plan.get('target_2r')}(R:R={risk_plan.get('rr_to_2r')}) / 3R={risk_plan.get('target_3r')} | "
                f"试仓={pyr.get('probe_entry')}(25%) -> 加1={pyr.get('add_1_trigger')}(35%) -> 加2={pyr.get('add_2_trigger')}(40%)"
            ),
        ]
        if vcp_pivot.get("missing_history_warning"):
            snap_lines.append(f"- 历史提示: {vcp_pivot['missing_history_warning']}")

        snap_lines.extend(
            [
                "",
                "【板块领涨龙头与姐妹股确认】",
                (
                    f"- 板块={sector_data.get('sector_name') or '未知'} (coverage={sector_data.get('sector_coverage')}, 样本={sector_data.get('peer_count')}) | "
                    f"共振={sisters.get('status')}(5日红盘率={sisters.get('up_5d_ratio_pct')}%, RPS>=80占比={sisters.get('rps80_ratio_pct')}%) | "
                    f"目标定位={sector_data.get('target_role') or '未知'}"
                ),
                (
                    f"- 龙头={leader.get('name')}({leader.get('ts_code')}, 5日{leader.get('change_5d_pct')}%) | "
                    f"中军={core_stock.get('name')}({core_stock.get('ts_code')}, 日均{core_stock.get('avg_amount_yi')}亿)"
                    if leader
                    else f"- 板块数据受限: {sector_data.get('degraded_reason') or '无可用同板块成分'}"
                ),
                "",
                "【短线情绪周期】",
                (
                    f"- as_of={emo_data.get('as_of_date')} | 阶段=「{emo_data.get('cycle_stage')}」 | "
                    f"建议总仓位={emo_data.get('position_cap_range')} | 涨停={emo_data.get('sealed_count')} 炸板={emo_data.get('broken_count')} "
                    f"跌停={emo_data.get('limit_down_count')} 封板率={emo_data.get('seal_rate_pct')}% 最高={emo_data.get('max_consecutive_boards')}板"
                ),
                (
                    f"- 1进2={emo_data.get('promotion_1_to_2_pct')}% | 2板+晋级={emo_data.get('promotion_2plus_pct')}% | "
                    f"昨涨停今溢价={emo_data.get('prev_limit_up_avg_pct')}% | 核按钮占比={emo_data.get('nuclear_button_pct')}% | degraded={emo_data.get('is_degraded')}"
                ),
                "",
                "【估值分位、财报与公告排雷】",
                (
                    f"- 历史估值快照({val_blk.get('latest_trade_date') or '未知'}): PE_TTM={val_blk.get('pe_ttm')}, "
                    f"PE_1Y分位={val_blk.get('pe_pct_1y')}% (全历史={val_blk.get('pe_pct_all')}%), "
                    f"PB={val_blk.get('pb')}, PB_1Y分位={val_blk.get('pb_pct_1y')}% | "
                    f"公告覆盖={vr.get('announcements_coverage')} | 财报覆盖={vr.get('financial_coverage')}"
                ),
                (
                    f"- 最新财报({fin_blk.get('report_period')}): 营收同比={fin_blk.get('revenue_yoy')}% | "
                    f"净利同比={fin_blk.get('net_profit_yoy')}% | ROE={fin_blk.get('roe')}% | 现金流/净利={fin_blk.get('ocf_to_net_profit')}"
                    if fin_blk
                    else "- 最新财报: 缺失"
                ),
                (
                    f"- 排雷状态={vr.get('risk_status')} | 风险标签={vr.get('risk_tags') or []} | "
                    f"命中公告={'; '.join(n['title'] for n in (vr.get('matched_risk_notices') or [])[:3]) or '无'}"
                ),
            ]
        )
        news_text = "; ".join(f"[{n['date']}] {n['title']}" for n in core["news_summary"]) or "暂无"
        snap_lines.extend(
            [
                "",
                "【近90日龙虎榜与最新资讯】",
                f"- 90日上榜={lhb_blk.get('count')}次, 机构合计净买={lhb_blk.get('inst_net_buy_total')} | 最新资讯={news_text}",
            ]
        )

        snapshot_text = "\n".join(snap_lines).strip()
        if len(snapshot_text) > _BUNDLE_MAX_CHARS:
            snapshot_text = snapshot_text[: _BUNDLE_MAX_CHARS - 20].rstrip() + "\n...(已按6500字符上限截断)"

        trace_items: list[dict[str, Any]] = [
            {
                "tool_name": "get_stock_short_term_snapshot",
                "arguments": {"ts_code": canon},
                "latency_ms": total_ms,
                "is_degraded": bool(core["degraded_parts"]),
                "summary_line": f"{stock_name}({canon}) 全景快照 price_basis={vcp_pivot.get('price_basis')} 基准价={vcp_pivot.get('reference_price')}",
            },
            {
                "tool_name": "get_stock_pivot_and_vcp",
                "arguments": {"ts_code": canon},
                "latency_ms": 0,
                "is_degraded": core["bars_degraded"] or not vcp_pivot.get("has_data"),
                "summary_line": f"VCP收敛={vcp.get('is_contracting')} 枢轴={piv.get('pivot_price')} 止损={risk_plan.get('stop_loss_price')}({risk_plan.get('stop_loss_pct')}%)",
            },
            {
                "tool_name": "get_sector_leader_and_sisters",
                "arguments": {"ts_code": canon},
                "latency_ms": 0,
                "is_degraded": sec_degraded,
                "summary_line": f"板块「{sector_data.get('sector_name') or '未知'}」coverage={sector_data.get('sector_coverage')} 共振={sisters.get('status')}",
            },
            {
                "tool_name": "get_emotion_cycle_metrics",
                "arguments": {"days": 5},
                "latency_ms": 0,
                "is_degraded": bool(emo_data.get("is_degraded")),
                "summary_line": f"情绪周期「{emo_data.get('cycle_stage')}」建议仓位 {emo_data.get('position_cap_range')}",
            },
            {
                "tool_name": "get_stock_valuation_and_risk_check",
                "arguments": {"ts_code": canon},
                "latency_ms": 0,
                "is_degraded": core["val_degraded"],
                "summary_line": f"公告={vr.get('announcements_coverage')} 财报={vr.get('financial_coverage')} 风险={vr.get('risk_tags') or ['无']}",
            },
            {
                "tool_name": "get_stock_dragon_tiger_history",
                "arguments": {"ts_code": canon, "days": 90},
                "latency_ms": 0,
                "is_degraded": False,
                "summary_line": f"近90日龙虎榜上榜 {lhb_blk.get('count')} 次",
            },
        ]
        meta = {
            "ts_code": canon,
            "stock_name": stock_name,
            "degraded_count": sum(1 for item in trace_items if item.get("is_degraded")),
            "price_basis": vcp_pivot.get("price_basis", "none"),
            "reference_price": vcp_pivot.get("reference_price"),
            "as_of": vcp_pivot.get("as_of_date") or now_dt.isoformat(),
        }
        return snapshot_text, trace_items, meta

    # ---------- Tool Handlers (25 Tools) ----------

    async def _tool_get_market_overview(self, _args: dict[str, Any], _now: str) -> ToolResult:
        env = await self.aggregator.get_market_overview(prefer_archive=True)
        ov = env.data
        breadth_day = ov.breadth_status.trade_date if ov.breadth_status else None
        data = ov.model_dump(mode="json")
        if ov.breadth_status and ov.breadth_status.state == "missing":
            for key in ("up_count", "down_count", "flat_count", "sentiment_score", "sentiment_label"):
                data[key] = None
        if ov.amount_status and ov.amount_status.state == "missing":
            data["total_amount"] = None
        for pool, key in (("SEALED", "limit_up_count"), ("LIMIT_DOWN", "limit_down_count"), ("BROKEN", "broken_board_count")):
            if pool in ov.pool_status and ov.pool_status[pool].state == "missing":
                data[key] = None
        return ToolResult(
            tool_name="get_market_overview",
            data=data,
            as_of=breadth_day.isoformat() if breadth_day else "unknown",
            source_provider=env.provider_id,
            is_degraded=env.is_degraded,
            summary_line=(
                f"{breadth_day} 市场广度，涨 {ov.up_count} / 跌 {ov.down_count}"
                if breadth_day
                else "市场广度暂无已验证日期的数据"
            ),
        )

    async def _tool_get_limit_up_ladder(self, args: dict[str, Any], _now: str) -> ToolResult:
        top_n = min(30, max(5, int(args.get("top_n") or 20)))
        env = await self.aggregator.get_limit_up_ladder(prefer_archive=True)
        items = sorted(env.data, key=lambda x: (-(x.consecutive_days or 0), -x.change_pct))[:top_n]
        pools = env.pool_status or {}
        counts = {
            key: sum(x.status == key for x in env.data) if key in pools and pools[key].state != "missing" else None
            for key in ("SEALED", "BROKEN", "LIMIT_DOWN")
        }
        max_b = max((x.consecutive_days for x in env.data if x.status == "SEALED" and x.consecutive_days is not None), default=None)
        day = max((state.trade_date for state in pools.values() if state.trade_date), default=None)
        return ToolResult(
            tool_name="get_limit_up_ladder",
            data={
                "sealed_count": counts["SEALED"],
                "broken_count": counts["BROKEN"],
                "limit_down_count": counts["LIMIT_DOWN"],
                "max_consecutive_boards": max_b,
                "pools": {key: state.model_dump(mode="json") for key, state in pools.items()},
                "items": [x.model_dump(mode="json") for x in items],
            },
            as_of=day.isoformat() if day else "unknown",
            source_provider=env.provider_id,
            is_degraded=env.is_degraded,
            summary_line=(
                f"{day} 涨跌停池，可用分池 {sum(count is not None for count in counts.values())}/3"
                if day
                else "涨跌停池暂无数据"
            ),
        )

    async def _tool_get_market_fund_flow(self, _args: dict[str, Any], _now: str) -> ToolResult:
        env = await self.aggregator.get_market_fund_flow(prefer_archive=True)
        day = (env.data.get("flow_status") or {}).get("trade_date")
        return ToolResult(
            tool_name="get_market_fund_flow",
            data=env.data,
            as_of=day or "unknown",
            source_provider=env.provider_id,
            is_degraded=env.is_degraded,
            summary_line=f"{day} 行业资金样本与 ETF 报价" if day else "行业资金暂无数据，ETF 报价日期见各标的",
        )

    async def _tool_get_emotion_cycle_metrics(self, args: dict[str, Any], _now: str) -> ToolResult:
        days = min(15, max(3, int(args.get("days") or 5)))
        data = await self._collect_emotion_cycle_data(days=days)
        as_of = data.get("as_of_date") or "unknown"
        return ToolResult(
            tool_name="get_emotion_cycle_metrics",
            data=data,
            as_of=as_of,
            source_provider="duckdb",
            is_degraded=bool(data.get("is_degraded", True)),
            summary_line=(
                f"{as_of} 情绪「{data['cycle_stage']}」建议仓位 {data['position_cap_range']}，"
                f"涨停 {data['sealed_count']}/跌停 {data['limit_down_count']}，"
                f"1进2={data['promotion_1_to_2_pct']}%"
            ),
        )

    async def _tool_get_sector_rankings(self, args: dict[str, Any], _now: str) -> ToolResult:
        stype = "INDUSTRY" if str(args.get("sector_type", "CONCEPT")).upper() == "INDUSTRY" else "CONCEPT"
        top_n = min(25, max(5, int(args.get("top_n") or 15)))
        env = await self.aggregator.get_sectors(stype, prefer_archive=True)
        top = env.data[:top_n]
        bottom = sorted(env.data, key=lambda s: s.change_pct)[:5]
        status = env.market_status
        day = status.trade_date if status else None
        description = "板块样本估算" if status and status.state == "estimated" else "板块表现"
        return ToolResult(
            tool_name="get_sector_rankings",
            data={
                "sector_type": stype,
                "market_status": status.model_dump(mode="json") if status else None,
                "top_sectors": [s.model_dump(mode="json") for s in top],
                "weak_sectors": [s.model_dump(mode="json") for s in bottom],
            },
            as_of=day.isoformat() if day else "unknown",
            source_provider=env.provider_id,
            is_degraded=env.is_degraded,
            summary_line=f"{day} {description}，{'、'.join(s.name for s in top[:3])}" if day and top else "暂无板块数据",
        )

    async def _tool_get_sector_rotation(self, args: dict[str, Any], _now: str) -> ToolResult:
        stype = "INDUSTRY" if str(args.get("sector_type", "CONCEPT")).upper() == "INDUSTRY" else "CONCEPT"
        days = min(15, max(2, int(args.get("days") or 5)))
        rot = await self.aggregator.get_sector_rotation(stype, days=days)
        dates = rot.get("dates") or []
        return ToolResult(
            tool_name="get_sector_rotation",
            data=rot,
            as_of=dates[-1] if dates else "unknown",
            source_provider="duckdb",
            is_degraded=len(dates) < days,
            summary_line=f"板块轮动覆盖 {len(dates)}/{days} 个交易日",
        )

    async def _tool_get_sector_constituents(self, args: dict[str, Any], now: str) -> ToolResult:
        q = str(args.get("sector_name", "")).strip()
        stocks = await self.warehouse.query_stocks(search=q, limit=20, offset=0)
        if not stocks:
            all_s = await self.warehouse.query_stocks(limit=200, offset=0)
            stocks = [s for s in all_s if q in s.industry or any(q in c for c in s.concepts)][:15]
        codes = [s.ts_code for s in stocks]
        qmap = {}
        prov = "duckdb"
        degraded = False
        if codes:
            try:
                qenv = await self.aggregator.refresh_quotes(codes)
                qmap = {x.ts_code: x for x in qenv.data}
                prov = qenv.provider_id
                degraded = qenv.is_degraded
            except ProviderUnavailableError:
                degraded = True
        items = [
            {
                "ts_code": s.ts_code,
                "name": s.name,
                "industry": s.industry,
                "price": qmap[s.ts_code].price if s.ts_code in qmap else None,
                "change_pct": qmap[s.ts_code].change_pct if s.ts_code in qmap else None,
            }
            for s in stocks
        ]
        items.sort(key=lambda x: x["change_pct"] if x["change_pct"] is not None else -999, reverse=True)
        return ToolResult(
            tool_name="get_sector_constituents",
            data={"sector_name": q, "constituents": items[:15]},
            as_of=now,
            source_provider=prov,
            is_degraded=degraded,
            summary_line=f"板块「{q}」匹配 {len(items)} 只成分股",
        )

    async def _tool_get_stock_profile(self, args: dict[str, Any], now: str) -> ToolResult:
        canon = normalize_ts_code(str(args["ts_code"]))
        stock = await self.warehouse.get_stock(canon)
        if stock is None:
            return ToolResult(
                tool_name="get_stock_profile",
                data={"ts_code": canon, "found": False},
                as_of=now,
                source_provider="duckdb",
                is_degraded=True,
                summary_line=f"{canon} 尚未入库",
            )
        return ToolResult(
            tool_name="get_stock_profile",
            data=stock.model_dump(mode="json"),
            as_of=now,
            source_provider="duckdb",
            is_degraded=False,
            summary_line=f"{stock.name}({canon}) {stock.industry} PE={stock.pe_ttm}",
        )

    async def _tool_get_stock_quote_and_intraday(self, args: dict[str, Any], now: str) -> ToolResult:
        canon = normalize_ts_code(str(args["ts_code"]))
        now_dt = datetime.now(SHANGHAI_TZ)
        min_ttl = 20.0 if self._is_live_session(now_dt) else 600.0

        async def _load_quote() -> tuple[Optional[dict[str, Any]], str, bool]:
            try:
                qenv = await self.aggregator.refresh_quotes([canon])
                if qenv.data:
                    return qenv.data[0].model_dump(mode="json"), qenv.provider_id, qenv.is_degraded
            except (ProviderUnavailableError, asyncio.TimeoutError):
                return None, "none", True
            return None, "none", True

        async def _load_minutes() -> dict[str, Any]:
            try:
                menv = await self.router.fetch(
                    Capability.INTRADAY_MINUTE,
                    "fetch_intraday_minutes",
                    canon,
                    cache_key=f"min:{canon}",
                    ttl_seconds=min_ttl,
                    per_attempt_timeout=3.5,
                )
                pts = menv.data or []
                if pts:
                    prices = [p.price for p in pts]
                    return {
                        "points_count": len(pts),
                        "first_price": prices[0],
                        "latest_price": prices[-1],
                        "intraday_high": max(prices),
                        "intraday_low": min(prices),
                    }
            except (ProviderUnavailableError, asyncio.TimeoutError):
                pass
            return {}

        (quote_data, prov, degraded), pts_summary = await asyncio.gather(_load_quote(), _load_minutes())
        return ToolResult(
            tool_name="get_stock_quote_and_intraday",
            data={"ts_code": canon, "quote": quote_data, "intraday": pts_summary},
            as_of=now,
            source_provider=prov,
            is_degraded=degraded or quote_data is None,
            summary_line=f"{canon} 现价 {quote_data['price'] if quote_data else '--'} ({quote_data['change_pct'] if quote_data else '--'}%)",
        )

    async def _tool_get_stock_technical_summary(self, args: dict[str, Any], now: str) -> ToolResult:
        canon = normalize_ts_code(str(args["ts_code"]))
        bars, prov, degraded = await self._load_daily_bars(canon, limit=250)
        summary = compute_technical_summary(bars)
        return ToolResult(
            tool_name="get_stock_technical_summary",
            data={"ts_code": canon, **summary},
            as_of=now,
            source_provider=prov,
            is_degraded=degraded,
            summary_line=f"{canon} 技术信号：{', '.join(summary.get('signals', []))}",
        )

    async def _tool_get_stock_fund_flow(self, args: dict[str, Any], now: str) -> ToolResult:
        canon = normalize_ts_code(str(args["ts_code"]))
        bars, prov, degraded = await self._load_daily_bars(canon, limit=30)
        flow = self._compute_fund_flow_20d(bars)
        if not flow.get("has_data"):
            return ToolResult(
                tool_name="get_stock_fund_flow",
                data={"ts_code": canon, "has_data": False},
                as_of=now,
                source_provider=prov,
                is_degraded=True,
                summary_line=f"{canon} 暂无量价资金数据",
            )
        return ToolResult(
            tool_name="get_stock_fund_flow",
            data={"ts_code": canon, **{k: v for k, v in flow.items() if k != "has_data"}},
            as_of=now,
            source_provider=prov,
            is_degraded=degraded,
            summary_line=f"{canon} 20日估算成本 {flow['vwap_20d']}，区间分位 {flow['position_20d_pct']}%",
        )

    async def _tool_get_stock_financials(self, args: dict[str, Any], now: str) -> ToolResult:
        canon = normalize_ts_code(str(args["ts_code"]))
        rep = await self.warehouse.query_latest_financial(canon)
        prov = "duckdb"
        degraded = False
        if rep is None:
            try:
                env = await self.router.fetch(
                    Capability.FINANCIAL_SUMMARY,
                    "fetch_financial_report",
                    canon,
                    cache_key=f"fin:{canon}",
                    ttl_seconds=_RISK_CHECK_CACHE_TTL_SECONDS,
                    per_attempt_timeout=self._on_demand_risk_timeout,
                    accept=lambda report: report is not None,
                )
                if env.data is not None:
                    await self.warehouse.upsert_financial_report(env.data)
                    rep = env.data
                    prov = env.provider_id
                    degraded = env.is_degraded
            except (ProviderUnavailableError, asyncio.TimeoutError):
                degraded = True
        if rep is None:
            return ToolResult(
                tool_name="get_stock_financials",
                data={"ts_code": canon, "has_data": False},
                as_of=now,
                source_provider=prov,
                is_degraded=True,
                summary_line=f"{canon} 暂无最新财报摘要",
            )
        return ToolResult(
            tool_name="get_stock_financials",
            data=rep.model_dump(mode="json"),
            as_of=now,
            source_provider=prov,
            is_degraded=degraded,
            summary_line=f"{canon} {rep.report_period} 营收 {rep.revenue / 1e8:.1f}亿(同比{rep.revenue_yoy}%) 净利 {rep.net_profit / 1e8:.1f}亿",
        )

    async def _tool_get_stock_valuation_and_risk_check(self, args: dict[str, Any], _now: str) -> ToolResult:
        canon = normalize_ts_code(str(args["ts_code"]))
        now_dt = datetime.now(SHANGHAI_TZ)
        data, prov, is_degraded = await self._collect_valuation_and_risk_data(canon, now_dt)
        return ToolResult(
            tool_name="get_stock_valuation_and_risk_check",
            data=data,
            as_of=str(data.get("as_of") or now_dt.date().isoformat()),
            source_provider=prov,
            is_degraded=is_degraded,
            summary_line=(
                f"{canon} PE分位(1Y)={data['valuation'].get('pe_pct_1y')}% | "
                f"公告={data['announcements_coverage']} | 风险标签={data['risk_tags'] or ['无']}"
            ),
        )

    async def _tool_get_market_rps_leaders(self, args: dict[str, Any], _now: str) -> ToolResult:
        raw_win = int(args.get("window_days") or 60)
        win = raw_win if raw_win in (20, 60, 120) else 60
        min_amt = max(0.0, float(args["min_avg_amount_yi"]) if args.get("min_avg_amount_yi") is not None else 1.0)
        top_n = min(50, max(1, int(args.get("top_n") or 20)))
        industry = str(args.get("industry") or "").strip()
        raw_codes = args.get("ts_codes") or []
        target_codes: list[str] = []
        for rc in raw_codes if isinstance(raw_codes, list) else [raw_codes]:
            if not str(rc).strip():
                continue
            try:
                c = normalize_ts_code(str(rc))
            except ValueError:
                continue
            if c not in target_codes:
                target_codes.append(c)

        as_of_date, ranked_all, cache_hit = await self._get_rps_rankings(window_days=win, min_avg_amount_yi=min_amt)
        missing_codes: list[str] = []
        if target_codes:
            by_code = {r["ts_code"]: r for r in ranked_all}
            selected = [by_code[c] for c in target_codes if c in by_code]
            missing_codes = [c for c in target_codes if c not in by_code]
        else:
            filtered = ranked_all
            if industry:
                ind_low = industry.lower()
                filtered = [r for r in filtered if ind_low in str(r.get("industry") or "").lower()]
            selected = filtered[:top_n]

        stage2_cnt = sum(1 for r in ranked_all if r.get("stage2_passed"))
        as_of = as_of_date.isoformat() if as_of_date else "unknown"
        return ToolResult(
            tool_name="get_market_rps_leaders",
            data={
                "as_of_date": as_of_date.isoformat() if as_of_date else None,
                "window_days": win,
                "min_avg_amount_yi": min_amt,
                "universe_count": len(ranked_all),
                "stage2_count": stage2_cnt,
                "cache_hit": cache_hit,
                "items": selected,
                "missing_or_filtered_codes": missing_codes,
            },
            as_of=as_of,
            source_provider="cache:duckdb" if cache_hit else "duckdb",
            is_degraded=(as_of_date is None or not ranked_all),
            summary_line=f"{as_of} RPS{win} 样本 {len(ranked_all)} 只（二阶段 {stage2_cnt} 只），返回 {len(selected)} 只",
        )

    async def _tool_get_stock_pivot_and_vcp(self, args: dict[str, Any], now: str) -> ToolResult:
        canon = normalize_ts_code(str(args["ts_code"]))
        now_dt = datetime.now(SHANGHAI_TZ)
        bars, prov, degraded = await self._load_daily_bars(canon, limit=250)
        live_quote = getattr(self.aggregator, "_latest_quotes", {}).get(canon)
        result = compute_pivot_and_vcp(bars, live_quote=live_quote, now=now_dt)
        has_data = bool(result.get("has_data"))
        rp = result.get("risk_plan") or {}
        piv = result.get("pivots") or {}
        return ToolResult(
            tool_name="get_stock_pivot_and_vcp",
            data={"ts_code": canon, **result},
            as_of=str(result.get("as_of_date") or now),
            source_provider=prov,
            is_degraded=degraded or not has_data,
            summary_line=(
                f"{canon} 基准价 {result.get('reference_price')}({result.get('price_basis')}) "
                f"枢轴 {piv.get('pivot_price')} 止损 {rp.get('stop_loss_price')}({rp.get('stop_loss_pct')}%) 2R={rp.get('target_2r')}"
                if has_data
                else f"{canon} 暂无足够日线计算 VCP 与关键点"
            ),
        )

    async def _tool_get_sector_leader_and_sisters(self, args: dict[str, Any], now: str) -> ToolResult:
        raw_code = str(args.get("ts_code") or "").strip()
        canon = normalize_ts_code(raw_code) if raw_code else None
        sector_name = str(args.get("sector_name") or "").strip()
        now_dt = datetime.now(SHANGHAI_TZ)
        data, prov, is_degraded = await self._collect_sector_leader_and_sisters_data(canon, sector_name, now_dt)
        leader = data.get("leader") or {}
        sisters = data.get("sister_confirmation") or {}
        return ToolResult(
            tool_name="get_sector_leader_and_sisters",
            data=data,
            as_of=now,
            source_provider=prov,
            is_degraded=is_degraded,
            summary_line=(
                f"板块「{data.get('sector_name') or '未知'}」coverage={data.get('sector_coverage')} "
                f"共振={sisters.get('status')} 龙头={leader.get('name') or '--'} 目标定位={data.get('target_role') or '--'}"
            ),
        )

    async def _tool_get_stock_short_term_snapshot(self, args: dict[str, Any], _now: str) -> ToolResult:
        canon = normalize_ts_code(str(args["ts_code"]))
        now_dt = datetime.now(SHANGHAI_TZ)
        core = await self._collect_stock_snapshot_core(canon, now_dt, lhb_days=30)

        tech = core["tech"]
        vcp_pivot = core["vcp_pivot"]
        tt = vcp_pivot.get("trend_template") or {}
        vr = core["val_risk"]
        val_blk = vr.get("valuation") or {}
        fin_blk = vr.get("financial_quality") or {}
        ff = core["fund_flow"]

        compact_ff = (
            {
                "vwap_20d": ff.get("vwap_20d"),
                "vwap_method": ff.get("vwap_method"),
                "amount_coverage_days": ff.get("amount_coverage_days"),
                "position_20d_pct": ff.get("position_20d_pct"),
                "avg_daily_amount_20d_yi": round(ff["avg_daily_amount_20d"] / 1e8, 2) if ff.get("avg_daily_amount_20d") else None,
                "recent_5d": [
                    {
                        "date": d["date"],
                        "change_pct": d["change_pct"],
                        "amount_yi": round(d["amount"] / 1e8, 2) if d.get("amount") else None,
                    }
                    for d in (ff.get("recent_5d") or [])
                ],
            }
            if ff.get("has_data")
            else {"has_data": False}
        )

        data = {
            "ts_code": canon,
            "profile": core["profile"],
            "quote": core["quote"],
            "technical": {
                "has_data": tech.get("has_data"),
                "trade_date": tech.get("trade_date"),
                "latest_close": tech.get("latest_close"),
                "ma5": tech.get("ma5"),
                "ma10": tech.get("ma10"),
                "ma20": tech.get("ma20"),
                "ma60": tech.get("ma60"),
                "ma250": tech.get("ma250"),
                "atr14": tech.get("atr14"),
                "atr14_pct": tech.get("atr14_pct"),
                "dist_20d_high_pct": tech.get("dist_20d_high_pct"),
                "dist_250d_high_pct": tech.get("dist_250d_high_pct"),
                "macd": tech.get("macd"),
                "rsi14": tech.get("rsi14"),
                "vol_ratio_5d": tech.get("vol_ratio_5d"),
                "signals": tech.get("signals"),
            },
            "pivot_and_vcp": {
                "has_data": vcp_pivot.get("has_data"),
                "price_basis": vcp_pivot.get("price_basis"),
                "reference_price": vcp_pivot.get("reference_price"),
                "intraday_projected_vol_ratio": vcp_pivot.get("intraday_projected_vol_ratio"),
                "missing_history_warning": vcp_pivot.get("missing_history_warning"),
                "trend_template": {
                    "passed": tt.get("passed"),
                    "passed_count": tt.get("passed_count"),
                    "total_checks": tt.get("total_checks"),
                },
                "vcp": vcp_pivot.get("vcp"),
                "pivots": vcp_pivot.get("pivots"),
                "risk_plan": vcp_pivot.get("risk_plan"),
            },
            "rps": core["rps"],
            "fund_flow_20d": compact_ff,
            "valuation_and_risk": {
                "latest_trade_date": val_blk.get("latest_trade_date"),
                "pe_basis": "daily_valuation_snapshot",
                "pe_ttm": val_blk.get("pe_ttm"),
                "pb": val_blk.get("pb"),
                "pe_pct_1y": val_blk.get("pe_pct_1y"),
                "pe_pct_all": val_blk.get("pe_pct_all"),
                "pb_pct_1y": val_blk.get("pb_pct_1y"),
                "financial_summary": (
                    {
                        "report_period": fin_blk.get("report_period"),
                        "revenue_yoy": fin_blk.get("revenue_yoy"),
                        "net_profit_yoy": fin_blk.get("net_profit_yoy"),
                        "roe": fin_blk.get("roe"),
                        "ocf_to_net_profit": fin_blk.get("ocf_to_net_profit"),
                    }
                    if fin_blk
                    else None
                ),
                "announcements_coverage": vr.get("announcements_coverage"),
                "financial_coverage": vr.get("financial_coverage"),
                "risk_status": vr.get("risk_status"),
                "risk_tags": vr.get("risk_tags"),
            },
            "lhb_recent_30d": core["lhb_summary"],
            "news": core["news_summary"],
            "degraded_parts": core["degraded_parts"],
        }
        prov = "+".join(
            dict.fromkeys(
                p for p in (core["quote_prov"], core["bars_prov"], core["val_prov"], core["news_prov"]) if p and p != "none"
            )
        ) or "duckdb"
        is_degraded = bool(core["degraded_parts"])
        as_of = str(vcp_pivot.get("as_of_date") or now_dt.date().isoformat())
        q = core["quote"]
        return ToolResult(
            tool_name="get_stock_short_term_snapshot",
            data=data,
            as_of=as_of,
            source_provider=prov,
            is_degraded=is_degraded,
            summary_line=(
                f"{core['profile'].get('name')}({canon}) 现价 {q.get('price')}({q.get('change_pct')}%) | "
                f"RPS60={core['rps'].get('rps_60')} | 枢轴={((vcp_pivot.get('pivots') or {}).get('pivot_price'))} | "
                f"风险={vr.get('risk_tags') or ['无']}"
            ),
        )

    def _should_use_quote(self, q: Optional[RealtimeQuote], bars: list[DailyBar], now_dt: datetime) -> bool:
        """Align quote vs latest historical bar using the same date/pre-close session rule as snapshot core."""
        if q is None or not math.isfinite(q.price) or q.price <= 0:
            return False
        if not bars:
            return True
        q_dt = _aware_shanghai(q.trade_time)
        latest_date = bars[-1].trade_date
        if q_dt.date() > latest_date:
            return True
        if q_dt.date() == latest_date:
            cutoff = dt_time(15, 0)
            return (
                now_dt.date() == q_dt.date()
                and self._is_live_session(now_dt)
                and now_dt.time() < cutoff
                and self._is_live_session(q_dt)
                and q_dt.time() < cutoff
            )
        return False

    async def _tool_get_batch_stock_snapshots(self, args: dict[str, Any], now: str) -> ToolResult:
        raw = args.get("ts_codes") or []
        raw_list = raw.split(",") if isinstance(raw, str) else list(raw)
        dedup_codes: list[str] = []
        for rc in raw_list:
            text = str(rc).strip()
            if not text:
                continue
            try:
                c = normalize_ts_code(text)
            except ValueError:
                continue
            if c not in dedup_codes:
                dedup_codes.append(c)

        truncated_count = max(0, len(dedup_codes) - 12)
        target_codes = dedup_codes[:12]
        if not target_codes:
            return ToolResult(
                tool_name="get_batch_stock_snapshots",
                data={"requested_count": 0, "returned_count": 0, "capped_at": 12, "truncated_count": 0, "items": []},
                as_of=now,
                source_provider="local",
                is_degraded=True,
                summary_line="未提供有效股票代码",
            )

        now_dt = datetime.now(SHANGHAI_TZ)
        since_30d = now_dt.date() - timedelta(days=30)

        async def _load_quotes() -> tuple[dict[str, RealtimeQuote], str, bool]:
            try:
                qenv = await self.aggregator.refresh_quotes(target_codes)
                return {q.ts_code: q for q in qenv.data}, qenv.provider_id, qenv.is_degraded
            except (ProviderUnavailableError, asyncio.TimeoutError):
                latest = getattr(self.aggregator, "_latest_quotes", {})
                return {c: latest[c] for c in target_codes if c in latest}, "duckdb", True

        (
            (qmap, q_prov, q_degraded),
            bars_map,
            (_, rps_rows, _),
            stocks_list,
            lhb_lists,
        ) = await asyncio.gather(
            _load_quotes(),
            self.warehouse.query_daily_bars_batch(target_codes, adjust="qfq", limit_per_stock=65),
            self._get_rps_rankings(window_days=60, min_avg_amount_yi=1.0),
            asyncio.gather(*(self.warehouse.get_stock(c) for c in target_codes)),
            asyncio.gather(*(self.warehouse.query_stock_dragon_tiger(c, since_date=since_30d, limit=5) for c in target_codes)),
        )

        rps_by_code = {r["ts_code"]: r for r in rps_rows}
        stock_by_code = {c: st for c, st in zip(target_codes, stocks_list, strict=True)}
        lhb_by_code = {c: recs for c, recs in zip(target_codes, lhb_lists, strict=True)}

        items: list[dict[str, Any]] = []
        for code in target_codes:
            st = stock_by_code.get(code)
            q = qmap.get(code)
            bars = bars_map.get(code) or []
            tech = compute_technical_summary(bars) if bars else {}
            hi60 = max((b.high for b in bars[-60:]), default=None) if bars else None
            use_quote = self._should_use_quote(q, bars, now_dt)
            latest_bar = bars[-1] if bars else None
            if use_quote and q is not None:
                ref_px: Optional[float] = float(q.price)
                raw_chg = q.change_pct
                turnover_rate = q.turnover_rate
            elif latest_bar is not None:
                ref_px = float(latest_bar.close)
                raw_chg = latest_bar.change_pct
                turnover_rate = latest_bar.turnover_rate
            else:
                ref_px = None
                raw_chg = None
                turnover_rate = None
            change_pct = (
                round(float(raw_chg), 2)
                if (raw_chg is not None and math.isfinite(float(raw_chg)))
                else None
            )
            dist_60d = (
                round((ref_px - hi60) / hi60 * 100.0, 2)
                if (ref_px is not None and hi60 is not None and hi60 > 0)
                else None
            )
            signals = tech.get("signals") or []
            trend_state = signals[0] if signals else "未知"
            rps_entry = rps_by_code.get(code)
            lhb_recs = lhb_by_code.get(code) or []
            items.append(
                {
                    "ts_code": code,
                    "name": st.name if st else (q.name if q and q.name else code),
                    "industry": st.industry if st else "",
                    "price": round(ref_px, 2) if ref_px is not None else None,
                    "change_pct": change_pct,
                    "turnover_rate": turnover_rate,
                    "vol_ratio_5d": tech.get("vol_ratio_5d"),
                    "trend_state": trend_state,
                    "rps_20": rps_entry["rps_20"] if rps_entry else None,
                    "rps_60": rps_entry["rps_60"] if rps_entry else None,
                    "stage2_passed": rps_entry["stage2_passed"] if rps_entry else None,
                    "dist_60d_high_pct": dist_60d,
                    "atr14_pct": tech.get("atr14_pct"),
                    "pe_ttm": st.pe_ttm if st else None,
                    "lhb_30d_count": len(lhb_recs),
                }
            )

        return ToolResult(
            tool_name="get_batch_stock_snapshots",
            data={
                "requested_count": len(dedup_codes),
                "returned_count": len(items),
                "capped_at": 12,
                "truncated_count": truncated_count,
                "items": items,
            },
            as_of=now,
            source_provider=f"duckdb+{q_prov}",
            is_degraded=bool(q_degraded) or not any(it["price"] is not None for it in items),
            summary_line=f"批量全景对比完成：返回 {len(items)} 只标的" + (f"（超出上限截断 {truncated_count} 只）" if truncated_count else ""),
        )

    async def _tool_get_dragon_tiger_daily(self, args: dict[str, Any], _now: str) -> ToolResult:
        td = date.fromisoformat(args["trade_date"]) if args.get("trade_date") else None
        env = await self.lhb.get_daily(td, prefer_archive=True)
        items = env.data[:15]
        return ToolResult(
            tool_name="get_dragon_tiger_daily",
            data={"count": len(env.data), "items": [r.model_dump(mode="json") for r in items]},
            as_of=env.fetched_at.isoformat(),
            source_provider=env.provider_id,
            is_degraded=env.is_degraded,
            summary_line=f"当日龙虎榜上榜 {len(env.data)} 只标的",
        )

    async def _tool_get_stock_dragon_tiger_history(self, args: dict[str, Any], now: str) -> ToolResult:
        canon = normalize_ts_code(str(args["ts_code"]))
        days = min(180, max(7, int(args.get("days") or 90)))
        items = await self.lhb.get_stock_history(canon, days=days)
        return ToolResult(
            tool_name="get_stock_dragon_tiger_history",
            data={"ts_code": canon, "days": days, "items": items[:15]},
            as_of=now,
            source_provider="duckdb",
            is_degraded=False,
            summary_line=f"{canon} 近 {days} 天上榜 {len(items)} 次",
        )

    async def _tool_get_seat_activity(self, args: dict[str, Any], now: str) -> ToolResult:
        q = str(args.get("seat_query", "")).strip()
        days = min(90, max(5, int(args.get("days") or 30)))
        act = await self.lhb.get_seat_activity(q, days=days)
        return ToolResult(
            tool_name="get_seat_activity",
            data=act,
            as_of=now,
            source_provider="duckdb",
            is_degraded=False,
            summary_line=f"席位「{q}」近{days}日上榜 {act['trade_count']} 次，次日胜率 {act['win_rate_1d']}%",
        )

    async def _tool_run_saved_screener(self, args: dict[str, Any], now: str) -> ToolResult:
        name = str(args.get("strategy_name", "")).strip()
        if self.screener is None:
            return ToolResult(
                tool_name="run_saved_screener",
                data={"strategy_name": name, "status": "unavailable", "candidates": []},
                as_of=now,
                source_provider="local",
                is_degraded=True,
                summary_line="选股服务未挂载",
            )
        strategies = await self.screener.list_strategies()
        if not name:
            matched = strategies[0] if strategies else None
        else:
            matched = next(
                (s for s in strategies if s.strategy_id == name or name.lower() in s.name.lower()),
                None,
            )
        if matched is None:
            return ToolResult(
                tool_name="run_saved_screener",
                data={
                    "strategy_name": name,
                    "status": "not_found",
                    "available_strategies": [s.name for s in strategies[:10]],
                    "candidates": [],
                },
                as_of=now,
                source_provider="local",
                is_degraded=True,
                summary_line=f"未找到匹配策略「{name}」",
            )
        res = await self.screener.run_strategy(strategy_id=matched.strategy_id)
        top_cands = [c.model_dump(mode="json") for c in res.candidates[:15]]
        return ToolResult(
            tool_name="run_saved_screener",
            data={
                "strategy_id": matched.strategy_id,
                "strategy_name": matched.name,
                "as_of_date": res.as_of_date.isoformat(),
                "live_only": res.validation.live_only,
                "live_only_reasons": res.validation.live_only_reasons,
                "total_scanned": res.total_scanned,
                "coverage": res.coverage.model_dump(mode="json") if res.coverage else None,
                "candidate_count": len(res.candidates),
                "candidates": top_cands,
            },
            as_of=res.as_of_date.isoformat(),
            source_provider="duckdb+polars",
            is_degraded=bool(res.coverage and res.coverage.incomplete),
            summary_line=f"策略「{matched.name}」在 {res.as_of_date} 扫描 {res.total_scanned} 只，命中 {len(res.candidates)} 只",
        )

    async def _tool_query_backtest_report(self, args: dict[str, Any], now: str) -> ToolResult:
        name = str(args.get("strategy_name", "")).strip()
        if self.backtest is None:
            return ToolResult(
                tool_name="query_backtest_report",
                data={"strategy_name": name, "status": "unavailable"},
                as_of=now,
                source_provider="local",
                is_degraded=True,
                summary_line="回测服务未挂载",
            )
        runs = await self.backtest.list_runs(limit=30)
        completed = [r for r in runs if r.status == "COMPLETED"]
        if not name:
            matched = completed[0] if completed else None
        else:
            matched = next(
                (
                    r
                    for r in completed
                    if r.strategy_id == name
                    or r.run_id == name
                    or name.lower() in r.strategy_name.lower()
                ),
                None,
            )
        if matched is None:
            status = "not_found" if name else "no_completed_runs"
            msg = f"未找到与「{name}」匹配的已完成回测报告" if name else "暂无已完成的历史回测记录"
            return ToolResult(
                tool_name="query_backtest_report",
                data={"strategy_name": name, "status": status, "message": msg},
                as_of=now,
                source_provider="sqlite",
                is_degraded=bool(name),
                summary_line=msg,
            )
        m = matched.metrics
        return ToolResult(
            tool_name="query_backtest_report",
            data={
                "run_id": matched.run_id,
                "strategy_id": matched.strategy_id,
                "strategy_name": matched.strategy_name,
                "start_date": matched.config.start_date.isoformat(),
                "end_date": matched.config.end_date.isoformat(),
                "benchmark_code": matched.config.benchmark_code,
                "benchmark_is_synthetic": matched.benchmark_is_synthetic,
                "metrics": m.model_dump(mode="json"),
                "recent_trades": [t.model_dump(mode="json") for t in matched.trades[-10:]],
            },
            as_of=now,
            source_provider="sqlite",
            is_degraded=False,
            summary_line=(
                f"「{matched.strategy_name}」回测总收益 {m.total_return_pct:+.2f}% / 年化 {m.annual_return_pct:+.2f}% / "
                f"最大回撤 {m.max_drawdown_pct:.2f}% / 夏普 {m.sharpe_ratio:.2f}"
            ),
        )

    async def _tool_search_market_news(self, args: dict[str, Any], now: str) -> ToolResult:
        raw_code = str(args.get("ts_code") or "").strip()
        canon = normalize_ts_code(raw_code) if raw_code else None
        keyword = str(args.get("keyword") or "").strip()
        limit = min(20, max(3, int(args.get("limit") or 12)))
        prov = "duckdb"
        degraded = False
        if canon:
            items, prov, degraded = await load_stock_news(self.router, self.warehouse, canon, limit=limit * 2)
        else:
            try:
                env = await self.router.fetch(Capability.NEWS_FLASH, "fetch_news", None, limit, cache_key="news:all")
                if env.data:
                    await self.warehouse.upsert_news(env.data)
                    prov = env.provider_id
                    degraded = env.is_degraded
            except ProviderUnavailableError:
                degraded = True
            items = await self.warehouse.query_news(news_type="ALL", limit=limit * 2)
        if keyword:
            items = [n for n in items if keyword in n.title or keyword in n.content]
        items = items[:limit]
        return ToolResult(
            tool_name="search_market_news",
            data={"count": len(items), "items": [n.model_dump(mode="json") for n in items]},
            as_of=now,
            source_provider=prov,
            is_degraded=degraded,
            summary_line=f"检索到 {len(items)} 条快讯/公告",
        )

    async def _tool_get_watchlist(self, args: dict[str, Any], now: str) -> ToolResult:
        group = str(args.get("group_name") or "").strip() or None
        items = await self.watchlist.list_enriched(group_name=group)
        return ToolResult(
            tool_name="get_watchlist",
            data={"count": len(items), "items": items[:25]},
            as_of=now,
            source_provider="local",
            is_degraded=False,
            summary_line=f"自选关注池共 {len(items)} 只标的",
        )
