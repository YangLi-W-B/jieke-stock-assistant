import asyncio
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.core.config import Settings
from app.core.crypto import SecretBox
from app.domain.models import Capability, DataEnvelope, IndexQuote, LimitUpItem, LimitUpPoolSnapshot, RealtimeQuote, Stock
from app.main import create_app
from app.market.aggregator import MarketAggregator
from app.market.stock_list_service import StockListService
from app.providers.base import BaseDataProvider, ProviderProbeResult
from app.providers.router import DataRouter
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore


class _CountingSpotProvider(BaseDataProvider):
    provider_id = "eastmoney"
    display_name = "Mock Spot"
    capabilities = {Capability.STOCK_BASIC, Capability.REALTIME_QUOTE}

    def __init__(self, pairs: list[tuple[Stock, RealtimeQuote]], *, fail: bool = False, delay: float = 0.03) -> None:
        self._pairs = pairs
        self._fail = fail
        self._delay = delay
        self.spot_calls = 0

    async def probe(self, capability: Capability) -> ProviderProbeResult:
        return ProviderProbeResult(capability=capability, ok=not self._fail, latency_ms=1)

    async def fetch_market_spot_snapshot(self) -> list[tuple[Stock, RealtimeQuote]]:
        self.spot_calls += 1
        await asyncio.sleep(self._delay)
        if self._fail:
            raise RuntimeError("upstream down")
        return list(self._pairs)

    async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
        if self._fail:
            return []
        by_code = {q.ts_code: q for _, q in self._pairs}
        return [by_code[c] for c in ts_codes if c in by_code]


def _make_pairs(count: int) -> list[tuple[Stock, RealtimeQuote]]:
    now = datetime.now(SHANGHAI_TZ)
    pairs: list[tuple[Stock, RealtimeQuote]] = []
    for i in range(count):
        if i % 3 == 0:
            code = f"{600000 + i:06d}.SH"
            ex, board = "SH", "MAIN"
        elif i % 3 == 1:
            code = f"{300000 + i:06d}.SZ"
            ex, board = "SZ", "CHINEXT"
        else:
            code = f"{688000 + i:06d}.SH"
            ex, board = "SH", "STAR"
        sym = code.split(".")[0]
        chg = round(-5.0 + (i % 26), 2)
        is_lu = chg >= 10.0 and board == "MAIN"
        s = Stock(
            ts_code=code,
            symbol=sym,
            name=f"测试股{i:03d}",
            exchange=ex,
            board=board,
            industry="半导体" if i % 2 == 0 else "通信设备",
            total_mv=float((i + 1) * 1e9),
            pe_ttm=20.0 + (i % 10),
        )
        q = RealtimeQuote(
            ts_code=code,
            name=s.name,
            trade_time=now,
            price=round(10.0 + i * 0.5, 2),
            pre_close=10.0,
            open=10.0,
            high=11.0,
            low=9.5,
            change_pct=chg,
            volume=10000.0,
            amount=float((i + 1) * 1e7),
            turnover_rate=round(1.0 + (i % 12), 2),
            volume_ratio=1.5,
            is_limit_up=is_lu,
        )
        pairs.append((s, q))
    return pairs


@pytest.mark.asyncio
async def test_stock_list_30s_cache_single_flight_backfill_global_sort_and_fallback(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("secret-key"))
    await sqlite.init_db()
    warehouse = DuckDBWarehouse(tmp_path / "market.duckdb")
    warehouse.init_schema()

    pairs = _make_pairs(120)
    # Seed only 12 starter stocks in DuckDB to simulate fresh install
    await warehouse.upsert_stocks([s for s, _ in pairs[:12]])
    assert await warehouse.count_stocks() == 12

    spot_prov = _CountingSpotProvider(pairs)
    router = DataRouter({"eastmoney": spot_prov}, sqlite)
    aggregator = MarketAggregator(router, warehouse, TradingCalendar())
    svc = StockListService(router, warehouse, aggregator, cache_ttl_seconds=30.0)

    try:
        # 1. Five concurrent cold-cache requests trigger ONLY ONE upstream snapshot fetch (single-flight lock)
        pages = await asyncio.gather(*[svc.query_page(page=1, page_size=20, sort_by="change_pct", sort_dir="desc") for _ in range(5)])
        assert spot_prov.spot_calls == 1
        p1 = pages[0]
        assert p1["total"] == 120
        assert p1["filtered_total"] == 120
        assert p1["total_pages"] == 6
        assert len(p1["items"]) == 20
        assert p1["cache_ttl_seconds"] == 30
        assert p1["is_degraded"] is False
        # Globally sorted by change_pct desc across ALL 120 stocks
        chgs = [item["change_pct"] for item in p1["items"]]
        assert chgs == sorted(chgs, reverse=True)

        # 2. DuckDB auto-backfilled from 12 starter stocks -> 120 stocks
        assert await warehouse.count_stocks() == 120

        # 3. Subsequent page-2 / board / quick_filter queries within 30s hit cache (0 extra fetches)
        p2 = await svc.query_page(page=2, page_size=20, sort_by="change_pct", sort_dir="desc")
        assert spot_prov.spot_calls == 1
        assert p2["page"] == 2
        assert p2["items"][0]["ts_code"] != p1["items"][0]["ts_code"]

        lu = await svc.query_page(quick_filter="LIMIT_UP", board="MAIN", page=1, page_size=50)
        assert spot_prov.spot_calls == 1
        assert lu["filtered_total"] > 0
        assert all(item["is_limit_up"] and item["board"] == "MAIN" for item in lu["items"])

        # 4. Graceful fallback to Option A when all snapshot providers fail
        fail_prov = _CountingSpotProvider(pairs, fail=True, delay=0.0)
        router_fail = DataRouter({"eastmoney": fail_prov}, sqlite)
        agg_fail = MarketAggregator(router_fail, warehouse, TradingCalendar())
        svc_fail = StockListService(router_fail, warehouse, agg_fail, cache_ttl_seconds=30.0)
        degraded = await svc_fail.query_page(board="STAR", page=1, page_size=10)
        assert degraded["is_degraded"] is True
        assert degraded["filtered_total"] == 40
        assert len(degraded["items"]) == 10
        assert all(item["board"] == "STAR" for item in degraded["items"])
        await svc_fail.shutdown()
    finally:
        await svc.shutdown()
        warehouse.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_market_overview_aligns_with_limit_up_ladder_and_full_snapshot(tmp_path: Path) -> None:
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("secret-key"))
    await sqlite.init_db()
    warehouse = DuckDBWarehouse(tmp_path / "market.duckdb")
    warehouse.init_schema()

    now = datetime.now(SHANGHAI_TZ)
    trade_day = TradingCalendar().market_data_day(now)
    trade_time = now.replace(year=trade_day.year, month=trade_day.month, day=trade_day.day).isoformat()
    fake_router = SimpleNamespace(
        fetch=AsyncMock(
            side_effect=[
                # 1st call: fetch_index_quotes
                DataEnvelope(
                    data=[IndexQuote(code="000001.SH", name="上证指数", price=3629.1, pre_close=3652.8, change_pct=-0.65, volume=1e8, amount=8500e8)],
                    provider_id="tencent",
                    fetched_at=now,
                ),
                # 2nd call: fetch_limit_up_pool (57 sealed, max 5 boards)
                DataEnvelope(
                    data=LimitUpPoolSnapshot(trade_date=trade_day, complete_pools={"SEALED"}, items=[
                        LimitUpItem(
                            ts_code=f"{600100 + i:06d}.SH",
                            name=f"涨停{i}",
                            trade_date=trade_day,
                            date_basis="upstream",
                            price=20.0,
                            change_pct=10.0,
                            consecutive_days=5 if i == 0 else 1,
                            status="SEALED",
                        )
                        for i in range(57)
                    ]),
                    provider_id="eastmoney",
                    fetched_at=now,
                ),
            ]
        )
    )
    fake_stock_list = SimpleNamespace(
        get_cached_snapshot_quotes=lambda: (
            [{"change_pct": 1.2, "trade_time": trade_time, "amount": 1e8}] * 1800
            + [{"change_pct": -1.5, "trade_time": trade_time, "amount": 1e8}] * 3200,
            False,
        )
    )
    agg = MarketAggregator(fake_router, warehouse, TradingCalendar(), stock_list_service=fake_stock_list)
    env = await agg.get_market_overview()
    ov = env.data
    assert ov.up_count == 1800
    assert ov.down_count == 3200
    # Must reconcile with sealed limit-up ladder instead of reporting 0
    assert ov.limit_up_count == 57
    assert ov.max_consecutive_boards == 5
    assert ov.broken_board_count is None
    assert ov.pool_status["BROKEN"].state == "missing"

    warehouse.close()
    await sqlite.close()


def test_stocks_api_supports_legacy_limit_offset_and_new_pagination_fields(tmp_path: Path) -> None:
    cfg = Settings(data_dir=tmp_path, enable_poller=False, enable_scheduler=False)
    app = create_app(cfg)
    with TestClient(app) as client:
        c = app.state.container
        # Disable live upstream providers to test deterministic local/fallback path cleanly
        c.stock_list._fetch_full_snapshot = AsyncMock(side_effect=RuntimeError("offline test"))  # type: ignore[method-assign]
        c.aggregator.refresh_quotes = AsyncMock(
            return_value=DataEnvelope(data=[], provider_id="mock", fetched_at=datetime.now(SHANGHAI_TZ))
        )  # type: ignore[method-assign]
        r_legacy = client.get("/api/stocks?limit=5&offset=5")
        assert r_legacy.status_code == 200
        body = r_legacy.json()
        assert body["total"] >= 12
        assert len(body["items"]) == 5
        assert body["page"] == 2
        assert "filtered_total" in body and "total_pages" in body and "cache_ttl_seconds" in body


@pytest.mark.asyncio
async def test_review_fixes_duckdb_metadata_preserve_swr_backoff_fallback_clamp_and_ladder_ttl(tmp_path: Path) -> None:
    import re
    import httpx
    import respx
    from app.providers.eastmoney import EastMoneyDirectProvider
    from app.providers.sina import SinaQuoteProvider

    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("secret-key"))
    await sqlite.init_db()
    warehouse = DuckDBWarehouse(tmp_path / "market.duckdb")
    warehouse.init_schema()

    try:
        # C1: Upserting Sina-style Stock(industry="", concepts=[], list_date=None) MUST NOT wipe existing metadata
        await warehouse.upsert_stocks([
            Stock(
                ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT",
                industry="通信设备", concepts=["算力CPO", "AI硬件"], list_date=date(2012, 4, 10),
                total_mv=1824e8, pe_ttm=34.2,
            )
        ])
        await warehouse.upsert_stocks([
            Stock(
                ts_code="300308.SZ", symbol="300308", name="中际旭创", exchange="SZ", board="CHINEXT",
                industry="", concepts=[], list_date=None, total_mv=1900e8, pe_ttm=None,
            )
        ])
        st = await warehouse.get_stock("300308.SZ")
        assert st is not None
        assert st.industry == "通信设备"
        assert st.concepts == ["算力CPO", "AI硬件"]
        assert st.list_date == date(2012, 4, 10)
        assert st.total_mv == 1900e8
        assert st.pe_ttm == 34.2

        # I3 (EastMoney partial-page failure must raise rather than return truncated healthy snapshot)
        with respx.mock:
            def _em_partial(request: httpx.Request) -> httpx.Response:
                pn = int(request.url.params.get("pn", "1"))
                if pn == 1:
                    return httpx.Response(200, json={"data": {"total": 500, "diff": [{"f12": "600519", "f14": "贵州茅台", "f2": 1500.0}]}})
                return httpx.Response(502, text="bad gateway")

            respx.get(re.compile(r"https://push2\.eastmoney\.com/api/qt/clist/get.*")).mock(side_effect=_em_partial)
            with pytest.raises(RuntimeError, match="不完整"):
                await EastMoneyDirectProvider().fetch_market_spot_snapshot()

        # I3 (Sina batch-2 failure must raise rather than silently dropping pages)
        with respx.mock:
            full_page = [{"symbol": f"sh{600000 + i:06d}", "name": f"股{i}", "trade": "10.0", "settlement": "10.0"} for i in range(100)]

            def _sina_partial(request: httpx.Request) -> httpx.Response:
                pn = int(request.url.params.get("page", "1"))
                if pn <= 8:
                    return httpx.Response(200, json=full_page)
                return httpx.Response(502, text="bad gateway")

            respx.get(re.compile(r"https://vip\.stock\.finance\.sina\.com\.cn/quotes_service/api/json_v2\.php/Market_Center\.getHQNodeData.*")).mock(
                side_effect=_sina_partial
            )
            with pytest.raises(RuntimeError):
                await SinaQuoteProvider().fetch_market_spot_snapshot()

        # I3 (SWR failure backoff) & I4 (fallback page clamping + quick_filter filtered_total)
        pairs = _make_pairs(20)
        prov = _CountingSpotProvider(pairs, delay=0.0)
        router = DataRouter({"eastmoney": prov}, sqlite)
        agg = MarketAggregator(router, warehouse, TradingCalendar())
        svc = StockListService(router, warehouse, agg, cache_ttl_seconds=30.0)
        await svc.query_page(page=1, page_size=10)
        assert prov.spot_calls == 1

        # Simulate expired cache + failing upstream -> should back off instead of re-fetching on every call
        prov._fail = True
        svc._monotonic_ts -= 40.0
        await svc._refresh_locked(force=False)
        assert svc._is_degraded is True
        # Immediately querying again should NOT schedule another background refresh while inside 10s backoff
        calls_before = prov.spot_calls
        await svc.query_page(page=1, page_size=10)
        await asyncio.sleep(0.02)
        assert prov.spot_calls == calls_before
        await svc.shutdown()

        # I4: Option A fallback clamps out-of-range page and adjusts filtered_total when quick_filter is active
        fail_router = DataRouter({"eastmoney": _CountingSpotProvider(pairs, fail=True, delay=0.0)}, sqlite)
        fail_agg = MarketAggregator(fail_router, warehouse, TradingCalendar())
        fail_svc = StockListService(fail_router, warehouse, fail_agg, cache_ttl_seconds=30.0)
        fb = await fail_svc.query_page(page=99, page_size=5, quick_filter="LIMIT_UP")
        assert fb["is_degraded"] is True
        assert fb["page"] == 1
        assert fb["filtered_total"] == len(fb["items"])
        await fail_svc.shutdown()

        # I5: MarketAggregator caches LIMIT_UP_POOL for 30s so repeated overview polls don't hammer EastMoney
        now = datetime.now(SHANGHAI_TZ)
        trade_day = TradingCalendar().market_data_day(now)
        lu_calls = 0

        async def _mock_fetch(cap, method, *args, **kwargs):
            nonlocal lu_calls
            if cap == Capability.REALTIME_QUOTE:
                return DataEnvelope(
                    data=[IndexQuote(code="000001.SH", name="上证", price=3500.0, pre_close=3500.0, change_pct=0.0, amount=8e11)],
                    provider_id="tencent",
                    fetched_at=now,
                )
            if cap == Capability.LIMIT_UP_POOL:
                lu_calls += 1
                return DataEnvelope(
                    data=LimitUpPoolSnapshot(
                        trade_date=trade_day, complete_pools={"SEALED"}, items=[
                            LimitUpItem(
                                ts_code="002261.SZ", name="拓维", trade_date=trade_day, date_basis="upstream",
                                price=30.0, change_pct=10.0, consecutive_days=4, status="SEALED",
                            ),
                        ],
                    ),
                    provider_id="eastmoney",
                    fetched_at=now,
                )
            raise RuntimeError("unexpected")

        ttl_agg = MarketAggregator(
            SimpleNamespace(fetch=_mock_fetch),
            warehouse,
            TradingCalendar(),
            stock_list_service=SimpleNamespace(get_cached_snapshot_quotes=lambda: ([{"change_pct": 1.0}] * 60, False)),
        )
        ov1 = await ttl_agg.get_market_overview()
        ov2 = await ttl_agg.get_market_overview()
        assert ov1.data.max_consecutive_boards == 4
        assert ov2.data.max_consecutive_boards == 4
        assert lu_calls == 1
    finally:
        warehouse.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_cold_start_perf_bulk_upsert_legacy_priority_migration_and_em_fast_fail(tmp_path) -> None:
    import re
    import time
    import httpx
    import respx
    from app.providers.eastmoney import EastMoneyDirectProvider
    from app.providers.registry import DEFAULT_CAPABILITY_PRIORITIES

    sqlite = SQLiteStore(tmp_path / "perf.db", tmp_path / "secret.key")
    await sqlite.init_db()
    warehouse = DuckDBWarehouse(tmp_path / "perf.duckdb")
    warehouse.init_schema()
    try:
        # 1. A saved STOCK_BASIC priority remains intact when a new source is registered.
        # while a user-customized list that already contains 'sina' must stay untouched.
        await sqlite.update_capability_priorities(Capability.STOCK_BASIC, ["eastmoney", "baostock", "tushare"])
        await sqlite.seed_default_priorities(DEFAULT_CAPABILITY_PRIORITIES)
        migrated = (await sqlite.get_capability_priorities())[Capability.STOCK_BASIC.value]
        assert migrated == ["eastmoney", "baostock", "tushare"]
        assert "eastmoney" in migrated

        await sqlite.update_capability_priorities(Capability.STOCK_BASIC, ["eastmoney", "sina", "baostock"])
        await sqlite.seed_default_priorities(DEFAULT_CAPABILITY_PRIORITIES)
        preserved = (await sqlite.get_capability_priorities())[Capability.STOCK_BASIC.value]
        assert preserved == ["eastmoney", "sina", "baostock"]

        # 2. Bulk upsert_stocks (1,500 rows with duplicate ts_code + conflict metadata preservation) must be fast (< 2.5s)
        seed_one = Stock(
            ts_code="000001.SZ",
            symbol="000001",
            name="平安银行",
            exchange="SZ",
            board="MAIN",
            industry="银行",
            concepts=["金融"],
            total_mv=2000e8,
        )
        await warehouse.upsert_stocks([seed_one])
        bulk = [
            Stock(
                ts_code=f"{i:06d}.SZ",
                symbol=f"{i:06d}",
                name=f"测试{i}",
                exchange="SZ",
                board="MAIN",
                industry="",
                concepts=[],
            )
            for i in range(1, 1501)
        ]
        bulk.append(bulk[0].model_copy(update={"name": "平安银行新"}))
        t0 = time.perf_counter()
        await warehouse.upsert_stocks(bulk)
        elapsed = time.perf_counter() - t0
        assert elapsed < 2.5, f"upsert_stocks(1500) too slow: {elapsed:.2f}s"
        assert await warehouse.count_stocks() == 1500
        kept = (await warehouse.query_stocks(search="000001", limit=1))[0]
        assert kept.name == "平安银行新"
        assert kept.industry == "银行"
        assert kept.concepts == ["金融"]
        assert kept.total_mv == pytest.approx(2000e8)

        # 3. EastMoney _fetch_clist_pages must abort early when pages fail instead of requesting all 60 pages
        with respx.mock:
            em_calls = 0

            def _em_fail_after_p1(request: httpx.Request) -> httpx.Response:
                nonlocal em_calls
                em_calls += 1
                pn = int(request.url.params.get("pn", "1"))
                if pn == 1:
                    return httpx.Response(200, json={"data": {"total": 6000, "diff": [{"f12": "600519", "f14": "贵州茅台"}]}})
                return httpx.Response(502, text="bad gateway")

            respx.get(re.compile(r"https://push2\.eastmoney\.com/api/qt/clist/get.*")).mock(side_effect=_em_fail_after_p1)
            with pytest.raises(RuntimeError):
                await EastMoneyDirectProvider().fetch_stock_basic()
            assert em_calls < 25, f"EastMoney did not abort early: made {em_calls} requests"
    finally:
        warehouse.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_hybrid_tiered_coverage_backfill_overlay_stale_timestamp_and_poller_ws(tmp_path: Path) -> None:
    from datetime import timedelta
    from app.market.poller import IntradayPoller
    from app.ws.hub import WebSocketHub

    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("secret-key"))
    await sqlite.init_db()
    warehouse = DuckDBWarehouse(tmp_path / "market.duckdb")
    warehouse.init_schema()

    try:
        # Seed 1,000 stocks across SH, SZ, BJ with circ_mv populated
        now = datetime(2026, 12, 12, 10, 15, 0, tzinfo=SHANGHAI_TZ)
        stocks: list[Stock] = []
        for i in range(1000):
            if i < 450:
                code, ex, board = f"{600000 + i:06d}.SH", "SH", "MAIN"
            elif i < 900:
                code, ex, board = f"{300000 + i:06d}.SZ", "SZ", "CHINEXT"
            else:
                code, ex, board = f"{920000 + (i - 900):06d}.BJ", "BJ", "BSE"
            stocks.append(
                Stock(
                    ts_code=code,
                    symbol=code.split(".")[0],
                    name=f"股{i:04d}",
                    exchange=ex,
                    board=board,
                    industry="科技",
                    circ_mv=10_000_000_000.0,  # 100亿流通市值
                    total_mv=12_000_000_000.0,
                )
            )
        await warehouse.upsert_stocks(stocks)

        # Primary returns 850 stocks (misses the last 150 including all 100 BJ stocks)
        class PartialPrimary(BaseDataProvider):
            provider_id = "tencent"
            display_name = "Tencent"
            capabilities = {Capability.REALTIME_QUOTE}

            def __init__(self) -> None:
                self.fail = False
                self.calls: list[list[str]] = []

            async def probe(self, capability: Capability) -> ProviderProbeResult:
                return ProviderProbeResult(capability=capability, ok=not self.fail, latency_ms=1)

            async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
                self.calls.append(list(ts_codes))
                if self.fail:
                    raise RuntimeError("429 rate limited")
                subset = ts_codes[:850] if len(ts_codes) >= 1000 else ts_codes
                return [
                    RealtimeQuote(
                        ts_code=c,
                        name=c,
                        trade_time=now,
                        price=20.0,
                        pre_close=19.5,
                        open=19.6,
                        high=20.2,
                        low=19.4,
                        change_pct=2.56,
                        volume=50000.0,
                        amount=100_000_000.0,
                        turnover_rate=1.25,
                        volume_ratio=1.8,
                    )
                    for c in subset
                ]

        # Backup (Sina-style) omits turnover_rate and volume_ratio
        class BackupSina(BaseDataProvider):
            provider_id = "sina"
            display_name = "Sina"
            capabilities = {Capability.REALTIME_QUOTE}

            def __init__(self) -> None:
                self.fail = False
                self.calls: list[list[str]] = []

            async def probe(self, capability: Capability) -> ProviderProbeResult:
                return ProviderProbeResult(capability=capability, ok=not self.fail, latency_ms=1)

            async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
                self.calls.append(list(ts_codes))
                if self.fail:
                    raise RuntimeError("sina down")
                return [
                    RealtimeQuote(
                        ts_code=c,
                        name=c,
                        trade_time=now,
                        price=25.0,
                        pre_close=24.0,
                        open=24.2,
                        high=25.3,
                        low=23.9,
                        change_pct=4.17,
                        volume=100000.0,
                        amount=250_000_000.0,  # 2.5亿 / 100亿 circ_mv => 2.50% estimated turnover
                        turnover_rate=None,
                        volume_ratio=None,
                    )
                    for c in ts_codes
                ]

        p_tc = PartialPrimary()
        p_sn = BackupSina()
        await sqlite.update_capability_priorities(Capability.REALTIME_QUOTE, ["tencent", "sina"])
        router = DataRouter({"tencent": p_tc, "sina": p_sn}, sqlite, cooldown_seconds=60)
        ws_hub = WebSocketHub()

        sent_messages: list[dict] = []

        class _FakeWS:
            async def accept(self) -> None:
                pass

            async def send_json(self, data: dict) -> None:
                sent_messages.append(data)

        cid = await ws_hub.connect(_FakeWS())
        await ws_hub.handle_message(cid, {"type": "subscribe", "channel": "market.stock_list"})
        await ws_hub.handle_message(cid, {"type": "subscribe", "channel": "market.quotes", "codes": ["600000.SH"]})
        sent_messages.clear()

        aggregator = MarketAggregator(router, warehouse, TradingCalendar())
        svc = StockListService(router, warehouse, aggregator, cache_ttl_seconds=10.0, ws_hub=ws_hub)

        # 1. Cold query triggers Tier 1 primary + targeted backfill ONLY for the 150 missing codes
        res = await svc.query_page(board="BSE", page=1, page_size=20)
        assert res["snapshot_source"] == "tencent+sina"
        assert res["coverage_pct"] == 100.0
        assert res["exchange_coverage"]["BJ"] == {"quoted": 100, "total": 100}
        assert len(p_sn.calls) == 1 and len(p_sn.calls[0]) == 150
        # Sina-backfilled BSE row should have turnover_rate estimated from amount / circ_mv = 2.50%
        assert res["items"][0]["turnover_rate"] == pytest.approx(2.5)
        # WS snapshot_updated event was broadcast
        assert any(m["channel"] == "market.stock_list" and m["type"] == "snapshot_updated" for m in sent_messages)

        # 2. Fast-tier quote overlay updates snapshot in place and preserves volume_ratio when backup omits it
        v_before = res["snapshot_version"]
        overlay_time = now + timedelta(seconds=3)
        updated_cnt = svc.apply_quote_overlay(
            [
                RealtimeQuote(
                    ts_code="600000.SH",
                    name="股0000",
                    trade_time=overlay_time,
                    price=21.5,
                    pre_close=19.5,
                    open=19.6,
                    high=21.6,
                    low=19.4,
                    change_pct=10.26,
                    volume=60000.0,
                    amount=150_000_000.0,
                    turnover_rate=None,
                    volume_ratio=None,
                )
            ]
        )
        assert updated_cnt == 1
        page_sh = await svc.query_page(search="600000", page=1, page_size=5)
        assert page_sh["snapshot_version"] == v_before + 1
        row_0 = page_sh["items"][0]
        assert row_0["price"] == 21.5
        assert row_0["turnover_rate"] == pytest.approx(1.5)  # 1.5亿 / 100亿 circ_mv
        assert row_0["volume_ratio"] == pytest.approx(1.8)  # preserved from prior Tencent snapshot

        # 3. Router cache fallback MUST preserve original cached fetched_at instead of stamping now()
        old_time = datetime(2026, 12, 12, 9, 45, 0, tzinfo=SHANGHAI_TZ)
        router._cache["quotes:full_market"].fetched_at = old_time
        p_tc.fail = True
        p_sn.fail = True
        svc._monotonic_ts = 0.0  # force expiry
        cached_res = await svc.query_page(page=1, page_size=5, force_refresh=True)
        assert cached_res["is_degraded"] is True
        assert cached_res["snapshot_source"].startswith("cache:")
        assert cached_res["cached_at"] == old_time.isoformat()

        # 4. IntradayPoller hybrid poll_once runs fast-tier quote_update + overlays StockListService
        p_tc.fail = False
        router._health.clear()
        sent_messages.clear()
        poller = IntradayPoller(
            aggregator,
            ws_hub,
            TradingCalendar(),
            quote_interval_seconds=3,
            full_snapshot_interval_seconds=10,
            stock_list=svc,
        )
        await poller.poll_once()
        if poller._snapshot_task is not None:
            await poller._snapshot_task
        assert any(m["channel"] == "market.quotes" and m["type"] == "quote_update" for m in sent_messages)
        await poller.stop()
        await svc.shutdown()
    finally:
        warehouse.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_bulk_callers_pass_explicit_per_attempt_timeout_above_4s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import timedelta
    import app.providers.router as router_mod
    from app.domain.models import StockCatalog, StockFinancialReport
    from app.market.sync_service import SyncService

    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("bulk-timeout-secret"))
    await sqlite.init_db()
    warehouse = DuckDBWarehouse(tmp_path / "market.duckdb")
    warehouse.init_schema()
    cal = TradingCalendar()

    try:
        # Shrink default timeouts to 0.05s to prove bulk callers do NOT silently get aborted by 4.0s/4.5s defaults
        monkeypatch.setitem(router_mod.DEFAULT_CAPABILITY_TIMEOUTS, Capability.REALTIME_QUOTE, 0.05)
        monkeypatch.setitem(router_mod.DEFAULT_CAPABILITY_TIMEOUTS, Capability.FINANCIAL_SUMMARY, 0.05)

        now = datetime.now(SHANGHAI_TZ)
        stocks: list[Stock] = []
        for i in range(1000):
            code = f"{600000 + i:06d}.SH"
            stocks.append(
                Stock(
                    ts_code=code,
                    symbol=code.split(".")[0],
                    name=f"股{i:04d}",
                    exchange="SH",
                    board="MAIN",
                    industry="科技",
                )
            )
        await warehouse.upsert_stocks(stocks)

        class _SlowBulkPrimary(BaseDataProvider):
            provider_id = "tencent"
            display_name = "Tencent"
            capabilities = {Capability.REALTIME_QUOTE, Capability.STOCK_BASIC, Capability.FINANCIAL_SUMMARY}

            async def probe(self, capability: Capability) -> ProviderProbeResult:
                return ProviderProbeResult(capability=capability, ok=True, latency_ms=1)

            async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
                await asyncio.sleep(0.10)  # > 0.05s default cap, < 18.0s/30.0s bulk budget
                subset = ts_codes[:850] if len(ts_codes) >= 1000 else ts_codes
                return [
                    RealtimeQuote(
                        ts_code=c, name=c, trade_time=now, price=20.0, pre_close=19.5,
                        open=19.6, high=20.2, low=19.4, change_pct=2.56, volume=50000.0, amount=1e8,
                    )
                    for c in subset
                ]

            async def fetch_stock_catalog(self) -> StockCatalog:
                # Primary omits SZ/BJ so sync_stock_basics triggers supplemental router.fetch
                return StockCatalog(stocks=stocks[:10], failed_partitions={})

            async def fetch_financial_history(self, ts_code: str) -> list[StockFinancialReport]:
                await asyncio.sleep(0.10)  # > 0.05s default cap, < 15.0s bulk budget
                return [
                    StockFinancialReport(
                        ts_code=ts_code,
                        report_period=cal.completed_session_day(now).isoformat(),
                        revenue=1e9,
                        net_profit=1e8,
                    )
                ]

        class _SlowBulkBackup(BaseDataProvider):
            provider_id = "sina"
            display_name = "Sina"
            capabilities = {Capability.REALTIME_QUOTE, Capability.STOCK_BASIC}

            async def probe(self, capability: Capability) -> ProviderProbeResult:
                return ProviderProbeResult(capability=capability, ok=True, latency_ms=1)

            async def fetch_realtime_quotes(self, ts_codes: list[str]) -> list[RealtimeQuote]:
                await asyncio.sleep(0.10)
                return [
                    RealtimeQuote(
                        ts_code=c, name=c, trade_time=now, price=21.0, pre_close=20.0,
                        open=20.1, high=21.2, low=20.0, change_pct=5.0, volume=50000.0, amount=1e8,
                    )
                    for c in ts_codes
                ]

            async def fetch_stock_catalog(self) -> StockCatalog:
                return StockCatalog(
                    stocks=[Stock(ts_code="000001.SZ", symbol="000001", name="平安银行", exchange="SZ", board="MAIN")],
                    failed_partitions={},
                )

        await sqlite.update_capability_priorities(Capability.REALTIME_QUOTE, ["tencent", "sina"])
        await sqlite.update_capability_priorities(Capability.STOCK_BASIC, ["tencent", "sina"])
        router = DataRouter({"tencent": _SlowBulkPrimary(), "sina": _SlowBulkBackup()}, sqlite)

        recorded_calls: list[tuple[Capability, str, float | None]] = []
        orig_fetch = router.fetch

        async def _spy_fetch(capability, method_name, *args, **kwargs):
            recorded_calls.append((capability, method_name, kwargs.get("per_attempt_timeout")))
            return await orig_fetch(capability, method_name, *args, **kwargs)

        monkeypatch.setattr(router, "fetch", _spy_fetch)

        agg = MarketAggregator(router, warehouse, cal)
        svc = StockListService(router, warehouse, agg, cache_ttl_seconds=10.0)
        try:
            page = await svc.query_page(page=1, page_size=10)
            assert page["is_degraded"] is False
            assert page["snapshot_source"] == "tencent+sina"

            rt_timeouts = [t for cap, _, t in recorded_calls if cap == Capability.REALTIME_QUOTE]
            assert len(rt_timeouts) == 2
            assert all(t is not None and t > 4.0 for t in rt_timeouts), f"Unexpected StockList timeouts: {rt_timeouts}"

            recorded_calls.clear()
            sync = SyncService(router, warehouse, sqlite, cal, backfill_interval_seconds=0.0)
            await sync.sync_stock_basics()
            sb_calls = [t for cap, _, t in recorded_calls if cap == Capability.STOCK_BASIC]
            assert len(sb_calls) == 2
            assert sb_calls[1] is not None and sb_calls[1] > 4.0

            recorded_calls.clear()
            end_dt = cal.completed_session_day(now)
            prev_dt = cal.previous_trading_day(end_dt)
            await sqlite.set_sync_state(
                "backfill_checkpoint",
                {
                    "start_date": (end_dt - timedelta(days=365 * 3 + 5)).isoformat(),
                    "end_date": prev_dt.isoformat(),
                    "completed_codes": ["600000.SH"],
                    "failed_codes": [],
                },
            )
            await sync.backfill_daily_bars(years=3, limit_codes=1)
            bf_rt = [t for cap, _, t in recorded_calls if cap == Capability.REALTIME_QUOTE]
            assert len(bf_rt) == 1 and bf_rt[0] is not None and bf_rt[0] > 4.0

            recorded_calls.clear()
            await sync.sync_fundamentals(years=1, limit_codes=1)
            fin_calls = [t for cap, _, t in recorded_calls if cap == Capability.FINANCIAL_SUMMARY]
            assert len(fin_calls) == 1 and fin_calls[0] is not None and fin_calls[0] > 4.0
        finally:
            await svc.shutdown()
            await router.aclose()
    finally:
        warehouse.close()
        await sqlite.close()

