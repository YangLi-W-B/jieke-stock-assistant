from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.crypto import SecretBox
from app.domain.models import (
    DailyValuationSnapshot,
    SectorQuote,
    Stock,
    StockFinancialReport,
)
from app.market.sync_service import SyncService
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore


@pytest.mark.asyncio
async def test_extra_checkpoint_batch_and_retry(tmp_path):
    warehouse = DuckDBWarehouse(tmp_path / "test.duckdb")
    warehouse.init_schema()
    store = SQLiteStore(tmp_path / "app.db", SecretBox("test"))
    await store.init_db()
    calendar = TradingCalendar()
    end = calendar.completed_session_day(datetime.now(SHANGHAI_TZ))
    codes = ["000001.SZ", "000002.SZ"]
    calls = []

    async def fetch(capability, method, code, *args, **kwargs):
        calls.append((method, code))
        if method == "fetch_sector_catalog":
            rows = [
                SectorQuote(sector_code=f"THS:{code}", name=code, sector_type=code, change_pct=1)
            ]
        elif method == "fetch_sector_history":
            rows = [
                kwargs["sector"].model_copy(update={"trade_date": day, "date_basis": "upstream"})
                for day in (calendar.last_trading_day(args[0] + timedelta(days=10)), end)
            ]
        elif method == "fetch_stock_valuations":
            rows = [DailyValuationSnapshot(ts_code=code, trade_date=end, pb=2)]
            if code == codes[0] and calls.count((method, code)) == 1:
                rows = []
        else:
            rows = [
                StockFinancialReport(
                    ts_code=code, report_period=end.isoformat(), revenue=4, net_profit=1
                )
            ]
        return SimpleNamespace(data=rows)

    try:
        await warehouse.upsert_stocks(
            [Stock(ts_code=c, symbol=c[:6], name=c, exchange="SZ", board="MAIN") for c in codes]
        )
        svc = SyncService(
            SimpleNamespace(fetch=fetch),
            warehouse,
            store,
            calendar,
            backfill_interval_seconds=0,
        )
        svc.extra.kinds = ("reports", "valuations", "INDUSTRY", "CONCEPT")
        assert svc.extra.start(3, 2, 0)
        assert not svc.extra.start(3, 2, 0)
        await svc.extra.task
        assert svc.extra.progress["status"] == "partial"
        assert svc.extra.progress["valuations"]["remaining"] == 1
        assert svc.extra.start(3, 2, 0)
        await svc.extra.task
        assert svc.extra.progress["status"] == "completed"
        assert calls.count(("fetch_stock_valuations", codes[0])) == 2
        assert calls.count(("fetch_financial_history", codes[0])) == 1
        coverage = await warehouse.get_coverage_stats()
        for table in (
            "sector_quotes",
            "financial_reports",
            "daily_valuation_snapshots",
        ):
            assert coverage[table]["rows"] == (4 if table == "sector_quotes" else 2)
    finally:
        warehouse.close()
        await store.close()


@pytest.mark.asyncio
async def test_em_history_uses_original_sector_codes(tmp_path):
    warehouse = DuckDBWarehouse(tmp_path / "test.duckdb")
    warehouse.init_schema()
    store = SQLiteStore(tmp_path / "app.db", SecretBox("test"))
    await store.init_db()
    calendar = TradingCalendar()
    end = calendar.completed_session_day(datetime.now(SHANGHAI_TZ))

    async def fetch(capability, method, *args, **kwargs):
        if method == "fetch_industry_codes":
            return SimpleNamespace(data=(1, {"BK1234": "industry"}))
        kind, code, start, stop = args
        return SimpleNamespace(
            data=[
                SectorQuote(
                    sector_code=code,
                    name=kind,
                    sector_type=kind,
                    trade_date=day,
                    date_basis="upstream",
                    change_pct=1.1,
                    amount=100,
                )
                for day in (calendar.last_trading_day(start + timedelta(days=10)), stop)
            ]
        )

    try:
        await warehouse.upsert_sector_quotes(
            [
                SectorQuote(
                    sector_code="BK7890",
                    name="concept",
                    sector_type="CONCEPT",
                    trade_date=end,
                    date_basis="upstream",
                    change_pct=1,
                    net_inflow=50,
                )
            ]
        )
        svc = SyncService(
            SimpleNamespace(fetch=fetch), warehouse, store, calendar, backfill_interval_seconds=0
        )
        svc.extra.kinds = ("EM_INDUSTRY", "EM_CONCEPT")
        assert svc.extra.start(3, 2, 0)
        await svc.extra.task
        assert svc.extra.progress["status"] == "completed"
        assert (await warehouse.get_coverage_stats())["sector_quotes"]["rows"] == 4
        records, _source = await warehouse.query_sector_snapshot("CONCEPT", end)
        assert records[0].net_inflow == 50 and records[0].change_pct == 1.1
    finally:
        warehouse.close()
        await store.close()


@pytest.mark.asyncio
async def test_board_bars_check_identity_and_dates():
    import httpx
    import respx

    from app.providers.eastmoney import EastMoneyDirectProvider

    provider = EastMoneyDirectProvider()
    end = datetime(2026, 12, 11).date()
    payload = {
        "data": {
            "code": "BK1036",
            "market": 90,
            "name": "test",
            "klines": [
                "2026-12-10,10,11,11,9,123,501,1,0.1",
                "2026-12-11,10,11,11,9,123,502,1,-1.23",
                "2026-12-12,10,11,11,9,123,503,1,0.5",
            ],
        }
    }
    with respx.mock as routes:
        routes.get(host="push2his.eastmoney.com").mock(
            return_value=httpx.Response(200, json=payload)
        )
        bars = await provider.fetch_board_bars("INDUSTRY", "BK1036", end, end)
        assert len(bars) == 1 and bars[0].trade_date == end and bars[0].date_basis == "upstream"
        assert bars[0].change_pct == -1.23 and bars[0].amount == 502
        assert not await provider.fetch_board_bars("INDUSTRY", "BK0001", end, end)


@pytest.mark.asyncio
async def test_ths_direct_catalog_clid_and_parallel_jsonp_history():
    from datetime import date
    import httpx
    import respx

    from app.providers.ths import ThsProvider

    thshy_html = '<a href="http://q.10jqka.com.cn/thshy/detail/code/881121/">半导体</a>'.encode("gbk")
    gn_html = '<a href="http://q.10jqka.com.cn/gn/detail/code/308614/">阿尔茨海默概念</a>'.encode("gbk")
    detail_html = "<input type=\"hidden\" id=\"clid\" value='886056'>".encode("gbk")
    jsonp_2026 = (
        'quotebridge_v4_line_bk_881121_01_2026({"data":'
        '"20261210,100,105,99,100.0,1000,50000000,,,,0;'
        '20261211,100,106,100,105.0,1200,65000000,,,,0"})'
    )

    provider = ThsProvider()
    with respx.mock as routes:
        routes.get("https://q.10jqka.com.cn/thshy/").mock(return_value=httpx.Response(200, content=thshy_html))
        routes.get("https://q.10jqka.com.cn/gn/").mock(return_value=httpx.Response(200, content=gn_html))
        routes.get("https://q.10jqka.com.cn/gn/detail/code/308614/").mock(
            return_value=httpx.Response(200, content=detail_html)
        )
        routes.get("https://d.10jqka.com.cn/v4/line/bk_881121/01/2026.js").mock(
            return_value=httpx.Response(200, text=jsonp_2026)
        )
        routes.get("https://d.10jqka.com.cn/v4/line/bk_886056/01/2026.js").mock(
            return_value=httpx.Response(200, text=jsonp_2026)
        )
        try:
            ind_cat = await provider.fetch_sector_catalog("INDUSTRY")
            assert len(ind_cat) == 1 and ind_cat[0].sector_code == "THS:IND:半导体"
            ind_bars = await provider.fetch_sector_history(
                "INDUSTRY", date(2026, 12, 11), date(2026, 12, 11), 1, sector=ind_cat[0]
            )
            assert len(ind_bars) == 1
            assert ind_bars[0].change_pct == pytest.approx(5.0)
            assert ind_bars[0].amount == pytest.approx(65000000.0)
            assert ind_bars[0].date_basis == "upstream"

            con_cat = await provider.fetch_sector_catalog("CONCEPT")
            assert len(con_cat) == 1 and con_cat[0].sector_code == "THS:CON:阿尔茨海默概念"
            con_bars = await provider.fetch_sector_history(
                "CONCEPT", date(2026, 12, 11), date(2026, 12, 11), 1, sector=con_cat[0]
            )
            assert len(con_bars) == 1 and con_bars[0].sector_code == "THS:CON:阿尔茨海默概念"
        finally:
            await provider.aclose()


@pytest.mark.asyncio
async def test_ths_concurrent_retry_does_not_close_shared_client():
    import asyncio
    import httpx
    import respx

    from app.providers.ths import ThsProvider

    first_fail = True
    started_second = asyncio.Event()
    release_second = asyncio.Event()

    async def _slow_ok(request: httpx.Request) -> httpx.Response:
        started_second.set()
        await release_second.wait()
        return httpx.Response(200, text="ok-sibling")

    async def _flaky(request: httpx.Request) -> httpx.Response:
        nonlocal first_fail
        await started_second.wait()
        if first_fail:
            first_fail = False
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
        release_second.set()
        return httpx.Response(200, text="ok-retried")

    provider = ThsProvider()
    with respx.mock as routes:
        routes.get("https://d.10jqka.com.cn/v4/line/bk_1/01/2026.js").mock(side_effect=_flaky)
        routes.get("https://d.10jqka.com.cn/v4/line/bk_2/01/2026.js").mock(side_effect=_slow_ok)
        try:
            r1, r2 = await asyncio.gather(
                provider._get_with_retry("https://d.10jqka.com.cn/v4/line/bk_1/01/2026.js"),
                provider._get_with_retry("https://d.10jqka.com.cn/v4/line/bk_2/01/2026.js"),
            )
            assert r1.text == "ok-retried"
            assert r2.text == "ok-sibling"
            assert provider._client is not None and not provider._client.is_closed
        finally:
            await provider.aclose()


@pytest.mark.asyncio
async def test_akshare_valuation_batch_and_history_job_batch_lane(tmp_path):
    import httpx
    import respx

    from app.domain.models import Capability
    from app.providers.akshare_adapter import AkShareProvider
    from app.providers.router import DataRouter

    seen_filters: list[str] = []
    calendar = TradingCalendar()
    end_day = calendar.completed_session_day(datetime.now(SHANGHAI_TZ))
    end_str = end_day.isoformat()

    def _val_handler(request: httpx.Request) -> httpx.Response:
        seen_filters.append(request.url.params.get("filter", ""))
        assert request.url.params.get("columns") == AkShareProvider._VALUATION_COLUMNS
        return httpx.Response(
            200,
            json={
                "result": {
                    "pages": 1,
                    "data": [
                        {
                            "SECURITY_CODE": "600519",
                            "TRADE_DATE": f"{end_str} 00:00:00",
                            "TOTAL_MARKET_CAP": 1.9e12,
                            "NOTLIMITED_MARKETCAP_A": 1.9e12,
                            "PE_TTM": 22.1,
                            "PB_MRQ": 8.2,
                        },
                        {
                            "SECURITY_CODE": "000001",
                            "TRADE_DATE": f"{end_str} 00:00:00",
                            "TOTAL_MARKET_CAP": 2.3e11,
                            "NOTLIMITED_MARKETCAP_A": 2.3e11,
                            "PE_TTM": 5.1,
                            "PB_MRQ": 0.55,
                        },
                    ],
                }
            },
        )

    prov = AkShareProvider()
    warehouse = DuckDBWarehouse(tmp_path / "batch.duckdb")
    warehouse.init_schema()
    store = SQLiteStore(tmp_path / "batch.db", SecretBox("batch-test"))
    await store.init_db()
    try:
        with respx.mock as routes:
            routes.get("https://datacenter-web.eastmoney.com/api/data/v1/get").mock(side_effect=_val_handler)
            batch = await prov.fetch_stock_valuations_batch(
                ["600519.SH", "000001.SZ"], end_day - timedelta(days=10), end_day
            )
            assert len(seen_filters) == 1
            assert 'SECURITY_CODE in ("600519","000001")' in seen_filters[0]
            assert len(batch["600519.SH"]) == 1 and batch["600519.SH"][0].pe_ttm == pytest.approx(22.1)
            assert len(batch["000001.SZ"]) == 1 and batch["000001.SZ"][0].pb == pytest.approx(0.55)

            # Verify HistoryJob uses batch valuation lane when router has AkShareProvider
            await warehouse.upsert_stocks([
                Stock(ts_code="600519.SH", symbol="600519", name="茅台", exchange="SH", board="MAIN"),
                Stock(ts_code="000001.SZ", symbol="000001", name="平安", exchange="SZ", board="MAIN"),
            ])
            await store.update_capability_priorities(Capability.STOCK_VALUATION, ["akshare"])
            router = DataRouter({"akshare": prov}, store)
            svc = SyncService(router, warehouse, store, calendar, backfill_interval_seconds=0)
            svc.extra.kinds = ("valuations",)
            seen_filters.clear()
            assert svc.extra.start(3, 2, 0)
            await svc.extra.task
            assert svc.extra.progress["valuations"]["status"] == "completed"
            assert len(seen_filters) == 1
            assert (await warehouse.get_coverage_stats())["daily_valuation_snapshots"]["rows"] == 2

            # Verify next-day incremental carry-forward uses by-date market query instead of re-downloading all stocks
            prev_end = calendar.previous_trading_day(svc.extra.end)
            prev_start = prev_end - timedelta(days=365 * 3)
            await store.set_sync_state(
                "extra_valuations",
                {
                    "window": [prev_start.isoformat(), prev_end.isoformat()],
                    "done": ["600519.SH"],
                    "failed": ["000001.SZ"],
                },
            )
            seen_filters.clear()
            assert svc.extra.start(3, 2, 0)
            await svc.extra.task
            assert svc.extra.progress["valuations"]["status"] == "completed"
            assert any(f"(TRADE_DATE='{svc.extra.end.isoformat()}')" in f for f in seen_filters)
            assert any('SECURITY_CODE in ("000001")' in f for f in seen_filters)
            assert not any("600519" in f for f in seen_filters)
    finally:
        await prov.aclose()
        warehouse.close()
        await store.close()


@pytest.mark.asyncio
async def test_history_job_fetch_sets_bulk_per_attempt_timeout(tmp_path) -> None:
    warehouse = DuckDBWarehouse(tmp_path / "timeout.duckdb")
    warehouse.init_schema()
    store = SQLiteStore(tmp_path / "timeout.db", SecretBox("timeout-test"))
    await store.init_db()
    seen_timeouts: list[tuple[str, float | None]] = []

    async def _fake_fetch(capability, method, *args, **kwargs):
        seen_timeouts.append((method, kwargs.get("per_attempt_timeout")))
        return SimpleNamespace(data=[])

    try:
        svc = SyncService(SimpleNamespace(fetch=_fake_fetch), warehouse, store, TradingCalendar())
        await svc.extra.fetch("cap", "fetch_sector_catalog", "INDUSTRY")
        await svc.extra.fetch("cap", "fetch_financial_history", "300308.SZ")
        assert seen_timeouts == [
            ("fetch_sector_catalog", 360.0),
            ("fetch_financial_history", 60.0),
        ]
    finally:
        warehouse.close()
        await store.close()
