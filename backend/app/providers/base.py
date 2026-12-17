from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date
from typing import Any, Literal, Optional

from pydantic import BaseModel

from app.domain.models import (
    Capability,
    DailyBar,
    DailyValuationSnapshot,
    DragonTigerRecord,
    DragonTigerSeat,
    FundFlow,
    IndexQuote,
    IntradayPoint,
    LimitUpItem,
    LimitUpPoolSnapshot,
    NewsItem,
    RealtimeQuote,
    SectorQuote,
    Stock,
    StockCatalog,
    StockFinancialReport,
)


class ProviderProbeResult(BaseModel):
    capability: Capability
    ok: bool
    latency_ms: int
    message: str = ""
    sample_count: int = 0


class BaseDataProvider(ABC):
    """Unified interface implemented by every A-share market data plugin."""

    provider_id: str
    display_name: str
    description: str = ""
    is_free: bool = True
    requires_token: bool = False
    default_enabled: bool = True
    capabilities: set[Capability] = set()

    def upstream_key(self, capability: Capability) -> str:
        return f"{self.provider_id}:{capability.value.lower()}"

    def configure(self, config: dict[str, Any]) -> None:
        """Apply decrypted runtime configuration (e.g. token, timeout, proxy)."""
        self._config = config

    async def aclose(self) -> None:
        """Release any persistent network connections held by the provider."""
        return None

    @abstractmethod
    async def probe(self, capability: Capability) -> ProviderProbeResult:
        """Lightweight connectivity and latency check for a specific capability."""

    async def fetch_stock_basic(self) -> list[Stock]:
        raise NotImplementedError(f"{self.provider_id} does not support STOCK_BASIC")

    async def fetch_stock_catalog(self) -> StockCatalog:
        return StockCatalog(stocks=await self.fetch_stock_basic())

    async def fetch_market_spot_snapshot(self) -> list[tuple[Stock, RealtimeQuote]]:
        raise NotImplementedError(f"{self.provider_id} does not support full market spot snapshot")

    async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
        raise NotImplementedError(f"{self.provider_id} does not support REALTIME_QUOTE")

    async def fetch_index_quotes(self, index_codes: list[str]) -> list[IndexQuote]:
        raise NotImplementedError(f"{self.provider_id} does not support index quotes")

    async def fetch_intraday_minutes(self, ts_code: str) -> list[IntradayPoint]:
        raise NotImplementedError(f"{self.provider_id} does not support INTRADAY_MINUTE")

    async def fetch_daily_bars(
        self, ts_code: str, start_date: date, end_date: date
    ) -> list[DailyBar]:
        raise NotImplementedError(f"{self.provider_id} does not support DAILY_BAR")

    async def fetch_sectors(
        self, sector_type: Literal["INDUSTRY", "CONCEPT"]
    ) -> list[SectorQuote]:
        raise NotImplementedError(f"{self.provider_id} does not support SECTOR_AND_HEATMAP")

    async def fetch_sector_history(
        self, sector_type: Literal["INDUSTRY", "CONCEPT"], start_date: date, end_date: date, limit: int,
    ) -> list[SectorQuote]:
        raise NotImplementedError(f"{self.provider_id} does not supply sector history")

    async def fetch_fund_flows(
        self, target_type: Literal["MARKET", "SECTOR", "STOCK", "ETF"], target_code: str = ""
    ) -> list[FundFlow]:
        raise NotImplementedError(f"{self.provider_id} does not support FUND_FLOW")

    async def fetch_limit_up_pool(self, trade_date: Optional[date] = None) -> list[LimitUpItem]:
        raise NotImplementedError(f"{self.provider_id} does not support LIMIT_UP_POOL")

    async def fetch_limit_up_pool_snapshot(self, trade_date: date) -> LimitUpPoolSnapshot:
        items = await self.fetch_limit_up_pool(trade_date)
        return LimitUpPoolSnapshot(trade_date=trade_date, items=items)

    async def fetch_dragon_tiger(self, trade_date: Optional[date] = None) -> list[DragonTigerRecord]:
        raise NotImplementedError(f"{self.provider_id} does not support DRAGON_TIGER")

    async def fetch_dragon_tiger_seats(self, ts_code: str, trade_date: date) -> list[DragonTigerSeat]:
        raise NotImplementedError(f"{self.provider_id} does not supply seat details")

    async def fetch_financial_report(self, ts_code: str) -> Optional[StockFinancialReport]:
        raise NotImplementedError(f"{self.provider_id} does not support FINANCIAL_SUMMARY")

    async def fetch_financial_history(self, ts_code: str) -> list[StockFinancialReport]:
        report = await self.fetch_financial_report(ts_code)
        return [report] if report is not None else []

    async def fetch_stock_valuations(
        self, ts_code: str, start_date: date, end_date: date,
    ) -> list[DailyValuationSnapshot]:
        raise NotImplementedError(f"{self.provider_id} does not support STOCK_VALUATION")

    async def fetch_stock_valuations_batch(
        self, ts_codes: list[str], start_date: date, end_date: date,
    ) -> dict[str, list[DailyValuationSnapshot]]:
        result: dict[str, list[DailyValuationSnapshot]] = {}
        for code in ts_codes:
            result[code] = await self.fetch_stock_valuations(code, start_date, end_date)
        return result

    async def fetch_news(
        self, ts_code: Optional[str] = None, limit: int = 20
    ) -> list[NewsItem]:
        raise NotImplementedError(f"{self.provider_id} does not support NEWS_FLASH")

    async def fetch_stock_news(self, ts_code: str, limit: int = 20) -> list[NewsItem]:
        return [item for item in await self.fetch_news(ts_code, limit) if item.news_type != "NOTICE"]

    async def fetch_stock_announcements(
        self,
        ts_code: str,
        limit: int = 20,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> list[NewsItem]:
        items = [item for item in await self.fetch_news(ts_code, limit) if item.news_type == "NOTICE"]
        if start_date is not None:
            items = [item for item in items if item.published_at.date() >= start_date]
        if end_date is not None:
            items = [item for item in items if item.published_at.date() <= end_date]
        return items
