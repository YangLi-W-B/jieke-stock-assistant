from __future__ import annotations

import asyncio
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Optional

import pytest

from app.core.calendar import TradingCalendar
from app.core.crypto import SecretBox
from app.domain.models import DailyBar, SectorQuote, Stock
from app.storage.duckdb_store import DuckDBWarehouse
from app.storage.sqlite import SQLiteStore
from app.timemachine.feature_cache import KlineFeatureCache
from app.timemachine.peer_resolver import (
    GENERIC_CONCEPT_BLOCKLIST,
    PeerResolver,
)


def _make_trading_days(start: date, count: int) -> list[date]:
    cal = TradingCalendar()
    days: list[date] = []
    cur = start
    while len(days) < count:
        if cal.is_trading_day(cur):
            days.append(cur)
        cur += timedelta(days=1)
    return days


def _make_bars(ts_code: str, days: list[date], base_price: float = 20.0) -> list[DailyBar]:
    bars: list[DailyBar] = []
    prev = base_price
    for idx, td in enumerate(days):
        close = round(base_price + idx * 0.25, 2)
        chg = round(((close / prev) - 1.0) * 100.0, 2) if idx > 0 else 0.0
        bars.append(
            DailyBar(
                ts_code=ts_code,
                trade_date=td,
                open=round(close * 0.99, 2),
                high=round(close * 1.01, 2),
                low=round(close * 0.985, 2),
                close=close,
                pre_close=prev,
                change_pct=chg,
                volume=120_000.0 + idx * 1_000.0,
                amount=round(close * (120_000.0 + idx * 1_000.0), 2),
                adj_factor=1.0,
            )
        )
        prev = close
    return bars


def _stock(ts_code: str, name: str, *, industry: str = "", concepts: list[str] | None = None) -> Stock:
    sym, ex = ts_code.split(".")
    board = "CHINEXT" if sym.startswith(("300", "301")) else ("STAR" if sym.startswith(("688", "689")) else "MAIN")
    return Stock(
        ts_code=ts_code,
        symbol=sym,
        name=name,
        exchange=ex,  # type: ignore[arg-type]
        board=board,  # type: ignore[arg-type]
        industry=industry,
        concepts=list(concepts or []),
    )


async def _seed_stocks_and_bars(
    wh: DuckDBWarehouse,
    stocks: list[Stock],
    bar_codes: list[str],
    days: list[date],
) -> None:
    await wh.upsert_stocks(stocks)
    all_bars: list[DailyBar] = []
    for idx, code in enumerate(bar_codes):
        all_bars.extend(_make_bars(code, days, base_price=15.0 + idx))
    if all_bars:
        await wh.upsert_daily_bars(all_bars)


@pytest.mark.asyncio
async def test_peer_resolver_concept_write_through_and_24h_ttl(tmp_path: Path) -> None:
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("sec"))
    await sqlite.init_db()
    cache = KlineFeatureCache(wh)

    try:
        days = _make_trading_days(date(2024, 1, 2), 30)
        target = "300308.SZ"
        peer_codes = [
            "300502.SZ",
            "300394.SZ",
            "002281.SZ",
            "688498.SH",
            "300570.SZ",
            "603083.SH",
        ]
        # Seed target + 5 peers locally (1 peer "603083.SH" intentionally absent from stocks table to test upsert_stocks)
        stocks = [_stock(target, "中际旭创", industry="")] + [
            _stock(c, f"Peer-{i}") for i, c in enumerate(peer_codes[:-1])
        ]
        await _seed_stocks_and_bars(wh, stocks, [target, *peer_codes], days)

        calls: list[tuple[str, str, str]] = []

        async def fake_upstream(ts_code: str, scope: str, sector_name: str) -> Optional[dict[str, Any]]:
            calls.append((ts_code, scope, sector_name))
            return {
                "industry": "通信设备",
                "concepts": ["融资融券", "深股通", "CPO概念", "国企改革"],
                "board_type": "CONCEPT",
                "board_name": "CPO概念",
                "peers": [
                    {"ts_code": c, "name": f"Peer-{i}", "concepts": ["CPO概念", "融资融券"]}
                    for i, c in enumerate(peer_codes)
                ],
            }

        resolver = PeerResolver(wh, sqlite, cache, upstream_fetcher=fake_upstream, ttl_seconds=86_400)

        # First call: fetches upstream once, strips generic tags, writes through to DuckDB, invalidates cache
        res1 = await resolver.resolve(target, "concept")
        assert len(calls) == 1
        assert res1.effective_scope == "concept"
        assert res1.resolved_concepts == ["CPO概念", "国企改革"]
        assert res1.peer_total == 7
        assert res1.peer_with_bars == 7
        assert res1.candidate_codes == {target, *peer_codes}

        # Verify DuckDB write-through and generic blocklist filtering
        target_row = await wh.get_stock(target)
        assert target_row is not None
        assert target_row.industry == "通信设备"
        assert "CPO概念" in target_row.concepts
        assert "国企改革" in target_row.concepts
        assert "融资融券" not in target_row.concepts
        assert "深股通" not in target_row.concepts

        unknown_peer_row = await wh.get_stock("603083.SH")
        assert unknown_peer_row is not None
        assert "CPO概念" in unknown_peer_row.concepts
        assert "融资融券" not in unknown_peer_row.concepts

        # Verify cache metadata was invalidated and refreshed with updated industry/concepts
        snap = await cache.get_snapshot()
        assert snap.series[target].industry == "通信设备"
        assert "CPO概念" in snap.series[target].concepts

        # Second call: hits local write-through + 24h TTL with 0 additional upstream calls
        res2 = await resolver.resolve(target, "concept")
        assert len(calls) == 1
        assert res2.effective_scope == "concept"
        assert res2.candidate_codes == {target, *peer_codes}

        # Also check TTL cooldown when upstream only gave <5 peers: second call within 24h must NOT retry upstream
        sparse_code = "000001.SZ"
        await _seed_stocks_and_bars(wh, [_stock(sparse_code, "平安银行")], [sparse_code], days)

        sparse_calls: list[str] = []

        async def sparse_upstream(ts_code: str, scope: str, sector_name: str) -> Optional[dict[str, Any]]:
            sparse_calls.append(f"{scope}:{ts_code}")
            return {
                "industry": "银行",
                "concepts": ["数字货币"],
                "board_type": "CONCEPT",
                "board_name": "数字货币",
                "peers": [{"ts_code": sparse_code, "name": "平安银行", "concepts": ["数字货币"]}],
            }

        resolver_sparse = PeerResolver(wh, sqlite, cache, upstream_fetcher=sparse_upstream, ttl_seconds=86_400)
        r_sparse_1 = await resolver_sparse.resolve(sparse_code, "concept")
        assert r_sparse_1.effective_scope == "all"
        count_after_first = len(sparse_calls)
        assert count_after_first >= 1

        r_sparse_2 = await resolver_sparse.resolve(sparse_code, "concept")
        assert r_sparse_2.effective_scope == "all"
        assert len(sparse_calls) == count_after_first
    finally:
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_peer_resolver_upstream_error_degrades_gracefully(tmp_path: Path) -> None:
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("sec"))
    await sqlite.init_db()
    cache = KlineFeatureCache(wh)

    try:
        days = _make_trading_days(date(2024, 1, 2), 30)
        # Group A: 6 stocks in industry "半导体" with local bars, no concepts
        semi_codes = ["688981.SH", "002371.SZ", "603986.SH", "688012.SH", "300782.SZ", "603501.SH"]
        # Group B: 2 stocks in industry "煤炭" with local bars, no concepts
        coal_codes = ["601088.SH", "601225.SH"]

        stocks = [_stock(c, f"Semi-{i}", industry="半导体") for i, c in enumerate(semi_codes)] + [
            _stock(c, f"Coal-{i}", industry="煤炭") for i, c in enumerate(coal_codes)
        ]
        await _seed_stocks_and_bars(wh, stocks, [*semi_codes, *coal_codes], days)

        async def failing_upstream(ts_code: str, scope: str, sector_name: str) -> Optional[dict[str, Any]]:
            raise RuntimeError("429")

        resolver = PeerResolver(wh, sqlite, cache, upstream_fetcher=failing_upstream, ttl_seconds=86_400)

        # Case 1: >=5 local industry peers -> falls back concept -> industry with informative scope_note
        res_semi = await resolver.resolve(semi_codes[0], "concept")
        assert res_semi.effective_scope == "industry"
        assert res_semi.candidate_codes == set(semi_codes)
        assert res_semi.peer_total == 6
        assert res_semi.peer_with_bars == 6
        assert "半导体" in res_semi.scope_note
        assert "6" in res_semi.scope_note

        # Case 2: <5 local industry peers -> falls back -> all, never raises
        res_coal = await resolver.resolve(coal_codes[0], "concept")
        assert res_coal.effective_scope == "all"
        assert res_coal.candidate_codes is None
        assert "煤炭" in res_coal.scope_note or "全市场" in res_coal.scope_note
    finally:
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_peer_resolver_watchlist_group_and_scopes_catalog(tmp_path: Path) -> None:
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("sec"))
    await sqlite.init_db()
    cache = KlineFeatureCache(wh)

    try:
        days = _make_trading_days(date(2024, 1, 2), 30)
        codes = ["300308.SZ", "300502.SZ", "002371.SZ"]
        stocks = [
            _stock("300308.SZ", "中际旭创", industry="通信设备", concepts=["CPO概念", "融资融券", "算力"]),
            _stock("300502.SZ", "新易盛", industry="通信设备", concepts=["CPO概念", "深股通"]),
            _stock("002371.SZ", "北方华创", industry="半导体", concepts=["光刻机"]),
        ]
        # Give bars to 300308.SZ and 300502.SZ; leave 002371.SZ without bars
        await _seed_stocks_and_bars(wh, stocks, ["300308.SZ", "300502.SZ"], days)

        # Hot concepts in sector_quotes
        await wh.upsert_sector_quotes(
            [
                SectorQuote(
                    sector_type="CONCEPT",
                    sector_code="BK001",
                    name="CPO概念",
                    trade_date=days[-1],
                    date_basis="upstream",
                    change_pct=5.6,
                    amount=1_000_000.0,
                ),
                SectorQuote(
                    sector_type="CONCEPT",
                    sector_code="BK002",
                    name="融资融券",
                    trade_date=days[-1],
                    date_basis="upstream",
                    change_pct=4.0,
                    amount=2_000_000.0,
                ),
                SectorQuote(
                    sector_type="CONCEPT",
                    sector_code="BK003",
                    name="算力",
                    trade_date=days[-1],
                    date_basis="upstream",
                    change_pct=3.2,
                    amount=800_000.0,
                ),
            ]
        )

        # Watchlist items in SQLite
        await sqlite.add_watchlist_item("300308.SZ", group_name="AI算力")
        await sqlite.add_watchlist_item("300502.SZ", group_name="AI算力")
        await sqlite.add_watchlist_item("002371.SZ", group_name="AI算力")  # no local bars
        await sqlite.add_watchlist_item("002371.SZ", group_name="半导体自选")

        upstream_called = False

        async def should_not_be_called(ts_code: str, scope: str, sector_name: str) -> Optional[dict[str, Any]]:
            nonlocal upstream_called
            upstream_called = True
            return None

        resolver = PeerResolver(wh, sqlite, cache, upstream_fetcher=should_not_be_called)

        wl_res = await resolver.resolve("300308.SZ", "watchlist_group", watchlist_group="AI算力")
        assert upstream_called is False
        assert wl_res.effective_scope == "watchlist_group"
        assert wl_res.candidate_codes == {"300308.SZ", "300502.SZ"}
        assert wl_res.peer_total == 3
        assert wl_res.peer_with_bars == 2

        # Empty / no-bar watchlist group falls back to "all"
        wl_empty = await resolver.resolve("300308.SZ", "watchlist_group", watchlist_group="半导体自选")
        assert wl_empty.effective_scope == "all"
        assert wl_empty.candidate_codes is None

        catalog = await resolver.list_scopes()
        assert catalog.industries == ["半导体", "通信设备"]
        assert catalog.concepts == ["CPO概念", "光刻机", "算力"]
        assert "融资融券" not in catalog.concepts
        assert "深股通" not in catalog.concepts
        assert catalog.hot_concepts == ["CPO概念", "算力"]
        assert "融资融券" not in catalog.hot_concepts
        assert catalog.watchlist_groups == ["AI算力", "半导体自选"]
        assert catalog.local_stock_count == 2
        assert catalog.local_bar_rows == 60
        assert catalog.max_trade_date == days[-1].isoformat()
        assert "国企改革" not in GENERIC_CONCEPT_BLOCKLIST
        assert set(codes[:2]).issubset({"300308.SZ", "300502.SZ"})
    finally:
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_peer_resolver_single_flight_and_self_all_scopes(tmp_path: Path) -> None:
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("sec"))
    await sqlite.init_db()
    cache = KlineFeatureCache(wh)

    try:
        days = _make_trading_days(date(2024, 1, 2), 30)
        target = "300308.SZ"
        peers = ["300502.SZ", "300394.SZ", "002281.SZ", "688498.SH", "300570.SZ"]
        await _seed_stocks_and_bars(
            wh,
            [_stock(target, "中际旭创"), *[_stock(c, c) for c in peers]],
            [target, *peers],
            days,
        )

        call_count = 0

        async def slow_upstream(ts_code: str, scope: str, sector_name: str) -> Optional[dict[str, Any]]:
            nonlocal call_count
            call_count += 1
            await asyncio.sleep(0.05)
            return {
                "industry": "通信设备",
                "concepts": ["光模块"],
                "board_type": "CONCEPT",
                "board_name": "光模块",
                "peers": [{"ts_code": c, "name": c, "concepts": ["光模块"]} for c in peers],
            }

        resolver = PeerResolver(wh, sqlite, cache, upstream_fetcher=slow_upstream)
        r1, r2, r3 = await asyncio.gather(
            resolver.resolve(target, "concept"),
            resolver.resolve(target, "concept"),
            resolver.resolve(target, "concept"),
        )
        assert call_count == 1
        assert r1.effective_scope == "concept"
        assert r2.effective_scope == "concept"
        assert r3.effective_scope == "concept"
        assert r1.candidate_codes == {target, *peers}

        r_self = await resolver.resolve(target, "self")
        assert r_self.effective_scope == "self"
        assert r_self.candidate_codes == {target}
        assert r_self.peer_total == 1
        assert r_self.peer_with_bars == 1

        r_all = await resolver.resolve(target, "all")
        assert r_all.effective_scope == "all"
        assert r_all.candidate_codes is None
        assert r_all.peer_total == 6
        assert r_all.peer_with_bars == 6
    finally:
        wh.close()
        await sqlite.close()


@pytest.mark.asyncio
async def test_peer_resolver_explicit_sector_name_does_not_mutate_target_stock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    sqlite = SQLiteStore(tmp_path / "app.db", SecretBox("sec"))
    await sqlite.init_db()
    cache = KlineFeatureCache(wh)

    try:
        days = _make_trading_days(date(2024, 1, 2), 30)
        target = "600519.SH"
        semi_peers = ["688981.SH", "002371.SZ", "603986.SH", "688012.SH", "300782.SZ"]
        cpo_peers = ["300308.SZ", "300502.SZ", "300394.SZ", "002281.SZ", "688498.SH"]

        stocks = [
            _stock(target, "贵州茅台", industry="白酒", concepts=["高端消费"]),
            *[_stock(c, f"Semi-{i}") for i, c in enumerate(semi_peers)],
            *[_stock(c, f"CPO-{i}") for i, c in enumerate(cpo_peers)],
        ]
        await _seed_stocks_and_bars(wh, stocks, [target, *semi_peers, *cpo_peers], days)

        # 1) Verify default_upstream_fetcher itself does not stamp explicit sector_name onto target
        from app.timemachine import peer_resolver as pr_mod

        async def fake_cons(board_type: str, board_name: str) -> list[dict[str, Any]]:
            if board_type == "INDUSTRY" and board_name == "半导体":
                return [{"ts_code": c, "name": c, "industry": "半导体"} for c in semi_peers]
            if board_type == "CONCEPT" and board_name == "CPO概念":
                return [{"ts_code": c, "name": c, "concepts": ["CPO概念"]} for c in cpo_peers]
            return []

        monkeypatch.setattr(pr_mod, "_fetch_board_constituents_em", fake_cons)

        def_ind = await pr_mod.default_upstream_fetcher(target, "industry", "半导体")
        assert def_ind is not None
        assert def_ind["industry"] == ""
        assert def_ind["concepts"] == []
        assert def_ind["board_name"] == "半导体"

        def_con = await pr_mod.default_upstream_fetcher(target, "concept", "CPO概念")
        assert def_con is not None
        assert def_con["industry"] == ""
        assert def_con["concepts"] == []
        assert def_con["board_name"] == "CPO概念"

        # 2) Verify PeerResolver write-through even if a custom upstream returns industry/concepts
        async def custom_upstream(ts_code: str, scope: str, sector_name: str) -> Optional[dict[str, Any]]:
            if scope == "industry":
                return {
                    "industry": sector_name,
                    "concepts": [],
                    "board_type": "INDUSTRY",
                    "board_name": sector_name,
                    "peers": [{"ts_code": c, "name": c, "industry": sector_name} for c in semi_peers],
                }
            return {
                "industry": "",
                "concepts": [sector_name],
                "board_type": "CONCEPT",
                "board_name": sector_name,
                "peers": [{"ts_code": c, "name": c, "concepts": [sector_name]} for c in cpo_peers],
            }

        resolver = PeerResolver(wh, sqlite, cache, upstream_fetcher=custom_upstream)

        res_ind = await resolver.resolve(target, "industry", sector_name="半导体")
        assert res_ind.effective_scope == "industry"
        assert res_ind.candidate_codes == set(semi_peers)

        res_con = await resolver.resolve(target, "concept", sector_name="CPO概念")
        assert res_con.effective_scope == "concept"
        assert res_con.candidate_codes == set(cpo_peers)

        # Target stock's own industry and concepts in DuckDB must remain intact
        target_row = await wh.get_stock(target)
        assert target_row is not None
        assert target_row.industry == "白酒"
        assert target_row.concepts == ["高端消费"]

        # Peers in the explicit boards were still persisted cleanly
        semi_row = await wh.get_stock(semi_peers[0])
        assert semi_row is not None
        assert semi_row.industry == "半导体"
        cpo_row = await wh.get_stock(cpo_peers[0])
        assert cpo_row is not None
        assert "CPO概念" in cpo_row.concepts
    finally:
        wh.close()
        await sqlite.close()
