import asyncio
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.crypto import SecretBox
from app.domain.models import Capability, DailyBar, DataEnvelope, Stock, StockCatalog, StockFinancialReport
from app.market.sync_service import SyncService
from app.providers.akshare_adapter import akshare_daily_bars
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore


@pytest.mark.asyncio
async def test_partial_catalog_uses_backup_and_preserves_saved_metadata(tmp_path) -> None:
    warehouse = DuckDBWarehouse(tmp_path / "market.duckdb")
    warehouse.init_schema()
    store = SQLiteStore(tmp_path / "app.db", SecretBox("key"))
    await store.init_db()
    now = datetime.now(SHANGHAI_TZ)
    sh = Stock(ts_code="600519.SH", symbol="600519", name="茅台", exchange="SH", board="MAIN")
    sz = Stock(ts_code="300750.SZ", symbol="300750", name="宁德时代", exchange="SZ", board="CHINEXT")
    bj = Stock(ts_code="920113.BJ", symbol="920113", name="邦泽", exchange="BJ", board="BSE")
    try:
        await warehouse.upsert_stocks([sh.model_copy(update={"industry": "白酒", "concepts": ["消费"]})])
        fetch = AsyncMock(side_effect=[
            DataEnvelope(
                provider_id="akshare", fetched_at=now,
                data=StockCatalog(stocks=[sh, bj], failed_partitions={"SZ:A股列表": "连接超时"}),
            ),
            DataEnvelope(provider_id="sina", fetched_at=now, data=StockCatalog(stocks=[sz])),
        ])
        service = SyncService(SimpleNamespace(fetch=fetch), warehouse, store)
        result = await service.sync_stock_basics()
        assert result["status"] == "partial"
        assert result["by_market"] == {"SH": 1, "SZ": 1, "BJ": 1}
        assert result["fallback_count"] == 1 and result["fallback_provider"] == "sina"
        assert fetch.await_args.kwargs["exclude_providers"] == {"akshare"}
        saved = await warehouse.get_stock(sh.ts_code)
        assert saved.industry == "白酒" and saved.concepts == ["消费"]
        assert (await warehouse.get_coverage_stats())["daily_valuation_snapshots"]["rows"] == 0
    finally:
        warehouse.close()
        await store.close()


@pytest.mark.asyncio
async def test_empty_backfill_is_retried_for_the_same_window(tmp_path) -> None:
    warehouse = DuckDBWarehouse(tmp_path / "market.duckdb")
    warehouse.init_schema()
    store = SQLiteStore(tmp_path / "app.db", SecretBox("key"))
    await store.init_db()
    now = datetime.now(SHANGHAI_TZ)
    calendar = TradingCalendar()
    today = calendar.completed_session_day(now)
    code = "920113.BJ"
    stock = Stock(ts_code=code, symbol="920113", name="邦泽", exchange="BJ", board="BSE", list_date=today)
    try:
        await warehouse.upsert_stocks([stock])
        row = DailyBar(ts_code=code, trade_date=today, open=10, high=10, low=10, close=10, pre_close=10,
                       change_pct=0, volume=1000)
        fetch = AsyncMock(side_effect=[
            DataEnvelope(provider_id="sina", fetched_at=now, data=[]),
            DataEnvelope(provider_id="sina", fetched_at=now, data=[row]),
        ])
        svc = SyncService(SimpleNamespace(fetch=fetch), warehouse, store, calendar, backfill_interval_seconds=0)
        assert (await svc.backfill_daily_bars(years=1, limit_codes=1))["remaining"] == 1
        checkpoint = await store.get_sync_state("backfill_checkpoint")
        assert checkpoint["completed_codes"] == [] and checkpoint["failed_codes"] == [code]
        assert (await svc.backfill_daily_bars(years=1, limit_codes=1))["remaining"] == 0
        assert fetch.await_count == 2 and fetch.await_args.args[0] == Capability.DAILY_BAR
        saved = await warehouse.query_daily_bars(code)
        assert len(saved) == 1 and saved[0].amount is None
    finally:
        warehouse.close()
        await store.close()


@pytest.mark.asyncio
async def test_financial_history_uses_disclosure_cutoff_and_preserves_existing_fields(tmp_path) -> None:
    warehouse = DuckDBWarehouse(tmp_path / "market.duckdb")
    warehouse.init_schema()
    code = "600519.SH"
    announced = date(2026, 10, 31)
    report = StockFinancialReport(
        ts_code=code, report_period="2026-09-30", revenue=123, net_profit=45, announcement_date=announced, roe=12,
    )
    try:
        await warehouse.upsert_financial_report(report)
        await warehouse.upsert_financial_report(report.model_copy(update={"roe": None, "announcement_date": None}))
        assert await warehouse.query_latest_financial(code, as_of=announced - timedelta(days=1)) is None
        assert (await warehouse.query_latest_financial(code, as_of=announced)).roe == 12
    finally:
        warehouse.close()


def test_akshare_normalized_daily_units_and_missing_amount() -> None:
    day = date(2026, 12, 11)
    rows = [{"date": day, "open": 10, "high": 12, "low": 9, "close": 11, "volume": 123400, "amount": 456000}]
    [record] = akshare_daily_bars("600519.SH", rows, day, day)
    assert record.volume == 123400 and record.amount == 456000
    rows[0]["amount"] = None
    assert akshare_daily_bars("600519.SH", rows, day, day)[0].amount is None


@pytest.mark.asyncio
async def test_parallel_backfill_batches_resume_after_cancel(tmp_path) -> None:
    warehouse = DuckDBWarehouse(tmp_path / "market.duckdb")
    warehouse.init_schema()
    store = SQLiteStore(tmp_path / "app.db", SecretBox("key"))
    await store.init_db()
    calendar = TradingCalendar()
    now = datetime.now(SHANGHAI_TZ)
    end = calendar.completed_session_day(now)
    codes = ["000001.SZ", "000002.SZ", "000003.SZ"]
    calls = []
    active = peak = 0

    async def fetch(cap, method, code, start, stop, *, accept, **kwargs):
        nonlocal active, peak
        calls.append(code)
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        rows = [DailyBar(ts_code=code, trade_date=end, open=10, high=10, low=10, close=10,
                         pre_close=10, change_pct=0, volume=1000)]
        assert accept(rows)
        return DataEnvelope(provider_id="tencent", fetched_at=now, data=rows)

    async def progress(event):
        if event.get("done") == 2 and event["status"] == "running":
            svc.cancel()

    try:
        await warehouse.upsert_stocks([
            Stock(ts_code=code, symbol=code[:6], name=code, exchange="SZ", board="MAIN", list_date=end)
            for code in codes
        ])
        svc = SyncService(SimpleNamespace(fetch=fetch), warehouse, store, calendar, progress,
                          backfill_interval_seconds=0)
        result = await svc.backfill_daily_bars(workers=2)
        assert result["status"] == "cancelled" and result["bars"] == 2 and peak == 2
        assert (await store.get_sync_state("backfill_checkpoint"))["completed_codes"] == codes[:2]
        assert (await svc.backfill_daily_bars(workers=2))["remaining"] == 0
        assert calls == codes
        for code in codes:
            assert (await warehouse.query_daily_bars(code))[0].ts_code == code
    finally:
        warehouse.close()
        await store.close()


@pytest.mark.asyncio
async def test_daily_backfill_fast_close_catchup_ex_dividend_and_ipo_inference(tmp_path) -> None:
    from app.domain.models import DailyValuationSnapshot, RealtimeQuote

    warehouse = DuckDBWarehouse(tmp_path / "market.duckdb")
    warehouse.init_schema()
    store = SQLiteStore(tmp_path / "app.db", SecretBox("key"))
    await store.init_db()
    calendar = TradingCalendar()
    now = datetime.now(SHANGHAI_TZ)
    end = calendar.completed_session_day(now)
    prev_end = calendar.previous_trading_day(end)
    prev_start = prev_end - timedelta(days=365 * 3)
    trade_dt = datetime(end.year, end.month, end.day, 15, 0, tzinfo=SHANGHAI_TZ)

    normal_code = "600519.SH"
    ex_div_code = "000001.SZ"
    ipo_code = "001232.SZ"
    daily_bar_calls: list[str] = []

    async def fetch(cap, method, *args, **kwargs):
        if cap == Capability.REALTIME_QUOTE:
            return DataEnvelope(
                provider_id="tencent",
                fetched_at=now,
                data=[
                    RealtimeQuote(
                        ts_code=normal_code, name="茅台", trade_time=trade_dt,
                        price=1550.0, pre_close=1540.0, open=1541.0, high=1555.0, low=1538.0,
                        change_pct=0.65, volume=10000.0, amount=1.55e7, turnover_rate=0.4,
                    ),
                    RealtimeQuote(
                        ts_code=ex_div_code, name="平安", trade_time=trade_dt,
                        price=10.5, pre_close=10.0, open=10.1, high=10.6, low=10.0,  # ex-div! prev_close was 12.0
                        change_pct=5.0, volume=50000.0, amount=5.2e5, turnover_rate=0.8,
                    ),
                    RealtimeQuote(
                        ts_code=ipo_code, name="嘉立创", trade_time=trade_dt,
                        price=190.0, pre_close=188.0, open=188.5, high=191.0, low=187.5,
                        change_pct=1.06, volume=8000.0, amount=1.5e6, turnover_rate=2.1,
                    ),
                ],
            )
        code = args[0]
        daily_bar_calls.append(code)
        # Return adjusted full history for ex_div_code covering expected window
        rows = []
        d = prev_start
        while d <= end:
            if calendar.is_trading_day(d):
                rows.append(
                    DailyBar(
                        ts_code=code, trade_date=d, open=10.0, high=10.6, low=9.9,
                        close=10.5 if d == end else 10.0, pre_close=10.0, change_pct=0.0, volume=10000.0,
                    )
                )
            d += timedelta(days=1)
        return DataEnvelope(provider_id="tencent", fetched_at=now, data=rows)

    try:
        await warehouse.upsert_stocks([
            Stock(ts_code=normal_code, symbol="600519", name="茅台", exchange="SH", board="MAIN"),
            Stock(ts_code=ex_div_code, symbol="000001", name="平安", exchange="SZ", board="MAIN"),
            Stock(ts_code=ipo_code, symbol="001232", name="嘉立创", exchange="SZ", board="MAIN", list_date=None),
        ])
        # Seed previous day closes in DuckDB + IPO valuation snapshot starting at prev_end
        await warehouse.upsert_daily_bars([
            DailyBar(ts_code=normal_code, trade_date=prev_end, open=1530, high=1545, low=1525, close=1540.0, pre_close=1530, change_pct=0.65, volume=9000),
            DailyBar(ts_code=ex_div_code, trade_date=prev_end, open=11.9, high=12.1, low=11.8, close=12.0, pre_close=11.9, change_pct=0.84, volume=40000),
            DailyBar(ts_code=ipo_code, trade_date=prev_end, open=185, high=189, low=184, close=188.0, pre_close=185, change_pct=1.62, volume=7000),
        ])
        await warehouse.upsert_valuation_snapshots([
            DailyValuationSnapshot(ts_code=ipo_code, trade_date=prev_end, pe_ttm=30.0, pb=5.0),
        ])
        await store.set_sync_state(
            "backfill_checkpoint",
            {
                "start_date": prev_start.isoformat(),
                "end_date": prev_end.isoformat(),
                "completed_codes": [normal_code, ex_div_code],
                "failed_codes": [ipo_code],
            },
        )
        svc = SyncService(SimpleNamespace(fetch=fetch), warehouse, store, calendar, backfill_interval_seconds=0)
        res = await svc.backfill_daily_bars(years=3, limit_codes=0, workers=2)
        assert res["status"] == "completed" and res["remaining"] == 0
        # Only ex-dividend stock should re-download full DAILY_BAR history!
        assert daily_bar_calls == [ex_div_code]
        normal_bars = await warehouse.query_daily_bars(normal_code, limit=5)
        assert any(b.trade_date == end and b.close == pytest.approx(1550.0) for b in normal_bars)
        ipo_bars = await warehouse.query_daily_bars(ipo_code, limit=5)
        assert any(b.trade_date == end and b.close == pytest.approx(190.0) for b in ipo_bars)
    finally:
        warehouse.close()
        await store.close()
