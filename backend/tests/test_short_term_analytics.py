from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from typing import Any

import pytest

from app.ai.tools.indicators import compute_atr14, compute_technical_summary
from app.ai.tools.short_term_analytics import (
    compute_emotion_cycle,
    compute_pivot_and_vcp,
    compute_rps_rankings,
)
from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.domain.models import DailyBar, DailyValuationSnapshot, LimitUpItem, RealtimeQuote, Stock
from app.storage.duckdb_store import DuckDBWarehouse


def _assert_no_nan_or_inf(obj: Any, path: str = "root") -> None:
    if isinstance(obj, float):
        assert math.isfinite(obj), f"Non-finite float at {path}: {obj}"
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_nan_or_inf(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _assert_no_nan_or_inf(item, f"{path}[{idx}]")


def _trading_days(start: date, count: int) -> list[date]:
    cal = TradingCalendar()
    days: list[date] = []
    cur = start
    while len(days) < count:
        if cal.is_trading_day(cur):
            days.append(cur)
        cur += timedelta(days=1)
    return days


def _make_bar(
    ts_code: str,
    trade_date: date,
    close: float,
    pre_close: float,
    *,
    high: float | None = None,
    low: float | None = None,
    open_px: float | None = None,
    volume: float = 1_000_000.0,
    amount: float | None = None,
    adj_factor: float = 1.0,
) -> DailyBar:
    hi = high if high is not None else round(close * 1.015, 2)
    lo = low if low is not None else round(close * 0.985, 2)
    op = open_px if open_px is not None else round((close + pre_close) / 2.0, 2)
    pct = round((close - pre_close) / pre_close * 100.0, 2) if pre_close > 0 else 0.0
    return DailyBar(
        ts_code=ts_code,
        trade_date=trade_date,
        open=op,
        high=hi,
        low=lo,
        close=close,
        pre_close=pre_close,
        change_pct=pct,
        volume=volume,
        amount=amount if amount is not None else round(close * volume, 2),
        adj_factor=adj_factor,
    )


def _build_stage2_vcp_bars(ts_code: str = "300308.SZ", total_bars: int = 260) -> list[DailyBar]:
    days = _trading_days(date(2025, 11, 3), total_bars)
    base_len = total_bars - 60
    closes: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    vols: list[float] = []

    # First base_len bars: steady Stage-2 uptrend from 50.0 -> 100.0
    for i in range(base_len):
        c = 50.0 + (50.0 * i) / max(1, base_len - 1)
        closes.append(round(c, 2))
        highs.append(round(c * 1.01, 2))
        lows.append(round(c * 0.99, 2))
        vols.append(1_000_000.0)

    # Last 60 bars: 3 tightening contractions (~-16%, ~-9%, ~-4%) + last 5d dryup (~0.45x of 50d)
    # Leg 1 (22 bars): peak 100.0 -> trough 84.0 (-16%) -> recover 99.0
    leg1_c = (
        [100.0 - (16.0 * k / 10.0) for k in range(11)]
        + [84.0 + (15.0 * k / 10.0) for k in range(1, 12)]
    )
    # Leg 2 (20 bars): peak 99.0 -> trough 90.0 (-9.1%) -> recover 98.5
    leg2_c = (
        [99.0 - (9.0 * k / 9.0) for k in range(1, 10)]
        + [90.0 + (8.5 * k / 10.0) for k in range(1, 12)]
    )
    # Leg 3 (18 bars): peak 98.5 -> trough 94.5 (-4.1%) -> recover 99.2 with last 5d dryup
    leg3_c = (
        [98.5 - (4.0 * k / 7.0) for k in range(1, 8)]
        + [94.5 + (4.7 * k / 10.0) for k in range(1, 12)]
    )
    vcp_closes = leg1_c + leg2_c + leg3_c
    assert len(vcp_closes) == 60

    for idx, c in enumerate(vcp_closes):
        closes.append(round(c, 2))
        if idx == 0:
            highs.append(100.0)
            lows.append(99.0)
        elif idx == 10:
            highs.append(85.0)
            lows.append(84.0)
        elif idx == 21:
            highs.append(99.0)
            lows.append(97.8)
        elif idx == 30:
            highs.append(91.0)
            lows.append(90.0)
        elif idx == 41:
            highs.append(98.5)
            lows.append(97.5)
        elif idx == 48:
            highs.append(95.2)
            lows.append(94.5)
        else:
            highs.append(round(c * 1.005, 2))
            lows.append(round(c * 0.995, 2))
        # Dryup last 5 days
        vols.append(450_000.0 if idx >= 55 else 1_000_000.0)

    bars: list[DailyBar] = []
    for i, d in enumerate(days):
        pc = closes[i - 1] if i > 0 else round(closes[0] * 0.99, 2)
        bars.append(
            _make_bar(
                ts_code,
                d,
                closes[i],
                pc,
                high=highs[i],
                low=lows[i],
                volume=vols[i],
            )
        )
    return bars


def test_pivot_and_vcp_detects_stage2_contractions_and_rr_ladder() -> None:
    bars = _build_stage2_vcp_bars("300308.SZ", 260)

    atr14, atr14_pct = compute_atr14(bars)
    assert atr14 is not None and atr14 > 0
    assert atr14_pct is not None and atr14_pct > 0

    tech = compute_technical_summary(bars)
    assert tech["has_data"] is True
    assert tech["ma120"] is not None
    assert tech["ma250"] is not None
    assert tech["atr14"] == atr14
    assert tech["atr14_pct"] == atr14_pct
    assert tech["dist_20d_high_pct"] <= 0.0
    assert tech["dist_250d_high_pct"] <= 0.0

    res = compute_pivot_and_vcp(bars)
    _assert_no_nan_or_inf(res)

    assert res["has_data"] is True
    assert res["trend_template"]["passed"] is True
    assert res["vcp"]["is_contracting"] is True
    assert len(res["vcp"]["contractions_pct"]) == 3
    assert res["vcp"]["is_dryup"] is True
    assert res["vcp"]["vcp_dryup_vol_ratio"] < 0.7
    assert res["price_basis"] == "last_close"
    assert res["reference_price"] == bars[-1].close
    assert res["risk_plan"]["atr14"] > 0
    assert res["risk_plan"]["stop_loss_price"] < res["reference_price"]
    assert res["risk_plan"]["target_2r"] > res["reference_price"]
    assert res["risk_plan"]["target_3r"] > res["risk_plan"]["target_2r"]
    assert res["risk_plan"]["rr_to_2r"] == pytest.approx(2.0, abs=0.1)


def test_pivot_and_vcp_intraday_overlay_and_short_ipo_guard() -> None:
    # 1) Short-history IPO guard (8 daily bars)
    ipo_days = _trading_days(date(2026, 12, 1), 8)
    ipo_bars = [
        _make_bar("301999.SZ", d, 20.0 + i * 0.5, 19.5 + i * 0.5, volume=500_000.0)
        for i, d in enumerate(ipo_days)
    ]
    assert compute_atr14(ipo_bars) == (None, None)
    ipo_tech = compute_technical_summary(ipo_bars)
    _assert_no_nan_or_inf(ipo_tech)
    assert ipo_tech["has_data"] is True
    assert ipo_tech["ma120"] is None
    assert ipo_tech["ma250"] is None
    assert ipo_tech["atr14"] is None

    ipo_vcp = compute_pivot_and_vcp(ipo_bars)
    _assert_no_nan_or_inf(ipo_vcp)
    assert ipo_vcp["has_data"] is True
    assert ipo_vcp["trend_template"]["passed"] is False
    assert isinstance(ipo_vcp["missing_history_warning"], str) and len(ipo_vcp["missing_history_warning"]) > 0

    # 2) 220 completed bars ending yesterday + RealtimeQuote at 09:32 (+4% breakout, tiny morning volume)
    bars = _build_stage2_vcp_bars("300308.SZ", 220)
    base_res = compute_pivot_and_vcp(bars)
    last_bar = bars[-1]
    avg_vol_50d = sum(b.volume for b in bars[-50:]) / 50.0
    morning_vol = avg_vol_50d * 0.05  # 5% of daily average after 2 minutes

    quote_dt = datetime(
        last_bar.trade_date.year,
        last_bar.trade_date.month,
        last_bar.trade_date.day,
        9,
        32,
        tzinfo=SHANGHAI_TZ,
    ) + timedelta(days=1)
    # Advance to next weekday if needed
    cal = TradingCalendar()
    while not cal.is_trading_day(quote_dt.date()):
        quote_dt += timedelta(days=1)

    breakout_price = round(last_bar.close * 1.04, 2)
    live_quote = RealtimeQuote(
        ts_code="300308.SZ",
        name="中际旭创",
        trade_time=quote_dt,
        price=breakout_price,
        pre_close=last_bar.close,
        open=round(last_bar.close * 1.01, 2),
        high=breakout_price,
        low=round(last_bar.close * 1.005, 2),
        change_pct=4.0,
        volume=morning_vol,
        amount=round(breakout_price * morning_vol, 2),
    )

    live_res = compute_pivot_and_vcp(bars, live_quote=live_quote, now=quote_dt)
    _assert_no_nan_or_inf(live_res)

    assert live_res["price_basis"] == "intraday_quote"
    assert live_res["reference_price"] == live_quote.price
    # Completed-bar dryup ratio MUST remain identical to completed-bars-only run
    assert live_res["vcp"]["vcp_dryup_vol_ratio"] == base_res["vcp"]["vcp_dryup_vol_ratio"]
    # Elapsed minutes MUST be floored at 15.0 (not 2.0) -> progress = 15 / 240 = 0.0625
    expected_proj_ratio = round((morning_vol / (15.0 / 240.0)) / avg_vol_50d, 3)
    assert live_res["intraday_elapsed_min"] == pytest.approx(15.0)
    assert live_res["intraday_projected_vol_ratio"] == pytest.approx(expected_proj_ratio, rel=0.02)
    assert live_res["risk_plan"]["stop_loss_price"] < live_res["reference_price"]
    assert live_res["risk_plan"]["target_2r"] > live_res["reference_price"]
    expected_pivot_dist = round(
        (live_quote.price - live_res["pivots"]["pivot_price"]) / live_res["pivots"]["pivot_price"] * 100.0,
        2,
    )
    expected_stop_pct = round(
        (live_res["risk_plan"]["stop_loss_price"] - live_quote.price) / live_quote.price * 100.0,
        2,
    )
    assert live_res["pivots"]["pivot_distance_pct"] == pytest.approx(expected_pivot_dist)
    assert live_res["pivots"]["pivot_distance_pct"] != base_res["pivots"]["pivot_distance_pct"]
    assert live_res["risk_plan"]["stop_loss_pct"] == pytest.approx(expected_stop_pct)
    assert live_res["risk_plan"]["stop_loss_pct"] != base_res["risk_plan"]["stop_loss_pct"]
    assert live_res["risk_plan"]["rr_to_2r"] == pytest.approx(2.0, abs=0.1)


def test_pivot_and_vcp_stale_cross_day_and_post_close_guards() -> None:
    cal = TradingCalendar()
    bars = _build_stage2_vcp_bars("300308.SZ", 220)
    last_bar = bars[-1]
    avg_vol_50d = sum(b.volume for b in bars[-50:]) / 50.0

    # Find T-1 (day after bars[-1]) and T (trading day after T-1)
    t_minus_1 = last_bar.trade_date + timedelta(days=1)
    while not cal.is_trading_day(t_minus_1):
        t_minus_1 += timedelta(days=1)
    t_day = t_minus_1 + timedelta(days=1)
    while not cal.is_trading_day(t_day):
        t_day += timedelta(days=1)

    # 1) Cross-day stale T-1 15:00 quote evaluated during pre-open on T (09:20)
    # Full-day volume (1.2x avg) must project with 240m from q_dt, NOT 15m floor (which would inflate 16x to 19.2).
    stale_q_dt = datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 15, 0, tzinfo=SHANGHAI_TZ)
    now_t_pre = datetime(t_day.year, t_day.month, t_day.day, 9, 20, tzinfo=SHANGHAI_TZ)
    stale_vol = avg_vol_50d * 1.2
    stale_quote = RealtimeQuote(
        ts_code="300308.SZ",
        name="中际旭创",
        trade_time=stale_q_dt,
        price=round(last_bar.close * 1.02, 2),
        pre_close=last_bar.close,
        open=last_bar.close,
        high=round(last_bar.close * 1.03, 2),
        low=round(last_bar.close * 0.99, 2),
        change_pct=2.0,
        volume=stale_vol,
        amount=round(last_bar.close * stale_vol, 2),
    )
    cross_res = compute_pivot_and_vcp(bars, live_quote=stale_quote, now=now_t_pre)
    _assert_no_nan_or_inf(cross_res)
    assert cross_res["price_basis"] == "intraday_quote"
    assert cross_res["intraday_elapsed_min"] == pytest.approx(240.0)
    assert cross_res["intraday_projected_vol_ratio"] == pytest.approx(1.2, rel=0.02)

    # 2) Post-close now = T 20:00 with bars already including T and q_dt = T 15:00 (or cached 14:30)
    t_bar_date = last_bar.trade_date
    now_post = datetime(t_bar_date.year, t_bar_date.month, t_bar_date.day, 20, 0, tzinfo=SHANGHAI_TZ)
    q_close = RealtimeQuote(
        ts_code="300308.SZ",
        name="中际旭创",
        trade_time=datetime(t_bar_date.year, t_bar_date.month, t_bar_date.day, 15, 0, tzinfo=SHANGHAI_TZ),
        price=round(last_bar.close * 1.05, 2),
        pre_close=last_bar.pre_close,
        open=last_bar.open,
        high=last_bar.high,
        low=last_bar.low,
        change_pct=5.0,
        volume=avg_vol_50d,
        amount=round(last_bar.close * avg_vol_50d, 2),
    )
    post_res = compute_pivot_and_vcp(bars, live_quote=q_close, now=now_post)
    _assert_no_nan_or_inf(post_res)
    assert post_res["price_basis"] == "last_close"
    assert post_res["reference_price"] == last_bar.close
    assert post_res["intraday_elapsed_min"] is None
    assert post_res["intraday_projected_vol_ratio"] is None

    # Even with now=None, a 15:00:00 closing quote on the same date as bars[-1] must NOT override last_close
    post_res_no_now = compute_pivot_and_vcp(bars, live_quote=q_close)
    assert post_res_no_now["price_basis"] == "last_close"
    assert post_res_no_now["reference_price"] == last_bar.close

    # Cached 14:30 quote checked at 20:00 (POST) must also defer to completed EOD bar
    q_cached_1430 = q_close.model_copy(
        update={"trade_time": datetime(t_bar_date.year, t_bar_date.month, t_bar_date.day, 14, 30, tzinfo=SHANGHAI_TZ)}
    )
    post_cached_res = compute_pivot_and_vcp(bars, live_quote=q_cached_1430, now=now_post)
    assert post_cached_res["price_basis"] == "last_close"
    assert post_cached_res["reference_price"] == last_bar.close


@pytest.mark.asyncio
async def test_rps_rankings_and_emotion_cycle_metrics_and_duckdb_batch_queries(tmp_path) -> None:
    wh = DuckDBWarehouse(tmp_path / "market.duckdb")
    wh.init_schema()
    try:
        days = _trading_days(date(2025, 11, 3), 240)
        latest_day = days[-1]

        stocks = [
            Stock(ts_code="300308.SZ", symbol="300308", name="龙头A", exchange="SZ", board="CHINEXT", industry="光模块", concepts=["CPO"]),
            Stock(ts_code="002281.SZ", symbol="002281", name="中军B", exchange="SZ", board="MAIN", industry="光模块", concepts=["光通信"]),
            Stock(ts_code="600519.SH", symbol="600519", name="白马C", exchange="SH", board="MAIN", industry="白酒"),
            Stock(ts_code="000001.SZ", symbol="000001", name="银行D", exchange="SZ", board="MAIN", industry="银行"),
            Stock(ts_code="601398.SH", symbol="601398", name="大行E", exchange="SH", board="MAIN", industry="银行"),
            Stock(ts_code="000002.SZ", symbol="000002", name="ST退市风险", exchange="SZ", board="MAIN", industry="地产", is_st=True),
            Stock(ts_code="002001.SZ", symbol="002001", name="冷门低成交", exchange="SZ", board="MAIN", industry=""),
        ]
        await wh.upsert_stocks(stocks)

        # Seed 240 daily bars per stock with varying slopes; give 300308.SZ an adj_factor split (0.5 -> 1.0)
        # to verify exact qfq consistency across query_daily_bars, query_daily_bars_batch, and query_market_rps_frame.
        all_bars: list[DailyBar] = []
        slopes = {
            "300308.SZ": 0.60,   # Strongest Stage-2 uptrend
            "002281.SZ": 0.35,   # Strong
            "600519.SH": 0.15,   # Moderate
            "000001.SZ": 0.02,   # Flat
            "601398.SH": -0.10,  # Downtrend
            "000002.SZ": 0.80,   # ST (filtered out)
            "002001.SZ": 0.50,   # Illiquid < 1.0 yi (filtered out)
        }
        split_idx = 180
        for code, slope in slopes.items():
            vol = 200_000.0 if code == "002001.SZ" else 8_000_000.0  # 002001.SZ amount << 1e8
            prev_qfq = 40.0
            for idx, d in enumerate(days):
                qfq_close = round(max(5.0, 40.0 + idx * slope), 2)
                adj = 0.5 if (code == "300308.SZ" and idx < split_idx) else 1.0
                # Raw price stored in DB is qfq_close / adj (since latest adj is 1.0)
                raw_close = round(qfq_close / adj, 4)
                raw_pre = round(prev_qfq / adj, 4)
                raw_high = round(raw_close * 1.01, 4)
                raw_low = round(raw_close * 0.99, 4)
                raw_open = round((raw_close + raw_pre) / 2.0, 4)
                pct = round((qfq_close - prev_qfq) / prev_qfq * 100.0, 2) if prev_qfq > 0 else 0.0
                all_bars.append(
                    DailyBar(
                        ts_code=code,
                        trade_date=d,
                        open=raw_open,
                        high=raw_high,
                        low=raw_low,
                        close=raw_close,
                        pre_close=raw_pre,
                        change_pct=pct,
                        volume=vol,
                        amount=round(qfq_close * vol, 2),
                        adj_factor=adj,
                    )
                )
                prev_qfq = qfq_close
        await wh.upsert_daily_bars(all_bars)

        # 1) Test query_daily_bars_batch matches query_daily_bars (with qfq!)
        single_qfq = await wh.query_daily_bars("300308.SZ", adjust="qfq", limit=80)
        batch_qfq = await wh.query_daily_bars_batch(["300308.SZ", "002281.SZ"], adjust="qfq", limit_per_stock=80)
        assert len(batch_qfq["300308.SZ"]) == 80
        assert len(batch_qfq["002281.SZ"]) == 80
        assert [b.close for b in batch_qfq["300308.SZ"]] == [b.close for b in single_qfq]
        # Earliest bar in the 80-bar slice is before split_idx (160 < 180) and must be seamlessly qfq-adjusted (~136 vs ~183, NOT ~272)
        assert batch_qfq["300308.SZ"][0].close < batch_qfq["300308.SZ"][-1].close

        # 2) Test query_market_rps_frame + compute_rps_rankings
        frame_date, frame_rows = await wh.query_market_rps_frame(end_date=latest_day)
        assert frame_date == latest_day
        assert len(frame_rows) == 7
        by_code = {r["ts_code"]: r for r in frame_rows}
        # 300308.SZ qfq return over 60d must be positive despite split at idx 180
        assert by_code["300308.SZ"]["ret_60d"] > 0
        assert by_code["300308.SZ"]["ma200"] > by_code["300308.SZ"]["ma200_20d_ago"]

        rps_list = compute_rps_rankings(frame_rows, window_days=60, min_avg_amount_yi=1.0)
        codes_ranked = [r["ts_code"] for r in rps_list]
        assert "000002.SZ" not in codes_ranked  # ST filtered
        assert "002001.SZ" not in codes_ranked  # Illiquid filtered
        assert codes_ranked == ["300308.SZ", "002281.SZ", "600519.SH", "000001.SZ", "601398.SH"]
        assert rps_list[0]["rps_60"] == pytest.approx(100.0)
        assert rps_list[-1]["rps_60"] == pytest.approx(0.0)
        assert rps_list[0]["stage2_passed"] is True
        assert rps_list[-1]["stage2_passed"] is False
        for item in rps_list:
            for k in ("rps_20", "rps_60", "rps_120"):
                assert 0.0 <= item[k] <= 100.0

        # 3) Test query_valuation_percentiles
        val_snaps = [
            DailyValuationSnapshot(
                ts_code="300308.SZ",
                trade_date=latest_day - timedelta(days=400),
                pe_ttm=60.0,
                pb=8.0,
                total_mv=2000e8,
                circ_mv=1800e8,
            ),
            DailyValuationSnapshot(
                ts_code="300308.SZ",
                trade_date=latest_day - timedelta(days=200),
                pe_ttm=45.0,
                pb=6.0,
                total_mv=1900e8,
                circ_mv=1700e8,
            ),
            DailyValuationSnapshot(
                ts_code="300308.SZ",
                trade_date=latest_day - timedelta(days=100),
                pe_ttm=25.0,
                pb=3.0,
                total_mv=1600e8,
                circ_mv=1500e8,
            ),
            DailyValuationSnapshot(
                ts_code="300308.SZ",
                trade_date=latest_day,
                pe_ttm=35.0,
                pb=4.5,
                total_mv=1800e8,
                circ_mv=1650e8,
            ),
        ]
        await wh.upsert_valuation_snapshots(val_snaps)
        val_pct = await wh.query_valuation_percentiles("300308.SZ")
        assert val_pct["has_data"] is True
        assert val_pct["sample_count_all"] == 4
        assert val_pct["sample_count_1y"] == 3
        assert val_pct["latest_pe_ttm"] == pytest.approx(35.0)
        assert val_pct["latest_pb"] == pytest.approx(4.5)
        assert val_pct["pe_pct_1y"] == pytest.approx(50.0)
        assert val_pct["pe_pct_all"] < 50.0
        assert 0.0 <= val_pct["pb_pct_1y"] <= 100.0
        assert 0.0 <= val_pct["pb_pct_all"] <= 100.0

        # 4) Test query_limit_up_history + compute_emotion_cycle
        d0, d1, d2 = days[-3], days[-2], days[-1]
        lim_items = [
            # d0: 2 sealed (1-board)
            LimitUpItem(ts_code="300308.SZ", name="龙头A", trade_date=d0, date_basis="upstream", price=10.0, change_pct=20.0, consecutive_days=1, status="SEALED"),
            LimitUpItem(ts_code="002281.SZ", name="中军B", trade_date=d0, date_basis="upstream", price=10.0, change_pct=10.0, consecutive_days=1, status="SEALED"),
            # d1: 300308 promoted to 2-board; 002281 dropped -6% (nuclear); 600519 new 1-board; 000001 broken
            LimitUpItem(ts_code="300308.SZ", name="龙头A", trade_date=d1, date_basis="upstream", price=12.0, change_pct=20.0, consecutive_days=2, status="SEALED"),
            LimitUpItem(ts_code="600519.SH", name="白马C", trade_date=d1, date_basis="upstream", price=11.0, change_pct=10.0, consecutive_days=1, status="SEALED"),
            LimitUpItem(ts_code="000001.SZ", name="银行D", trade_date=d1, date_basis="upstream", price=9.5, change_pct=3.0, consecutive_days=0, status="BROKEN"),
            # d2: 300308 promoted to 3-board; 600519 failed to promote
            LimitUpItem(ts_code="300308.SZ", name="龙头A", trade_date=d2, date_basis="upstream", price=14.4, change_pct=20.0, consecutive_days=3, status="SEALED"),
            LimitUpItem(ts_code="601398.SH", name="大行E", trade_date=d2, date_basis="upstream", price=6.0, change_pct=10.0, consecutive_days=1, status="SEALED"),
            LimitUpItem(ts_code="000001.SZ", name="银行D", trade_date=d2, date_basis="upstream", price=8.5, change_pct=-10.0, consecutive_days=0, status="LIMIT_DOWN"),
        ]
        await wh.upsert_limit_ups(lim_items, source="test")
        # Override daily_bars change_pct for 002281 on d1 to -6.5% (nuclear button) and 300308 on d1/d2 to +20%, 600519 on d2 to -7.0%
        await wh.upsert_daily_bars([
            _make_bar("002281.SZ", d1, 10.0, 10.7),
            _make_bar("300308.SZ", d1, 12.0, 10.0),
            _make_bar("300308.SZ", d2, 14.4, 12.0),
            _make_bar("600519.SH", d2, 9.3, 10.0),
        ])
        # Make exact change_pct on those bars
        # Note _make_bar computes pct accurately: (10.0 - 10.7)/10.7 = -6.54%, (12.0 - 10.0)/10.0 = +20%, (9.3 - 10.0)/10.0 = -7.0%
        hist_map, next_rets = await wh.query_limit_up_history(days=5, end_date=d2)
        assert list(hist_map.keys()) == [d0, d1, d2]
        assert ("002281.SZ", d0) in next_rets
        assert next_rets[("002281.SZ", d0)] <= -5.0

        # Non-lookahead: end_date=d1 must not expose d2 returns for d1's sealed stocks
        hist_d1, rets_d1 = await wh.query_limit_up_history(days=5, end_date=d1)
        assert list(hist_d1.keys()) == [d0, d1]
        assert ("002281.SZ", d0) in rets_d1
        assert ("300308.SZ", d1) not in rets_d1

        cycle = compute_emotion_cycle(hist_map, next_rets, days=5)
        _assert_no_nan_or_inf(cycle)
        assert cycle["is_degraded"] is False
        # On d2: prev_sealed (d1) had 300308 (2-board -> promoted to 3-board = 100%) and 600519 (1-board -> not sealed = 0%)
        assert cycle["promotion_1_to_2_pct"] == pytest.approx(0.0)
        assert cycle["promotion_2plus_pct"] == pytest.approx(100.0)
        # On d2: prev_sealed returns = [300308 (+20%), 600519 (-7%)] -> avg = +6.5%, nuclear = 50% (1/2 <= -5%)
        assert cycle["prev_limit_up_avg_pct"] == pytest.approx(6.5)
        assert cycle["nuclear_button_pct"] == pytest.approx(50.0)
        assert cycle["cycle_stage"] in {"冰点防守", "冰点修复", "主升发酵", "高位分歧", "退潮期", "高潮过热"}
        assert 0 <= cycle["position_cap_pct"] <= 100

        # Degraded check when < 2 days exist
        degraded_cycle = compute_emotion_cycle({d2: hist_map[d2]}, {}, days=5)
        _assert_no_nan_or_inf(degraded_cycle)
        assert degraded_cycle["is_degraded"] is True

        # 5) Test update_stock_sector_metadata
        updated_cnt = await wh.update_stock_sector_metadata([
            ("002001.SZ", "化工新材料", ["新材料", "锂电"]),
            ("300308.SZ", "", ["AI硬件"]),  # empty industry must NOT overwrite "光模块"; concepts merge cleanly
        ])
        assert updated_cnt == 2
        cold = await wh.get_stock("002001.SZ")
        assert cold is not None
        assert cold.industry == "化工新材料"
        assert cold.concepts == ["新材料", "锂电"]
        leader = await wh.get_stock("300308.SZ")
        assert leader is not None
        assert leader.industry == "光模块"
        assert leader.concepts == ["CPO", "AI硬件"]
    finally:
        wh.close()


@pytest.mark.asyncio
async def test_analytics_and_duckdb_edge_guards(tmp_path) -> None:
    # Empty & degenerate inputs must never raise or emit NaN/Inf
    _assert_no_nan_or_inf(compute_pivot_and_vcp([]))
    _assert_no_nan_or_inf(compute_rps_rankings([]))
    _assert_no_nan_or_inf(compute_emotion_cycle({}, {}))

    # Flat zero-volume bars (potential division by zero in ATR/VCP/stop/R:R)
    flat_days = _trading_days(date(2026, 11, 2), 20)
    flat_bars = [
        _make_bar("600000.SH", d, 10.0, 10.0, high=10.0, low=10.0, open_px=10.0, volume=0.0, amount=0.0)
        for d in flat_days
    ]
    flat_tech = compute_technical_summary(flat_bars)
    _assert_no_nan_or_inf(flat_tech)
    assert flat_tech["atr14"] == 0.0
    assert flat_tech["atr14_pct"] == 0.0

    flat_vcp = compute_pivot_and_vcp(flat_bars)
    _assert_no_nan_or_inf(flat_vcp)
    assert flat_vcp["vcp"]["vcp_dryup_vol_ratio"] is None
    assert flat_vcp["risk_plan"]["stop_loss_price"] < 10.0
    assert flat_vcp["risk_plan"]["target_2r"] > 10.0

    # Empty DuckDB queries
    wh = DuckDBWarehouse(tmp_path / "empty.duckdb")
    wh.init_schema()
    try:
        assert await wh.query_daily_bars_batch([]) == {}
        assert await wh.query_daily_bars_batch(["600519.SH"]) == {"600519.SH": []}
        assert await wh.query_market_rps_frame() == (None, [])
        empty_val = await wh.query_valuation_percentiles("600519.SH")
        assert empty_val["has_data"] is False
        assert empty_val["pe_pct_all"] is None
        assert await wh.query_limit_up_history() == ({}, {})
        assert await wh.update_stock_sector_metadata([("600519.SH", "白酒", ["消费"])]) == 0
    finally:
        wh.close()

