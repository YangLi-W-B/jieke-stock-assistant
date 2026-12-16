from datetime import date, datetime

import pytest

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.crypto import SecretBox
from app.domain.models import Capability, DailyBar, DragonTigerRecord, DragonTigerSeat
from app.market.lhb_service import LhbService
from app.providers.base import BaseDataProvider, ProviderProbeResult
from app.providers.router import DataRouter
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore


class _FakeLhbProvider(BaseDataProvider):
    provider_id = "eastmoney"
    display_name = "EastMoney Fake"
    capabilities = {Capability.DRAGON_TIGER}

    def __init__(self, records: list[DragonTigerRecord]) -> None:
        self._records = records

    async def probe(self, capability: Capability) -> ProviderProbeResult:
        return ProviderProbeResult(capability=capability, ok=True, latency_ms=10)

    async def fetch_dragon_tiger(self, trade_date=None) -> list[DragonTigerRecord]:
        return self._records


@pytest.mark.asyncio
async def test_lhb_seat_tagging_premium_calc_and_degraded_cache(tmp_path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("test-key-lhb"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()

    try:
        # Seed daily bars for 300308.SZ across 4 trading days to verify next-1d & next-3d premiums
        bars = [
            DailyBar(ts_code="300308.SZ", trade_date=date(2026, 12, 1), open=100, high=102, low=99, close=100.0, pre_close=95, change_pct=5.26, volume=1e6, amount=1e8),
            DailyBar(ts_code="300308.SZ", trade_date=date(2026, 12, 2), open=101, high=108, low=100, close=105.0, pre_close=100, change_pct=5.0, volume=1e6, amount=1.05e8),
            DailyBar(ts_code="300308.SZ", trade_date=date(2026, 12, 3), open=105, high=112, low=104, close=110.0, pre_close=105, change_pct=4.76, volume=1e6, amount=1.1e8),
            DailyBar(ts_code="300308.SZ", trade_date=date(2026, 12, 4), open=110, high=115, low=108, close=112.0, pre_close=110, change_pct=1.82, volume=1e6, amount=1.12e8),
        ]
        await wh.upsert_daily_bars(bars)

        raw_record = DragonTigerRecord(
            ts_code="300308.SZ",
            name="中际旭创",
            trade_date=date(2026, 12, 1),
            close=100.0,
            change_pct=5.26,
            reason="日涨幅偏离值达7%",
            buy_total=3.2e8,
            sell_total=1.1e8,
            net_buy=2.1e8,
            seats=[
                DragonTigerSeat(direction="BUY", seat_name="机构专用", buy_amount=1.8e8, sell_amount=0.1e8, net_amount=1.7e8),
                DragonTigerSeat(direction="BUY", seat_name="国泰君安证券股份有限公司上海江苏路证券营业部", buy_amount=1.4e8, sell_amount=0.0, net_amount=1.4e8),
                DragonTigerSeat(direction="SELL", seat_name="东方财富证券股份有限公司拉萨团结路第二证券营业部", buy_amount=0.2e8, sell_amount=1.0e8, net_amount=-0.8e8),
            ],
        )

        router = DataRouter({"eastmoney": _FakeLhbProvider([raw_record])}, sqlite)
        svc = LhbService(router, wh, sqlite, TradingCalendar())

        # Fetch daily -> tags seats, computes inst_net_buy, caches to DuckDB
        env = await svc.get_daily(date(2026, 12, 1))
        assert env.is_degraded is False
        assert len(env.data) == 1
        rec = env.data[0]
        assert rec.inst_net_buy == pytest.approx(1.7e8)
        tags = {s.seat_name: s.seat_tag for s in rec.seats}
        assert tags["机构专用"] == "机构"
        assert tags["国泰君安证券股份有限公司上海江苏路证券营业部"] == "章盟主"
        assert tags["东方财富证券股份有限公司拉萨团结路第二证券营业部"] == "拉萨散户"

        # Stock history includes real next-1d (+5.0%) and next-3d (+12.0%) returns from daily_bars
        hist = await svc.get_stock_history("300308.SZ", days=90)
        assert len(hist) == 1
        assert hist[0]["next_1d_pct"] == pytest.approx(5.0)
        assert hist[0]["next_3d_pct"] == pytest.approx(12.0)

        # Seat reverse lookup returns trades & average premium
        seat_act = await svc.get_seat_activity("上海江苏路", days=30)
        assert seat_act["trade_count"] == 1
        assert seat_act["avg_next_1d_pct"] == pytest.approx(5.0)

        # Review Focus #4: disabling EastMoney degrades cleanly to DuckDB cache without raising
        await sqlite.upsert_provider_config("eastmoney", enabled=False)
        degraded_env = await svc.get_daily(date(2026, 12, 1))
        assert degraded_env.is_degraded is True
        assert len(degraded_env.data) == 1
        assert degraded_env.data[0].ts_code == "300308.SZ"
    finally:
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_lhb_partial_backup_preserves_actual_provider_id(tmp_path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("test-key-lhb-partial"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()

    class _PartialSinaLhb(BaseDataProvider):
        provider_id = "sina"
        display_name = "Sina Partial LHB"
        capabilities = {Capability.DRAGON_TIGER}

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=True, latency_ms=10)

        async def fetch_dragon_tiger(self, trade_date=None) -> list[DragonTigerRecord]:
            return [
                DragonTigerRecord(
                    ts_code="600519.SH",
                    name="贵州茅台",
                    trade_date=date(2026, 12, 11),
                    close=1542.0,
                    change_pct=1.2,
                    reason="日振幅值达到15%",
                    buy_total=None,
                    sell_total=None,
                    net_buy=None,
                    seats=[],
                )
            ]

    try:
        router = DataRouter({"sina": _PartialSinaLhb()}, sqlite)
        svc = LhbService(router, wh, sqlite, TradingCalendar())
        env = await svc.get_daily(date(2026, 12, 11))
        assert env.is_degraded is True
        assert env.provider_id == "sina"
        assert env.degraded_reason == "lhb_partial_source_no_amounts"
        assert len(env.data) == 1 and env.data[0].ts_code == "600519.SH"
    finally:
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_lhb_hot_money_filters_zero_net_buy_and_seat_backfill_respects_cooldown(tmp_path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("test-key-lhb-hm"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()

    seat_calls = 0

    class _SeatBackfillProvider(BaseDataProvider):
        provider_id = "eastmoney"
        display_name = "EastMoney"
        capabilities = {Capability.DRAGON_TIGER_SEATS}

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=True, latency_ms=5)

        async def fetch_dragon_tiger_seats(self, ts_code: str, trade_date: date) -> list[DragonTigerSeat]:
            nonlocal seat_calls
            seat_calls += 1
            return [
                DragonTigerSeat(
                    direction="BUY",
                    seat_name="机构专用",
                    buy_amount=5e7,
                    sell_amount=0.0,
                    net_amount=5e7,
                )
            ]

    router = DataRouter({"eastmoney": _SeatBackfillProvider()}, sqlite)
    try:
        today = TradingCalendar().completed_session_day(datetime.now(SHANGHAI_TZ))
        await wh.upsert_dragon_tiger(
            [
                # Zero-value hot-money row (both net_buy=0 and seat net_amount=0) -> must be filtered out
                DragonTigerRecord(
                    ts_code="000001.SZ",
                    name="零额股",
                    trade_date=today,
                    close=10.0,
                    change_pct=10.0,
                    reason="涨停",
                    net_buy=0.0,
                    seats=[
                        DragonTigerSeat(
                            direction="BUY",
                            seat_name="国泰君安上海江苏路",
                            buy_amount=0.0,
                            sell_amount=0.0,
                            net_amount=0.0,
                        )
                    ],
                ),
                # Missing record net_buy, but valid seat net_amount -> uses seat sum fallback
                DragonTigerRecord(
                    ts_code="300308.SZ",
                    name="中际旭创",
                    trade_date=today,
                    close=445.0,
                    change_pct=6.4,
                    reason="涨停",
                    net_buy=None,
                    seats=[
                        DragonTigerSeat(
                            direction="BUY",
                            seat_name="国泰君安上海江苏路",
                            buy_amount=8e7,
                            sell_amount=1e7,
                            net_amount=7e7,
                        )
                    ],
                ),
            ]
        )

        svc = LhbService(router, wh, sqlite, TradingCalendar())

        stats = await svc.get_institution_stats(days=10)
        hm_codes = [item["ts_code"] for item in stats["hot_money"]]
        assert "000001.SZ" not in hm_codes
        assert hm_codes == ["300308.SZ"]
        assert stats["hot_money"][0]["net_buy"] == pytest.approx(7e7)

        # Backfill-if-needed hydrates missing seats once and skips repeated calls within cooldown
        unseated = [
            DragonTigerRecord(
                ts_code="600519.SH",
                name="贵州茅台",
                trade_date=today,
                close=1500.0,
                change_pct=5.0,
                reason="振幅",
                net_buy=1e8,
                seats=[],
            )
        ]
        added_1 = await svc.backfill_top_seats_if_needed(unseated, limit=5)
        assert added_1 == 1
        assert seat_calls == 1
        added_2 = await svc.backfill_top_seats_if_needed(unseated, limit=5)
        assert added_2 == 0
        assert seat_calls == 1
    finally:
        await router.aclose()
        wh.close()
        await sqlite.close()
