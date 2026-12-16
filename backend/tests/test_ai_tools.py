from datetime import date, timedelta

import pytest

from app.ai.tools.base import ToolRegistry
from app.ai.tools.builtin_provider import BUILTIN_TOOL_NAMES, BuiltinResearchToolProvider
from app.ai.tools.indicators import compute_technical_summary
from app.core.calendar import TradingCalendar
from app.core.crypto import SecretBox
from app.domain.models import DailyBar, Stock
from app.market.aggregator import MarketAggregator
from app.market.lhb_service import LhbService
from app.market.watchlist_service import WatchlistService
from app.providers.router import DataRouter
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore


def test_technical_indicators_deterministic_math() -> None:
    # 70 steadily rising daily bars so MA5 > MA10 > MA20 > MA60 and RSI > 60
    start = date(2026, 8, 1)
    bars = []
    for i in range(70):
        px = 100.0 + i * 0.5
        bars.append(
            DailyBar(
                ts_code="300308.SZ",
                trade_date=start + timedelta(days=i),
                open=px - 0.2,
                high=px + 0.8,
                low=px - 0.6,
                close=px,
                pre_close=px - 0.5,
                change_pct=0.5,
                volume=1_000_000.0,
                amount=px * 1_000_000.0,
            )
        )
    summary = compute_technical_summary(bars)
    assert summary["latest_close"] == pytest.approx(134.5)
    assert summary["ma5"] > summary["ma10"] > summary["ma20"] > summary["ma60"]
    assert summary["rsi14"] > 60.0
    assert summary["macd"]["dif"] > 0
    assert summary["support_20d"] < summary["latest_close"] < summary["resistance_20d"] + 1.0
    assert "多头排列" in summary["signals"]


@pytest.mark.asyncio
async def test_25_tools_lexicographical_schemas_and_envelope_metadata(tmp_path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("tools-secret-key"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()

    try:
        await wh.upsert_stocks([
            Stock(ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT", industry="通信设备", concepts=["算力CPO"], total_mv=1824e8, pe_ttm=34.2)
        ])
        await sqlite.add_watchlist_item("300308.SZ", group_name="核心主线", note="算力龙头")

        router = DataRouter({}, sqlite)
        cal = TradingCalendar()
        agg = MarketAggregator(router, wh, cal)
        lhb = LhbService(router, wh, sqlite, cal)
        wl = WatchlistService(sqlite, router, wh)

        reg = ToolRegistry()
        reg.register_provider(BuiltinResearchToolProvider(agg, lhb, wl, router, wh))

        assert len(BUILTIN_TOOL_NAMES) == 25
        all_schemas = reg.list_openai_schemas()
        names = [s["function"]["name"] for s in all_schemas]
        assert len(names) == 25
        assert names == sorted(names)  # Strict lexicographical ordering for Prompt Cache stability

        # Reverse insertion order allowlist must still yield identical lexicographical order
        subset = reg.list_openai_schemas(["get_watchlist", "get_market_overview", "get_dragon_tiger_daily"])
        assert [s["function"]["name"] for s in subset] == [
            "get_dragon_tiger_daily",
            "get_market_overview",
            "get_watchlist",
        ]

        res = await reg.execute("get_stock_profile", {"ts_code": "300308"})
        assert res.data["ts_code"] == "300308.SZ"
        assert res.data["name"] == "中际旭创"
        assert res.as_of and res.source_provider
        assert isinstance(res.is_degraded, bool)
    finally:
        wh.close()
        await sqlite.close()
