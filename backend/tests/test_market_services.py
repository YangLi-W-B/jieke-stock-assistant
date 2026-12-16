from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.core.crypto import SecretBox
from app.domain.models import Capability, DataEnvelope, FundFlow, IndexQuote, LimitUpPoolSnapshot, RealtimeQuote, SectorQuote, Stock
from app.market.aggregator import MarketAggregator
from app.providers.base import BaseDataProvider, ProviderProbeResult
from app.providers.router import DataRouter, ProviderUnavailableError
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore

TZ = ZoneInfo("Asia/Shanghai")


class QuoteOnlyTencent(BaseDataProvider):
    provider_id = "tencent"
    display_name = "Tencent"
    capabilities = {Capability.REALTIME_QUOTE}

    async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
        now = datetime(2026, 12, 10, 14, 0, tzinfo=TZ)
        return [
            RealtimeQuote(
                ts_code="300308.SZ", name="中际旭创", trade_time=now, price=162.8, pre_close=150.0,
                open=151, high=164, low=150, change_pct=8.53, volume=1000, amount=1.6e8,
                limit_up_price=180.0, limit_down_price=120.0, is_limit_up=False, is_limit_down=False,
            ),
            RealtimeQuote(
                ts_code="002261.SZ", name="拓维信息", trade_time=now, price=33.0, pre_close=30.0,
                open=31, high=33, low=30.5, change_pct=10.0, volume=2000, amount=6.6e7,
                limit_up_price=33.0, limit_down_price=27.0, is_limit_up=True, is_limit_down=False,
            ),
        ]

    async def fetch_index_quotes(self, index_codes: list[str]) -> list[IndexQuote]:
        return [IndexQuote(code="000001.SH", name="上证指数", price=3428.65, pre_close=3388.6, change_pct=1.18, amount=6.3e11)]

    async def probe(self, capability: Capability) -> ProviderProbeResult:
        return ProviderProbeResult(capability=capability, ok=True, latency_ms=10, message="ok")


@pytest.mark.asyncio
async def test_aggregator_derives_overview_sectors_and_limit_ups_without_eastmoney(tmp_path) -> None:
    # Review Focus #1: EastMoney absent/disabled -> local quote-derived overview, sectors & limit-ups work cleanly
    store = SQLiteStore(tmp_path / "app.db", SecretBox("k"))
    await store.init_db()
    wh = DuckDBWarehouse(tmp_path / "m.duckdb")
    wh.init_schema()
    await wh.upsert_stocks([
        Stock(ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT", industry="通信设备", concepts=["算力CPO"]),
        Stock(ts_code="002261.SZ", symbol="002261", name="拓维信息", exchange="SZ", board="MAIN", industry="计算机", concepts=["算力CPO"]),
    ])
    router = DataRouter({"tencent": QuoteOnlyTencent()}, store)
    agg = MarketAggregator(router, wh)

    ov = await agg.get_market_overview()
    assert ov.data.up_count == 2 and ov.data.limit_up_count == 1 and ov.data.indices[0].code == "000001.SH"

    secs = await agg.get_sectors("CONCEPT")
    assert secs.is_degraded is True and secs.data[0].name == "算力CPO" and secs.data[0].limit_up_count == 1
    assert secs.data[0].trade_date == date(2026, 12, 10)
    assert secs.market_status.state == "estimated" and secs.market_status.covered == 2

    lu = await agg.get_limit_up_ladder()
    assert lu.is_degraded is True and len(lu.data) == 1 and lu.data[0].ts_code == "002261.SZ"
    assert lu.data[0].consecutive_days is None
    assert lu.pool_status["BROKEN"].state == "missing"

    wh.close()
    await store.close()


@pytest.mark.asyncio
async def test_rotation_uses_verified_sessions_and_compounds(tmp_path) -> None:
    warehouse = DuckDBWarehouse(tmp_path / "market.duckdb")
    warehouse.init_schema()
    try:
        def sector(day: int, code: str, basis: str | None = "upstream") -> SectorQuote:
            return SectorQuote(
                sector_code=code, name=code, sector_type="CONCEPT", trade_date=date(2026, 12, day),
                change_pct=10, date_basis=basis,
            )

        assert await warehouse.upsert_sector_quotes([
            sector(10, "full"), sector(11, "full"), sector(11, "partial"),
            sector(12, "full"), sector(11, "unverified", None),
        ]) == 3
        warehouse._conn.execute(
            "INSERT INTO sector_quotes (sector_code, name, sector_type, trade_date, change_pct) "
            "VALUES ('legacy', 'legacy', 'CONCEPT', '2026-12-11', 999)"
        )
        [result] = await warehouse.query_sector_rotation("CONCEPT", days=2, end_date=date(2026, 12, 12))
        assert result["dates"] == ["2026-12-10", "2026-12-11"]
        assert {row["sector_code"]: row["cumulative_pct"] for row in result["sectors"]} == {
            "full": 21.0, "partial": None,
        }
        out = await warehouse.export_quant_slice(
            tmp_path / "slice", end_date=date(2026, 12, 12), tables=("sector_quotes",),
        )
        assert warehouse._conn.execute(
            "SELECT DISTINCT sector_code FROM read_parquet(?) ORDER BY sector_code", [out["sector_quotes"]],
        ).fetchall() == [("full",), ("partial",)]
    finally:
        warehouse.close()


@pytest.mark.asyncio
async def test_market_weekend_empty_verified_pool_and_etf_provenance(tmp_path, monkeypatch) -> None:
    friday = datetime(2026, 12, 11, 16, 14, tzinfo=TZ)
    saturday = datetime(2026, 12, 12, 10, 35, tzinfo=TZ)

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return saturday.astimezone(tz) if tz else saturday.replace(tzinfo=None)

    monkeypatch.setattr("app.market.aggregator.datetime", FixedDatetime)
    quote = RealtimeQuote(
        ts_code="510300.SH", trade_time=friday, price=4.067, pre_close=4.093,
        open=4.093, high=4.1, low=4.06, change_pct=-0.64, volume=1e9, amount=4_444_860_000,
    )

    async def fetch(capability, _method, *args, **_kwargs):
        if capability == Capability.REALTIME_QUOTE:
            return DataEnvelope(data=[quote], provider_id="tencent", fetched_at=saturday)
        if capability == Capability.LIMIT_UP_POOL:
            assert args == (friday.date(),)
            return DataEnvelope(
                data=LimitUpPoolSnapshot(trade_date=friday.date(), complete_pools={"SEALED", "BROKEN", "LIMIT_DOWN"}),
                provider_id="test", fetched_at=saturday,
            )
        return DataEnvelope(
            data=[
                FundFlow(target_type="SECTOR", target_code="one", trade_date=friday.date(), date_basis="upstream",
                         timestamp=saturday, main_net_inflow=0),
                FundFlow(target_type="SECTOR", target_code="two", trade_date=friday.date(), date_basis="upstream",
                         timestamp=saturday),
            ],
            provider_id="test", fetched_at=saturday,
        )

    warehouse = DuckDBWarehouse(tmp_path / "market.duckdb")
    warehouse.init_schema()
    try:
        agg = MarketAggregator(SimpleNamespace(fetch=fetch), warehouse)
        ladder = await agg.get_limit_up_ladder()
        assert ladder.data == [] and not ladder.is_degraded
        assert {s.covered for s in ladder.pool_status.values()} == {0}
        assert {s.trade_date for s in ladder.pool_status.values()} == {friday.date()}

        flow = (await agg.get_market_fund_flow()).data
        assert flow["total_main_net"] is None
        assert [row["net_inflow"] for row in flow["sector_flows"]] == [0, None]
        assert flow["etfs"][0]["market_status"]["quote_time"] == friday.isoformat()
        assert flow["etfs"][0]["market_status"]["state"] == "previous"
        assert flow["etfs"][1]["market_status"]["state"] == "missing"

        async def no_flows(capability, method, *args, **kwargs):
            if capability == Capability.FUND_FLOW:
                raise ProviderUnavailableError("unavailable")
            return await fetch(capability, method, *args, **kwargs)

        archived = (await MarketAggregator(SimpleNamespace(fetch=no_flows), warehouse).get_market_fund_flow()).data
        assert archived["flow_status"]["trade_date"] == friday.date().isoformat()
        assert archived["flow_status"]["source"] == "archive:test"
        assert archived["sector_flows"][0]["net_inflow"] == 0
    finally:
        warehouse.close()
