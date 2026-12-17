from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.domain.models import (
    DailyBar,
    DragonTigerRecord,
    NewsItem,
    QuarterlyFinancial,
    SectorQuote,
    Stock,
    StockFinancialReport,
)
from app.storage.duckdb_store import DuckDBWarehouse
from app.timemachine.analog_engine import AnalogEngine
from app.timemachine.feature_cache import KlineFeatureCache
from app.timemachine.models import AnalogSearchRequest


def _make_trading_days(start: date, count: int) -> list[date]:
    cal = TradingCalendar()
    days: list[date] = []
    cur = start
    while len(days) < count:
        if cal.is_trading_day(cur):
            days.append(cur)
        cur += timedelta(days=1)
    return days


def _build_bars_from_closes(
    ts_code: str,
    dates: list[date],
    closes: list[float],
    volumes: list[float],
    adj_factors: list[float] | None = None,
) -> list[DailyBar]:
    bars: list[DailyBar] = []
    prev_close = closes[0]
    for idx, (td, c, v) in enumerate(zip(dates, closes, volumes, strict=True)):
        chg = ((c / prev_close) - 1.0) * 100.0 if idx > 0 and prev_close > 0 else 0.0
        af = adj_factors[idx] if adj_factors is not None else 1.0
        bars.append(
            DailyBar(
                ts_code=ts_code,
                trade_date=td,
                open=round(c * 0.995, 4),
                high=round(c * 1.01, 4),
                low=round(c * 0.99, 4),
                close=round(c, 4),
                pre_close=round(prev_close, 4),
                change_pct=round(chg, 3),
                volume=float(v),
                amount=round(c * v, 2),
                adj_factor=af,
            )
        )
        prev_close = c
    return bars


@pytest.mark.asyncio
async def test_feature_cache_excludes_indices_and_invalidates_on_bar_insert(tmp_path: Path) -> None:
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    try:
        await wh.upsert_stocks(
            [
                Stock(
                    ts_code="300308.SZ",
                    symbol="300308",
                    name="中际旭创",
                    exchange="SZ",
                    board="CHINEXT",
                    industry="通信设备",
                    concepts=["CPO概念", "算力"],
                ),
                Stock(
                    ts_code="000002.SZ",
                    symbol="000002",
                    name="万科A",
                    exchange="SZ",
                    board="MAIN",
                    industry="房地产",
                ),
            ]
        )
        days = _make_trading_days(date(2024, 1, 2), 30)
        # First 15 days have adj_factor=0.5 (pre-split 20.0 -> qfq 10.0), last 15 days adj_factor=1.0
        closes_300308 = [20.0 + i * 0.2 for i in range(15)] + [12.0 + i * 0.3 for i in range(15)]
        adj_300308 = [0.5] * 15 + [1.0] * 15
        vols_300308 = [100_000.0 + i * 1_000.0 for i in range(30)]
        bars_300308 = _build_bars_from_closes(
            "300308.SZ", days, closes_300308, vols_300308, adj_factors=adj_300308
        )
        # Short stock with < 25 bars must be excluded from cache
        bars_short = _build_bars_from_closes(
            "000002.SZ", days[:20], [10.0 + i * 0.1 for i in range(20)], [50_000.0] * 20
        )
        await wh.upsert_daily_bars(bars_300308 + bars_short)

        # Insert index 000001.SH directly into daily_bars (NOT in stocks table)
        cur = wh._conn.cursor()
        try:
            for d in days:
                cur.execute(
                    "INSERT INTO daily_bars VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    ("000001.SH", d, 3000.0, 3020.0, 2990.0, 3010.0, 3000.0, 0.33, 1e8, 3e11, 1.0, 1.0),
                )
        finally:
            cur.close()

        cache = KlineFeatureCache(wh)
        snap1 = await cache.get_snapshot()

        assert "300308.SZ" in snap1.series
        assert "000001.SH" not in snap1.series
        assert "000002.SZ" not in snap1.series

        s = snap1.series["300308.SZ"]
        assert len(s.dates) == 30
        assert s.close.dtype == np.float32
        assert s.ma20_bias.dtype == np.float32
        assert s.close.flags["C_CONTIGUOUS"]
        # QFQ scaling: day 0 raw close=20.0 * (0.5 / 1.0) = 10.0
        assert float(s.close[0]) == pytest.approx(10.0, rel=1e-4)
        assert float(s.ma20_bias[0]) == pytest.approx(0.0, abs=1e-5)

        # Second read without DB change returns the exact cached snapshot
        snap2 = await cache.get_snapshot()
        assert snap2 is snap1

        # Insert 1 new bar for 300308.SZ -> watermark changes -> cache rebuilds
        next_day = _make_trading_days(days[-1] + timedelta(days=1), 1)[0]
        await wh.upsert_daily_bars(
            [
                DailyBar(
                    ts_code="300308.SZ",
                    trade_date=next_day,
                    open=16.5,
                    high=17.0,
                    low=16.4,
                    close=16.8,
                    pre_close=16.2,
                    change_pct=3.7,
                    volume=250_000.0,
                    amount=4_200_000.0,
                    adj_factor=1.0,
                )
            ]
        )
        snap3 = await cache.get_snapshot()
        assert snap3 is not snap1
        assert len(snap3.series["300308.SZ"].dates) == 31
        assert snap3.watermark[0] != snap1.watermark[0]
        assert snap3.watermark[1] == next_day
    finally:
        wh.close()


@pytest.mark.asyncio
async def test_analog_engine_ranking_volume_scale_nms_and_cutoff(tmp_path: Path) -> None:
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    try:
        await wh.upsert_stocks(
            [
                Stock(
                    ts_code="300308.SZ",
                    symbol="300308",
                    name="目标股",
                    exchange="SZ",
                    board="CHINEXT",
                    industry="光模块",
                ),
                Stock(
                    ts_code="002371.SZ",
                    symbol="002371",
                    name="历史真分身",
                    exchange="SZ",
                    board="MAIN",
                    industry="半导体",
                ),
                Stock(
                    ts_code="600000.SH",
                    symbol="600000",
                    name="缩量假分身",
                    exchange="SH",
                    board="MAIN",
                    industry="银行",
                ),
                Stock(
                    ts_code="300502.SZ",
                    symbol="300502",
                    name="未来穿越分身",
                    exchange="SZ",
                    board="CHINEXT",
                    industry="光模块",
                ),
            ]
        )

        # Build 220 trading days spanning early 2024 through late 2024
        days = _make_trading_days(date(2024, 1, 2), 220)

        # VCP 20-day breakout shape: slight shakeout then +18% breakout with 3x volume on last 3 days
        vcp_factors = [
            1.00, 0.99, 0.985, 0.99, 1.00,
            1.01, 1.005, 1.00, 1.01, 1.015,
            1.02, 1.025, 1.03, 1.04, 1.05,
            1.06, 1.08, 1.11, 1.145, 1.18,
        ]
        vcp_vols = [1000.0] * 17 + [3000.0, 3200.0, 3500.0]

        # 1. Target stock (300308.SZ): 60 days ending at day index 180, with the last 20 days being VCP breakout
        target_dates = days[120:185]  # 65 bars; query at index 60 (days[180])
        target_closes = [20.0 * (0.998 + 0.0005 * (i % 5)) for i in range(41)] + [
            20.0 * f for f in vcp_factors
        ] + [23.8, 24.0, 24.1, 24.3]
        target_vols = [1000.0] * 41 + vcp_vols + [1800.0] * 4
        query_end_date = target_dates[60]  # days[180]

        # 2. Exact twin stock (002371.SZ):
        #    Place TWO separate identical VCP breakouts >= 30 days apart (day idx 25..44 and day idx 85..104)
        #    so NMS picks both with gap >= 20, while adjacent windows inside each rally are suppressed!
        twin_dates = days[:150]
        twin_closes = [10.0] * 150
        twin_vols = [800.0] * 150
        # Twin window #1 ends at index 44 (days[44]), forward +10d at days[54] <= cutoff
        for k, f in enumerate(vcp_factors):
            twin_closes[25 + k] = 10.0 * (f * 0.992 + 0.008)  # ~+17.8%
            twin_vols[25 + k] = vcp_vols[k]
        # Known forward trajectory after index 44: steady climb (+6% at 5d, +12% at 10d, +18% at 20d)
        c0_1 = twin_closes[44]
        for t in range(1, 21):
            twin_closes[44 + t] = c0_1 * (1.0 + 0.012 * t if t <= 10 else 1.12 + 0.006 * (t - 10))
            twin_vols[44 + t] = 1500.0

        # Twin window #2 ends at index 104 (days[104]), forward +10d at days[114] <= cutoff
        for k, f in enumerate(vcp_factors):
            twin_closes[85 + k] = 12.0 * (f * 0.99 + 0.01)
            twin_vols[85 + k] = vcp_vols[k]
        c0_2 = twin_closes[104]
        for t in range(1, 21):
            twin_closes[104 + t] = c0_2 * (1.0 - 0.005 * t)  # -5% at 10d, -10% at 20d
            twin_vols[104 + t] = 1100.0

        # 3. Fake twin stock (600000.SH): same normalized log-price shape scaled down to +1.5% and declining volume
        fake_dates = days[:60]
        fake_closes = [30.0] * 60
        fake_vols = [2000.0] * 60
        for k, f in enumerate(vcp_factors):
            # Scale log-return by ~1/12 -> +1.4% total return
            scaled_f = math.exp(math.log(f) / 12.0)
            fake_closes[25 + k] = 30.0 * scaled_f
            fake_vols[25 + k] = 2000.0 if k < 17 else 500.0 - 100.0 * (k - 17)
        for t in range(45, 60):
            fake_closes[t] = fake_closes[44]
            fake_vols[t] = 300.0

        # 4. Post-cutoff exact twin (300502.SZ):
        #    Earliest possible 20-day window ends at days[174] (6 days BEFORE cutoff=days[180]),
        #    so its 10d forward verification ends at days[184] > cutoff_date -> ALL windows MUST be excluded!
        post_dates = days[155:215]
        post_closes = [15.0] * len(post_dates)
        post_vols = [1000.0] * len(post_dates)
        # Exact twin window ends at post_dates[20] == days[175]; forward +10d == days[185] > days[180]
        for k, f in enumerate(vcp_factors):
            post_closes[1 + k] = 15.0 * f
            post_vols[1 + k] = vcp_vols[k]

        await wh.upsert_daily_bars(
            _build_bars_from_closes("300308.SZ", target_dates, target_closes, target_vols)
            + _build_bars_from_closes("002371.SZ", twin_dates, twin_closes, twin_vols)
            + _build_bars_from_closes("600000.SH", fake_dates, fake_closes, fake_vols)
            + _build_bars_from_closes("300502.SZ", post_dates, post_closes, post_vols)
        )

        cache = KlineFeatureCache(wh)
        engine = AnalogEngine(wh, cache)
        req = AnalogSearchRequest(
            ts_code="300308.SZ",
            end_date=query_end_date.isoformat(),
            window_size=20,
            scope="all",
            horizon=10,
            top_k=10,
        )
        resp = await engine.search(req, cutoff_date=query_end_date, effective_scope="all")

        assert resp.ts_code == "300308.SZ"
        assert resp.end_date == query_end_date.isoformat()
        assert len(resp.query_bars) == 60
        assert resp.match_window_start_idx == len(resp.query_bars) - 20
        assert resp.scanned_stocks == 4
        assert resp.scanned_windows > 0
        assert len(resp.cases) >= 3

        # Exact twin ranks #1 and strictly beats every window on the fake twin
        assert resp.cases[0].ts_code == "002371.SZ"
        assert resp.cases[0].end_date in {twin_dates[44].isoformat(), twin_dates[104].isoformat()}
        fake_cases = [c for c in resp.cases if c.ts_code == "600000.SH"]
        assert fake_cases
        assert resp.cases[0].similarity > max(c.similarity for c in fake_cases)

        # Post-cutoff twin whose forward verification crosses cutoff_date is strictly excluded
        assert all(c.ts_code != "300502.SZ" for c in resp.cases)
        assert all(c.forward_end_date <= query_end_date.isoformat() for c in resp.cases)

        # Without cutoff_date, the 300502.SZ exact twin IS discovered
        resp_unrestricted = await engine.search(req, cutoff_date=None, effective_scope="all")
        assert any(
            c.ts_code == "300502.SZ" and c.end_date == post_dates[20].isoformat()
            for c in resp_unrestricted.cases
        )

        # Self-overlap check: any self-match must be >= W trading days from query_end_date
        for c in resp.cases:
            if c.ts_code == "300308.SZ":
                q_idx = target_dates.index(query_end_date)
                c_idx = target_dates.index(date.fromisoformat(c.end_date))
                assert abs(c_idx - q_idx) >= 20

        # Per-stock NMS check: any two cases from same ts_code must have gap >= W trading days
        by_code: dict[str, list[int]] = {}
        snap = await cache.get_snapshot()
        for c in resp.cases:
            c_idx = snap.series[c.ts_code].dates.index(date.fromisoformat(c.end_date))
            by_code.setdefault(c.ts_code, []).append(c_idx)
        for idxs in by_code.values():
            idxs_sorted = sorted(idxs)
            for a, b in zip(idxs_sorted, idxs_sorted[1:]):
                assert b - a >= 20

        # Fan bounds check
        assert resp.fan.steps == list(range(0, 11))
        for t in range(11):
            assert resp.fan.min_vals[t] <= resp.fan.p25[t] <= resp.fan.p50[t] <= resp.fan.p75[t] <= resp.fan.max_vals[t]

        # Horizon stats ground truth check for "5", "10", "20"
        assert set(resp.horizon_stats.keys()) == {"5", "10", "20"}
        s10 = resp.horizon_stats["10"]
        rets_10 = [c.return_10d for c in resp.cases if c.return_10d is not None]
        assert s10.sample_count == len(rets_10)
        assert s10.win_rate == pytest.approx(
            round(sum(1 for r in rets_10 if r > 0) / len(rets_10) * 100.0, 1)
        )
        assert s10.median_return == pytest.approx(round(float(np.median(rets_10)), 2))
        assert s10.mean_return == pytest.approx(round(float(np.mean(rets_10)), 2))
    finally:
        wh.close()


@pytest.mark.asyncio
async def test_analog_engine_skips_suspended_flatline_windows(tmp_path: Path) -> None:
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    try:
        await wh.upsert_stocks(
            [
                Stock(ts_code="300308.SZ", symbol="300308", name="正常股", exchange="SZ", board="CHINEXT"),
                Stock(ts_code="000001.SZ", symbol="000001", name="停牌股", exchange="SZ", board="MAIN"),
            ]
        )
        days = _make_trading_days(date(2024, 1, 2), 60)
        closes = [10.0 + i * 0.1 for i in range(60)]
        vols_ok = [100_000.0 + i * 500.0 for i in range(60)]
        # >30% zero-volume days across every possible 20-day window (every 2nd day is 0 volume -> 50% zero-vol)
        vols_suspended = [0.0 if i % 2 == 0 else 100_000.0 for i in range(60)]

        await wh.upsert_daily_bars(
            _build_bars_from_closes("300308.SZ", days, closes, vols_ok)
            + _build_bars_from_closes("000001.SZ", days, closes, vols_suspended)
        )

        cache = KlineFeatureCache(wh)
        engine = AnalogEngine(wh, cache)
        resp = await engine.search(
            AnalogSearchRequest(ts_code="300308.SZ", window_size=20, scope="all", horizon=5, top_k=10),
            effective_scope="all",
        )
        assert all(c.ts_code != "000001.SZ" for c in resp.cases)
    finally:
        wh.close()


@pytest.mark.asyncio
async def test_duckdb_timemachine_helpers_breadth_sector_and_financial_cutoff(tmp_path: Path) -> None:
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    try:
        d1 = date(2024, 4, 15)
        await wh.upsert_stocks(
            [
                Stock(
                    ts_code="300308.SZ",
                    symbol="300308",
                    name="中际旭创",
                    exchange="SZ",
                    board="CHINEXT",
                    industry="通信设备",
                    concepts=["AI", "CPO概念"],
                ),
                Stock(
                    ts_code="300502.SZ",
                    symbol="300502",
                    name="新易盛",
                    exchange="SZ",
                    board="CHINEXT",
                    industry="通信设备",
                    concepts=["AIPC", "CPO概念"],
                ),
                Stock(
                    ts_code="600519.SH",
                    symbol="600519",
                    name="贵州茅台",
                    exchange="SH",
                    board="MAIN",
                    industry="白酒",
                    concepts=["核心资产"],
                ),
            ]
        )
        await wh.upsert_daily_bars(
            [
                DailyBar(ts_code="300308.SZ", trade_date=d1, open=100, high=110, low=99, close=110, pre_close=100, change_pct=10.0, volume=1000, adj_factor=1.0),
                DailyBar(ts_code="300502.SZ", trade_date=d1, open=50, high=51, low=45, close=45, pre_close=50, change_pct=-10.0, volume=1000, adj_factor=1.0),
                DailyBar(ts_code="600519.SH", trade_date=d1, open=1600, high=1610, low=1590, close=1600, pre_close=1600, change_pct=0.0, volume=1000, adj_factor=1.0),
            ]
        )
        # Index bar on same day should NOT count in stock breadth
        cur = wh._conn.cursor()
        try:
            cur.execute(
                "INSERT INTO daily_bars VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("000001.SH", d1, 3000.0, 3050.0, 2990.0, 3040.0, 3000.0, 1.33, 1e8, 3e11, 1.0, 1.0),
            )
        finally:
            cur.close()

        breadth = await wh.get_market_day_breadth(d1)
        assert breadth["sample_stocks"] == 3
        assert breadth["up_count"] == 1
        assert breadth["down_count"] == 1
        assert breadth["flat_count"] == 1
        assert breadth["limit_up_est"] == 1
        assert breadth["limit_down_est"] == 1
        assert breadth["median_change_pct"] == pytest.approx(0.0)
        assert breadth["low_coverage_note"] != ""

        industries, concepts = await wh.list_distinct_industries_and_concepts()
        assert industries == ["通信设备", "白酒"] or set(industries) == {"通信设备", "白酒"}
        assert set(concepts) == {"AI", "AIPC", "CPO概念", "核心资产"}

        # Exact concept matching: "AI" must NOT match "AIPC"
        assert await wh.get_stock_codes_by_sector(concept="AI") == ["300308.SZ"]
        assert set(await wh.get_stock_codes_by_sector(concept="CPO概念")) == {"300308.SZ", "300502.SZ"}
        assert set(await wh.get_stock_codes_by_sector(industry="通信设备")) == {"300308.SZ", "300502.SZ"}

        await wh.upsert_sector_quotes(
            [
                SectorQuote(
                    sector_code="BK001",
                    name="CPO概念",
                    sector_type="CONCEPT",
                    trade_date=d1,
                    date_basis="upstream",
                    change_pct=5.2,
                ),
                SectorQuote(
                    sector_code="BK002",
                    name="白酒概念",
                    sector_type="INDUSTRY",
                    trade_date=d1,
                    date_basis="upstream",
                    change_pct=1.1,
                ),
            ],
            source="test",
        )
        hot_concepts = await wh.list_hot_concept_names()
        assert hot_concepts == ["CPO概念"]

        # News & LHB range queries
        await wh.upsert_news(
            [
                NewsItem(
                    news_id="n1",
                    news_type="NOTICE",
                    source="巨潮",
                    published_at=datetime(2024, 4, 14, 18, 0, tzinfo=SHANGHAI_TZ),
                    title="历史公告",
                    related_codes=["300308.SZ"],
                ),
                NewsItem(
                    news_id="n2",
                    news_type="NOTICE",
                    source="巨潮",
                    published_at=datetime(2024, 4, 16, 18, 0, tzinfo=SHANGHAI_TZ),
                    title="未来公告",
                    related_codes=["300308.SZ"],
                ),
            ]
        )
        news_hits = await wh.query_news_in_range(
            datetime(2024, 4, 1, 0, 0, tzinfo=SHANGHAI_TZ),
            datetime(2024, 4, 15, 23, 59, tzinfo=SHANGHAI_TZ),
            ts_code="300308.SZ",
        )
        assert [n.news_id for n in news_hits] == ["n1"]

        await wh.upsert_dragon_tiger(
            [
                DragonTigerRecord(ts_code="300308.SZ", trade_date=date(2024, 4, 15), name="中际旭创", close=110.0, reason="涨幅偏离", net_buy=1e8),
                DragonTigerRecord(ts_code="300308.SZ", trade_date=date(2024, 4, 16), name="中际旭创", close=115.0, reason="未来龙虎榜", net_buy=2e8),
            ]
        )
        lhb_hits = await wh.query_lhb_in_range("300308.SZ", date(2024, 4, 1), date(2024, 4, 15))
        assert len(lhb_hits) == 1 and lhb_hits[0]["trade_date"] == "2024-04-15"

        # Financial reports anti-lookahead lag buffer
        await wh.upsert_financial_reports(
            [
                StockFinancialReport(
                    ts_code="300308.SZ",
                    report_period="2023-12-31",  # +120d -> 2024-04-29 (leap year)
                    announcement_date=None,
                    revenue=100.0,
                    net_profit=20.0,
                    quarters=[
                        QuarterlyFinancial(period="2023Q3", revenue=70.0, net_profit=14.0),  # +31d -> 2023-10-31
                    ],
                ),
                StockFinancialReport(
                    ts_code="300308.SZ",
                    report_period="2024Q1",  # +30d -> 2024-04-30
                    announcement_date=None,
                    revenue=40.0,
                    net_profit=8.0,
                ),
            ]
        )
        # On 2024-04-15: neither 2024Q1 (until 04-30) nor 2023-12-31 (until 04-29) is disclosed -> falls back to 2023Q3!
        fin_apr15 = await wh.query_latest_financial_before("300308.SZ", date(2024, 4, 15))
        assert fin_apr15 is not None
        assert fin_apr15["report_period"] == "2023Q3"

        # On 2024-04-29: 2023-12-31 (+120d = 2024-04-29) becomes disclosed, 2024Q1 (+30d = 2024-04-30) still hidden
        fin_apr29 = await wh.query_latest_financial_before("300308.SZ", date(2024, 4, 29))
        assert fin_apr29 is not None
        assert fin_apr29["report_period"] == "2023-12-31"

        # On 2024-04-30: 2024Q1 (+30d = 2024-04-30) becomes disclosed
        fin_apr30 = await wh.query_latest_financial_before("300308.SZ", date(2024, 4, 30))
        assert fin_apr30 is not None
        assert fin_apr30["report_period"] == "2024Q1"
    finally:
        wh.close()


@pytest.mark.asyncio
async def test_analog_engine_empty_candidates_nan_prices_and_multibatch(tmp_path: Path) -> None:
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    try:
        days = _make_trading_days(date(2024, 1, 2), 40)
        stocks = [
            Stock(
                ts_code=f"{600000 + i:06d}.SH",
                symbol=f"{600000 + i:06d}",
                name=f"样本{i}",
                exchange="SH",
                board="MAIN",
                industry="电子",
            )
            for i in range(260)
        ]
        await wh.upsert_stocks(stocks)

        bars: list[DailyBar] = []
        for i in range(260):
            code = f"{600000 + i:06d}.SH"
            closes = [10.0 + (k * 0.12 if i == 259 else k * 0.03) for k in range(40)]
            if i == 0:
                # Query stock matches stock #259 across the 256-stock batch boundary
                closes = [20.0 + k * 0.24 for k in range(40)]
            vols = [1000.0 + k * 50.0 for k in range(40)]
            bars.extend(_build_bars_from_closes(code, days, closes, vols))
        await wh.upsert_daily_bars(bars)

        # Corrupt one middle bar of stock #1 with non-positive close; only windows touching it are skipped
        cur = wh._conn.cursor()
        try:
            cur.execute(
                "UPDATE daily_bars SET close = 0.0 WHERE ts_code = '600001.SH' AND trade_date = ?",
                [days[15]],
            )
        finally:
            cur.close()

        # Verify breadth with >= 50 stocks produces empty low_coverage_note
        breadth_full = await wh.get_market_day_breadth(days[10])
        assert breadth_full["sample_stocks"] == 260
        assert breadth_full["low_coverage_note"] == ""

        cache = KlineFeatureCache(wh)
        engine = AnalogEngine(wh, cache)

        # Empty candidate_codes returns empty cases + zeroed fan without crashing
        empty_resp = await engine.search(
            AnalogSearchRequest(ts_code="600000.SH", window_size=15, horizon=5, top_k=10),
            candidate_codes=set(),
            effective_scope="concept",
        )
        assert empty_resp.scanned_stocks == 0
        assert empty_resp.scanned_windows == 0
        assert empty_resp.cases == []
        assert empty_resp.fan.steps == [0, 1, 2, 3, 4, 5]
        assert empty_resp.fan.p50 == [0.0] * 6
        assert empty_resp.horizon_stats["5"].sample_count == 0
        assert empty_resp.horizon_stats["5"].profit_loss_ratio is None

        # Multi-batch (>256 stocks) finds stock #259 in the second batch
        multi_resp = await engine.search(
            AnalogSearchRequest(ts_code="600000.SH", window_size=15, horizon=5, top_k=10),
            effective_scope="all",
        )
        assert multi_resp.scanned_stocks == 260
        assert len(multi_resp.cases) == 10
        assert any(c.ts_code == "600259.SH" for c in multi_resp.cases)
    finally:
        wh.close()


@pytest.mark.asyncio
async def test_financial_explicit_quarters_json_announcement_date(tmp_path: Path) -> None:
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    try:
        # Insert report with explicit announcement_date inside quarters_json (table column NULL)
        cur = wh._conn.cursor()
        try:
            cur.execute(
                """
                INSERT INTO financial_reports (
                    ts_code, report_period, revenue, revenue_yoy, net_profit, net_profit_yoy,
                    quarters_json, segments_json, announcement_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                [
                    "300308.SZ",
                    "2024Q1",
                    50.0,
                    25.0,
                    10.0,
                    30.0,
                    '[{"period": "2024Q1", "revenue": 50.0, "net_profit": 10.0, "announcement_date": "2024-04-18"}]',
                    "[]",
                ],
            )
        finally:
            cur.close()

        assert await wh.query_latest_financial_before("300308.SZ", date(2024, 4, 17)) is None
        res = await wh.query_latest_financial_before("300308.SZ", date(2024, 4, 18))
        assert res is not None
        assert res["report_period"] == "2024Q1"
        assert res["announcement_date"] == "2024-04-18"
    finally:
        wh.close()
