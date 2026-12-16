from __future__ import annotations

import asyncio
import time
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.crypto import SecretBox
from app.domain.models import (
    Capability,
    DragonTigerRecord,
    FundFlow,
    IndexQuote,
    LimitUpItem,
    LimitUpPoolSnapshot,
    NewsItem,
    RealtimeQuote,
    SectorQuote,
)
from app.market.aggregator import MarketAggregator
from app.market.lhb_service import LhbService
from app.market.stock_news import load_stock_news
from app.providers.base import BaseDataProvider, ProviderProbeResult
from app.providers.registry import DEFAULT_CAPABILITY_PRIORITIES
from app.providers.router import DataRouter
from app.scheduler.engine import TradingCalendarScheduler
from app.scheduler.models import ScheduledJobRecord
from app.scheduler.store import SchedulerStore
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore


@pytest.mark.asyncio
async def test_legacy_capability_priority_migration_updates_v1_and_protects_custom(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("test-mig-key"))
    await sqlite.init_db()
    try:
        # Seed exact v1 stale defaults
        await sqlite.update_capability_priorities(Capability.SECTOR_AND_HEATMAP, ["eastmoney"])
        await sqlite.update_capability_priorities(Capability.FUND_FLOW, ["eastmoney"])
        await sqlite.update_capability_priorities(Capability.DRAGON_TIGER, ["tushare"])
        await sqlite.update_capability_priorities(Capability.FINANCIAL_SUMMARY, ["eastmoney", "tushare"])
        await sqlite.update_capability_priorities(
            Capability.DAILY_BAR, ["baostock", "tencent", "akshare", "tushare"]
        )
        # Seed user-customized priority that does NOT match v1 defaults
        await sqlite.update_capability_priorities(Capability.NEWS_FLASH, ["sina", "cls"])

        migrated_1 = await sqlite.migrate_legacy_capability_priorities(DEFAULT_CAPABILITY_PRIORITIES)
        assert set(migrated_1) == {
            Capability.SECTOR_AND_HEATMAP.value,
            Capability.FUND_FLOW.value,
            Capability.DRAGON_TIGER.value,
            Capability.FINANCIAL_SUMMARY.value,
            Capability.DAILY_BAR.value,
        }

        priorities = await sqlite.get_capability_priorities()
        for cap in (
            Capability.SECTOR_AND_HEATMAP,
            Capability.FUND_FLOW,
            Capability.DRAGON_TIGER,
            Capability.FINANCIAL_SUMMARY,
            Capability.DAILY_BAR,
        ):
            assert priorities[cap.value] == DEFAULT_CAPABILITY_PRIORITIES[cap]
        assert priorities[Capability.NEWS_FLASH.value] == ["sina", "cls"]

        # Even if user later explicitly chooses ["eastmoney"], run 2 must be a no-op
        await sqlite.update_capability_priorities(Capability.SECTOR_AND_HEATMAP, ["eastmoney"])
        migrated_2 = await sqlite.migrate_legacy_capability_priorities(DEFAULT_CAPABILITY_PRIORITIES)
        assert migrated_2 == []
        assert (await sqlite.get_capability_priorities())[Capability.SECTOR_AND_HEATMAP.value] == ["eastmoney"]
    finally:
        await sqlite.close()


@pytest.mark.asyncio
async def test_archive_finality_respects_noon_break_and_1735_lhb_cutoff(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("test-archive-key"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()

    today = date(2026, 12, 15)  # Tuesday (trading day)
    hist_day = date(2026, 12, 14)  # Monday (trading day)
    current_now = datetime(2026, 12, 15, 10, 15, tzinfo=SHANGHAI_TZ)

    class _FakeSectorAndLhbProvider(BaseDataProvider):
        provider_id = "eastmoney"
        display_name = "EastMoney"
        capabilities = {Capability.SECTOR_AND_HEATMAP, Capability.DRAGON_TIGER}

        def __init__(self) -> None:
            self.sector_calls = 0
            self.lhb_calls = 0

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=True, latency_ms=5)

        async def fetch_sectors(self, sector_type: str = "CONCEPT") -> list[SectorQuote]:
            self.sector_calls += 1
            return [
                SectorQuote(
                    sector_code="BK001",
                    name="算力",
                    sector_type=sector_type,
                    trade_date=today,
                    date_basis="upstream",
                    change_pct=float(self.sector_calls),
                )
            ]

        async def fetch_dragon_tiger(self, trade_date: date | None = None) -> list[DragonTigerRecord]:
            self.lhb_calls += 1
            td = trade_date or today
            records = [
                DragonTigerRecord(
                    ts_code="300308.SZ",
                    name="中际旭创",
                    trade_date=td,
                    close=150.0,
                    change_pct=6.2,
                    reason="日涨幅偏离值达7%",
                    buy_total=3e8,
                    sell_total=1e8,
                    net_buy=2e8,
                    seats=[],
                )
            ]
            if self.lhb_calls >= 2:
                records.append(
                    DragonTigerRecord(
                        ts_code="600519.SH",
                        name="贵州茅台",
                        trade_date=td,
                        close=1600.0,
                        change_pct=3.1,
                        reason="上交所补充",
                        buy_total=4e8,
                        sell_total=2e8,
                        net_buy=2e8,
                        seats=[],
                    )
                )
            return records

    prov = _FakeSectorAndLhbProvider()
    router = DataRouter({"eastmoney": prov}, sqlite)
    cal = TradingCalendar()
    agg = MarketAggregator(router, wh, cal, sqlite=sqlite, now_fn=lambda: current_now)
    lhb = LhbService(router, wh, sqlite, cal, now_fn=lambda: current_now)

    try:
        # 1) Sector fetch at 10:15 writes today's rows to DuckDB but does NOT mark archive_finalized
        sec_1015 = await agg.get_sectors("CONCEPT")
        assert prov.sector_calls == 1
        assert sec_1015.data[0].change_pct == 1.0
        assert await sqlite.is_archive_finalized("sectors:CONCEPT", today) is False

        # Checked at 12:00 NOON_BREAK with prefer_archive=True: must still call upstream (not freeze 10:15!)
        current_now = datetime(2026, 12, 15, 12, 0, tzinfo=SHANGHAI_TZ)
        sec_1200 = await agg.get_sectors("CONCEPT", prefer_archive=True)
        assert prov.sector_calls == 2
        assert sec_1200.data[0].change_pct == 2.0
        assert await sqlite.is_archive_finalized("sectors:CONCEPT", today) is False

        # 2) Sector fetch at 15:10 marks archive_finalized("sectors:CONCEPT", today)
        current_now = datetime(2026, 12, 15, 15, 10, tzinfo=SHANGHAI_TZ)
        sec_1510 = await agg.get_sectors("CONCEPT")
        assert prov.sector_calls == 3
        assert sec_1510.data[0].change_pct == 3.0
        assert await sqlite.is_archive_finalized("sectors:CONCEPT", today) is True

        # Subsequent prefer_archive=True hits DuckDB with is_degraded=False and 0 upstream calls
        sec_arch = await agg.get_sectors("CONCEPT", prefer_archive=True)
        assert prov.sector_calls == 3
        assert sec_arch.is_degraded is False
        assert sec_arch.provider_id == "archive:eastmoney"
        assert sec_arch.data[0].change_pct == 3.0

        # force_refresh=True bypasses finalized archive & TTL cache
        sec_force = await agg.get_sectors("CONCEPT", prefer_archive=True, force_refresh=True)
        assert prov.sector_calls == 4
        assert sec_force.data[0].change_pct == 4.0

        # 3) LHB fetch at 16:40 writes non-null net_buy rows but must NOT mark archive_finalized
        current_now = datetime(2026, 12, 15, 16, 40, tzinfo=SHANGHAI_TZ)
        lhb_1640 = await lhb.get_daily(today)
        assert prov.lhb_calls == 1
        assert len(lhb_1640.data) == 1
        assert await sqlite.is_archive_finalized("lhb", today) is False

        # Even at exact 17:35 cutoff, 16:40 pull has NOT locked out full-market refresh
        current_now = datetime(2026, 12, 15, 17, 35, tzinfo=SHANGHAI_TZ)
        assert await sqlite.is_archive_finalized("lhb", today) is False

        # At 17:36, get_daily(today, prefer_archive=True) calls upstream once & marks archive_finalized
        current_now = datetime(2026, 12, 15, 17, 36, tzinfo=SHANGHAI_TZ)
        lhb_1736 = await lhb.get_daily(today, prefer_archive=True)
        assert prov.lhb_calls == 2
        assert len(lhb_1736.data) == 2
        assert await sqlite.is_archive_finalized("lhb", today) is True

        # Next get_daily(today, prefer_archive=True) returns DuckDB in 0 upstream calls with is_degraded=False
        lhb_arch = await lhb.get_daily(today, prefer_archive=True)
        assert prov.lhb_calls == 2
        assert lhb_arch.is_degraded is False
        assert lhb_arch.provider_id == "archive:duckdb"
        assert len(lhb_arch.data) == 2

        # 4) Historical date (target_date < today) with complete net_buy in DuckDB returns immediately
        await wh.upsert_dragon_tiger(
            [
                DragonTigerRecord(
                    ts_code="002261.SZ",
                    name="拓维信息",
                    trade_date=hist_day,
                    close=32.0,
                    change_pct=10.0,
                    reason="历史涨停",
                    buy_total=2e8,
                    sell_total=0.5e8,
                    net_buy=1.5e8,
                    seats=[],
                )
            ]
        )
        lhb_hist = await lhb.get_daily(hist_day, prefer_archive=True)
        assert prov.lhb_calls == 2
        assert lhb_hist.is_degraded is False
        assert lhb_hist.provider_id == "archive:duckdb"
        assert len(lhb_hist.data) == 1 and lhb_hist.data[0].ts_code == "002261.SZ"
    finally:
        await router.aclose()
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_load_stock_news_ttl_dedups_repeated_calls(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("test-news-key"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    wh2 = DuckDBWarehouse(tmp_path / "other.duckdb")
    wh2.init_schema()

    class _NewsProvider(BaseDataProvider):
        provider_id = "eastmoney"
        display_name = "EastMoney"
        capabilities = {Capability.STOCK_NEWS}

        def __init__(self) -> None:
            self.calls = 0

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=True, latency_ms=5)

        async def fetch_stock_news(self, ts_code: str, limit: int = 20) -> list[NewsItem]:
            self.calls += 1
            return [
                NewsItem(
                    news_id=f"news-{self.calls}",
                    news_type="FLASH",
                    source="东方财富",
                    published_at=datetime(2026, 12, 15, 10, 0, tzinfo=SHANGHAI_TZ),
                    title="中际旭创订单增长",
                    content="细节",
                    related_codes=[ts_code],
                )
            ]

    class _AnnProvider(BaseDataProvider):
        provider_id = "cninfo"
        display_name = "Cninfo"
        capabilities = {Capability.STOCK_ANNOUNCEMENTS}

        def __init__(self) -> None:
            self.calls = 0

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=True, latency_ms=5)

        async def fetch_stock_announcements(self, ts_code: str, limit: int = 20) -> list[NewsItem]:
            self.calls += 1
            return [
                NewsItem(
                    news_id=f"ann-{self.calls}",
                    news_type="NOTICE",
                    source="巨潮资讯",
                    published_at=datetime(2026, 12, 15, 11, 0, tzinfo=SHANGHAI_TZ),
                    title="关于年度业绩预告的公告",
                    content="预告",
                    related_codes=[ts_code],
                )
            ]

    news_prov = _NewsProvider()
    ann_prov = _AnnProvider()
    router = DataRouter({"eastmoney": news_prov, "cninfo": ann_prov}, sqlite)
    router2 = DataRouter({"eastmoney": news_prov, "cninfo": ann_prov}, sqlite)

    try:
        items1, prov1, deg1 = await load_stock_news(router, wh, "300308.SZ", ttl_seconds=120.0)
        assert news_prov.calls == 1
        assert ann_prov.calls == 1
        assert deg1 is False
        assert len(items1) == 2
        assert "cninfo" in prov1 and "eastmoney" in prov1

        # Second call within TTL hits DuckDB cleanly without calling upstream
        items2, prov2, deg2 = await load_stock_news(router, wh, "300308.SZ", ttl_seconds=120.0)
        assert news_prov.calls == 1
        assert ann_prov.calls == 1
        assert deg2 is False
        assert prov2 == "duckdb"
        assert len(items2) == 2

        # Separate warehouse DB (e.g. separate test) must NOT share _NEWS_REFRESH_MONO cache
        items_other, _, deg_other = await load_stock_news(router2, wh2, "300308.SZ", ttl_seconds=120.0)
        assert news_prov.calls == 2
        assert ann_prov.calls == 2
        assert deg_other is False
        assert len(items_other) == 2

        # force_refresh=True bypasses TTL cache on original warehouse
        items3, _, deg3 = await load_stock_news(
            router, wh, "300308.SZ", ttl_seconds=120.0, force_refresh=True
        )
        assert news_prov.calls == 3
        assert ann_prov.calls == 3
        assert deg3 is False
        assert len(items3) >= 2
    finally:
        await router.aclose()
        await router2.aclose()
        wh.close()
        wh2.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_overview_parallel_gather_session_ttls_and_limit_up_fund_flow_archive(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("test-agg-key"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()

    today = date(2026, 12, 15)
    current_now = datetime(2026, 12, 15, 10, 30, tzinfo=SHANGHAI_TZ)

    class _SlowParallelProvider(BaseDataProvider):
        provider_id = "tencent"
        display_name = "Tencent"
        capabilities = {Capability.REALTIME_QUOTE, Capability.LIMIT_UP_POOL, Capability.FUND_FLOW}

        def __init__(self) -> None:
            self.quote_calls = 0
            self.index_calls = 0
            self.limit_calls = 0
            self.flow_calls = 0
            self.delay = 0.0

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=True, latency_ms=5)

        async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
            self.quote_calls += 1
            return [
                RealtimeQuote(
                    ts_code=code,
                    name=code,
                    trade_time=current_now,
                    price=10.0,
                    pre_close=9.5,
                    open=9.6,
                    high=10.1,
                    low=9.5,
                    change_pct=5.26,
                    volume=1000,
                    amount=1e7,
                )
                for code in ts_codes
            ]

        async def fetch_index_quotes(self, index_codes: list[str]) -> list[IndexQuote]:
            self.index_calls += 1
            if self.delay:
                await asyncio.sleep(self.delay)
            return [
                IndexQuote(
                    code="000001.SH",
                    name="上证指数",
                    price=3500.0,
                    pre_close=3480.0,
                    change_pct=0.57,
                    amount=5e11,
                    trade_time=current_now,
                ),
                IndexQuote(
                    code="399001.SZ",
                    name="深证成指",
                    price=11000.0,
                    pre_close=10900.0,
                    change_pct=0.92,
                    amount=6e11,
                    trade_time=current_now,
                ),
            ]

        async def fetch_limit_up_pool_snapshot(self, trade_date: date) -> LimitUpPoolSnapshot:
            self.limit_calls += 1
            if self.delay:
                await asyncio.sleep(self.delay)
            return LimitUpPoolSnapshot(
                trade_date=trade_date,
                complete_pools={"SEALED", "BROKEN", "LIMIT_DOWN"},
                items=[
                    LimitUpItem(
                        ts_code="002261.SZ",
                        name="拓维信息",
                        trade_date=trade_date,
                        date_basis="upstream",
                        price=33.0,
                        change_pct=10.0,
                        consecutive_days=2,
                        status="SEALED",
                    )
                ],
            )

        async def fetch_fund_flows(self, target_type: str = "SECTOR") -> list[FundFlow]:
            self.flow_calls += 1
            return [
                FundFlow(
                    target_type="SECTOR",
                    target_code="BK001",
                    target_name="算力",
                    trade_date=today,
                    date_basis="upstream",
                    timestamp=current_now,
                    main_net_inflow=5.5e8,
                )
            ]

    prov = _SlowParallelProvider()
    router = DataRouter({"tencent": prov}, sqlite)
    snap_mock = SimpleNamespace(
        get_cached_snapshot_quotes=lambda: ([{"change_pct": 1.0, "trade_time": current_now.isoformat()}] * 60, False)
    )
    agg = MarketAggregator(router, wh, TradingCalendar(), stock_list_service=snap_mock, sqlite=sqlite, now_fn=lambda: current_now)

    try:
        # 1) get_market_overview runs index + limit-up ladder concurrently via asyncio.gather
        prov.delay = 0.15
        t0 = time.perf_counter()
        ov = await agg.get_market_overview()
        elapsed = time.perf_counter() - t0
        assert elapsed < 0.28
        assert ov.data.limit_up_count == 1
        assert prov.index_calls == 1 and prov.limit_calls == 1
        prov.delay = 0.0

        # 2) Session-aware TTL deduplicates refresh_quotes; force_refresh bypasses
        await agg.refresh_quotes(["300308.SZ"])
        await agg.refresh_quotes(["300308.SZ"])
        assert prov.quote_calls == 1
        await agg.refresh_quotes(["300308.SZ"], force_refresh=True)
        assert prov.quote_calls == 2

        # 3) Limit-up and fund_flow finality at 15:10
        current_now = datetime(2026, 12, 15, 15, 10, tzinfo=SHANGHAI_TZ)
        lu_1510 = await agg.get_limit_up_ladder()
        assert lu_1510.is_degraded is False
        assert await sqlite.is_archive_finalized("limit_up", today) is True
        lu_calls_after_1510 = prov.limit_calls
        lu_arch = await agg.get_limit_up_ladder(prefer_archive=True)
        assert prov.limit_calls == lu_calls_after_1510
        assert lu_arch.is_degraded is False
        assert lu_arch.provider_id == "archive:tencent"

        # force_refresh=True bypasses both _limit_up_cache and DataRouter TTL cache
        await agg.get_limit_up_ladder(prefer_archive=True, force_refresh=True)
        assert prov.limit_calls == lu_calls_after_1510 + 1

        ff_1510 = await agg.get_market_fund_flow()
        assert ff_1510.is_degraded is False
        assert await sqlite.is_archive_finalized("fund_flow", today) is True
        ff_calls_after_1510 = prov.flow_calls
        ff_arch = await agg.get_market_fund_flow(prefer_archive=True)
        assert prov.flow_calls == ff_calls_after_1510
        assert ff_arch.is_degraded is False
        assert ff_arch.provider_id == "archive:tencent"
    finally:
        await router.aclose()
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_scheduler_lhb_and_limit_up_passes_force_refresh(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("test-sched-key"))
    await sqlite.init_db()
    store = SchedulerStore(sqlite.session_factory)
    lhb_mock = SimpleNamespace(
        get_daily=AsyncMock(return_value=SimpleNamespace(data=[], provider_id="eastmoney")),
        backfill_top_seats=AsyncMock(return_value=0),
    )
    agg_mock = SimpleNamespace(
        get_limit_up_ladder=AsyncMock(return_value=SimpleNamespace(data=[])),
    )
    sched = TradingCalendarScheduler(
        store=store,
        calendar=TradingCalendar(),
        sync_service=SimpleNamespace(),
        lhb_service=lhb_mock,
        screener_service=SimpleNamespace(),
        workflow_engine=SimpleNamespace(),
        market_aggregator=agg_mock,
    )
    try:
        now = datetime.now(SHANGHAI_TZ)
        job = ScheduledJobRecord(
            job_id="job_lhb_test",
            name="LHB同步",
            job_type="DATA_SYNC",
            cron_expr="35 17 * * 1-5",
            calendar_mode="TRADING_DAY_ONLY",
            config={"sync_action": "lhb_and_limit_up"},
            created_at=now,
            updated_at=now,
        )
        await sched._run_job_body(job)
        lhb_mock.get_daily.assert_awaited_once_with(None, force_refresh=True)
        agg_mock.get_limit_up_ladder.assert_awaited_once_with(force_refresh=True)
    finally:
        await sqlite.close()


@pytest.mark.asyncio
async def test_indices_persisted_fallback_post_close_fast_path_and_sector_dedup(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("test-p1-idx-key"))
    await sqlite.init_db()
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    today = date(2026, 12, 15)
    current_now = datetime(2026, 12, 15, 15, 10, tzinfo=SHANGHAI_TZ)

    class _FlakyIndicesAndDupSectorProvider(BaseDataProvider):
        provider_id = "eastmoney"
        display_name = "EastMoney"
        capabilities = {Capability.REALTIME_QUOTE, Capability.SECTOR_AND_HEATMAP, Capability.LIMIT_UP_POOL}

        def __init__(self) -> None:
            self.fail_indices = False
            self.index_calls = 0

        async def probe(self, capability: Capability) -> ProviderProbeResult:
            return ProviderProbeResult(capability=capability, ok=True, latency_ms=5)

        async def fetch_index_quotes(self, codes: list[str]) -> list[IndexQuote]:
            self.index_calls += 1
            if self.fail_indices:
                raise RuntimeError("upstream timeout")
            return [
                IndexQuote(
                    code=code,
                    name=code,
                    price=3400.0 + idx,
                    pre_close=3373.0 + idx,
                    change_pct=0.8,
                    amount=5e11,
                    trade_time=datetime(2026, 12, 15, 15, 0, tzinfo=SHANGHAI_TZ),
                    trade_time_verified=True,
                )
                for idx, code in enumerate(codes)
            ]

        async def fetch_sectors(self, sector_type: str = "INDUSTRY") -> list[SectorQuote]:
            return [
                SectorQuote(
                    sector_code="THS:881145",
                    name="电力",
                    sector_type=sector_type,
                    trade_date=today,
                    date_basis="upstream",
                    change_pct=2.47,
                    amount=1.2e10,
                    net_inflow=None,
                ),
                SectorQuote(
                    sector_code="BK0428",
                    name="电力",
                    sector_type=sector_type,
                    trade_date=today,
                    date_basis="upstream",
                    change_pct=2.50,
                    amount=1.5e10,
                    net_inflow=8.5e8,
                    leader_name="长江电力",
                ),
                SectorQuote(
                    sector_code="BK0429",
                    name="半导体",
                    sector_type=sector_type,
                    trade_date=today,
                    date_basis="upstream",
                    change_pct=1.80,
                    amount=2.0e10,
                ),
            ]

        async def fetch_limit_up_pool_snapshot(self, trade_date: date | None = None) -> LimitUpPoolSnapshot:
            return LimitUpPoolSnapshot(trade_date=today, items=[], complete_pools={"SEALED", "BROKEN", "LIMIT_DOWN"})

    prov = _FlakyIndicesAndDupSectorProvider()
    router = DataRouter({"eastmoney": prov}, sqlite)
    agg = MarketAggregator(router, wh, TradingCalendar(), sqlite=sqlite, now_fn=lambda: current_now)
    try:
        # 1) Sector deduplication keeps richer BK0428 "电力" and eliminates duplicate tile
        sec_env = await agg.get_sectors("INDUSTRY")
        names = [s.name for s in sec_env.data]
        assert names == ["电力", "半导体"]
        assert sec_env.data[0].sector_code == "BK0428"
        assert sec_env.data[0].net_inflow == pytest.approx(8.5e8)

        # 2) First overview call saves last_indices_snapshot to SQLite
        ov1 = await agg.get_market_overview(prefer_archive=False)
        assert len(ov1.data.indices) == 6
        assert prov.index_calls == 1

        # 3) Post-close prefer_archive=True serves persisted indices in <5ms WITHOUT hitting upstream
        router._cache.clear()
        ov_arch = await agg.get_market_overview(prefer_archive=True)
        assert prov.index_calls == 1
        assert len(ov_arch.data.indices) == 6
        assert ov_arch.data.index_status.source.startswith("archive:")

        # 4) Even if force_refresh=True fails upstream, falls back to persisted indices instead of blank []
        prov.fail_indices = True
        router._cache.clear()
        ov_fb = await agg.get_market_overview(prefer_archive=False, force_refresh=True)
        assert prov.index_calls == 2
        assert len(ov_fb.data.indices) == 6
        assert ov_fb.is_degraded is True
        assert "cached_indices_fallback" in (ov_fb.degraded_reason or "")
    finally:
        await router.aclose()
        wh.close()
        await sqlite.close()
