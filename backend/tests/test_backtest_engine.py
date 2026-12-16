from datetime import date, timedelta
from pathlib import Path

import polars as pl
import pytest

from app.quant.backtest_engine import run_backtest_from_slices
from app.quant.models import BacktestConfig, ConditionGroup, ConditionRule


def _seed_backtest_slices(slice_dir: Path) -> None:
    slice_dir.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(
        [
            {
                "ts_code": "300001.SZ",
                "symbol": "300001",
                "name": "特锐德",
                "exchange": "SZ",
                "board": "CHINEXT",
                "industry": "电力",
                "concepts_json": "[]",
                "list_date": date(2009, 10, 30),
                "is_st": False,
                "status": "LISTED",
                "total_mv": 200e8,
                "circ_mv": 200e8,
                "pe_ttm": 25.0,
                "pb": 3.0,
            },
            {
                "ts_code": "600000.SH",
                "symbol": "600000",
                "name": "浦发银行",
                "exchange": "SH",
                "board": "MAIN",
                "industry": "银行",
                "concepts_json": "[]",
                "list_date": date(1999, 11, 10),
                "is_st": False,
                "status": "LISTED",
                "total_mv": 3000e8,
                "circ_mv": 3000e8,
                "pe_ttm": 6.0,
                "pb": 0.6,
            },
        ]
    ).write_parquet(slice_dir / "stocks.parquet")

    days = [
        date(2020, 8, 19),
        date(2020, 8, 20),
        date(2020, 8, 21),
        date(2020, 8, 24),
        date(2020, 8, 25),
        date(2020, 8, 26),
        date(2020, 8, 27),
    ]
    bars = [
        # Day 0: +3.1% triggers signal for Day 1
        {"ts_code": "300001.SZ", "trade_date": days[0], "open": 10.0, "high": 10.3, "low": 9.9, "close": 10.0, "pre_close": 9.7, "change_pct": 3.1, "volume": 10000.0, "amount": 1e7, "turnover_rate": 2.0, "adj_factor": 1.0},
        # Day 1 (pre-reform ChiNext ±10%): one-word +10% limit-up -> unbuyable!
        {"ts_code": "300001.SZ", "trade_date": days[1], "open": 11.0, "high": 11.0, "low": 11.0, "close": 11.0, "pre_close": 10.0, "change_pct": 10.0, "volume": 5000.0, "amount": 5e6, "turnover_rate": 1.0, "adj_factor": 1.0},
        # Day 2: +1.8% triggers signal for Day 3
        {"ts_code": "300001.SZ", "trade_date": days[2], "open": 11.1, "high": 11.3, "low": 11.0, "close": 11.2, "pre_close": 11.0, "change_pct": 1.8, "volume": 12000.0, "amount": 1.3e7, "turnover_rate": 2.1, "adj_factor": 1.0},
        # Day 3 (2020-08-24 ChiNext reform ±20%): opens +12% -> BUYABLE under 20% limit!
        {"ts_code": "300001.SZ", "trade_date": days[3], "open": 12.54, "high": 12.8, "low": 12.4, "close": 12.6, "pre_close": 11.2, "change_pct": 12.5, "volume": 15000.0, "amount": 1.8e7, "turnover_rate": 3.0, "adj_factor": 1.0},
        # Day 4: one-word -20% limit-down (12.6 * 0.8 = 10.08) -> cannot sell, deferred to Day 5!
        {"ts_code": "300001.SZ", "trade_date": days[4], "open": 10.08, "high": 10.08, "low": 10.08, "close": 10.08, "pre_close": 12.6, "change_pct": -20.0, "volume": 4000.0, "amount": 4e6, "turnover_rate": 0.8, "adj_factor": 1.0},
        # Day 5: normal open 9.80 -> deferred sell executes!
        {"ts_code": "300001.SZ", "trade_date": days[5], "open": 9.8, "high": 10.1, "low": 9.7, "close": 10.0, "pre_close": 10.08, "change_pct": -0.8, "volume": 14000.0, "amount": 1.4e7, "turnover_rate": 2.5, "adj_factor": 1.0},
        # Day 6: flat
        {"ts_code": "300001.SZ", "trade_date": days[6], "open": 10.0, "high": 10.2, "low": 9.9, "close": 10.1, "pre_close": 10.0, "change_pct": 1.0, "volume": 10000.0, "amount": 1e7, "turnover_rate": 2.0, "adj_factor": 1.0},
    ]
    for d in days:
        bars.append(
            {
                "ts_code": "600000.SH",
                "trade_date": d,
                "open": 10.0,
                "high": 10.1,
                "low": 9.9,
                "close": 10.0,
                "pre_close": 10.0,
                "change_pct": 0.0,
                "volume": 20000.0,
                "amount": 2e7,
                "turnover_rate": 0.5,
                "adj_factor": 1.0,
            }
        )
    pl.DataFrame(bars).write_parquet(slice_dir / "daily_bars.parquet")


def test_backtest_enforces_chinext_reform_limit_t1_deferral_and_fees(tmp_path: Path) -> None:
    _seed_backtest_slices(tmp_path)
    strategy = {
        "strategy_id": "s1",
        "strategy_type": "condition",
        "condition_group": ConditionGroup(
            logic="AND",
            rules=[
                ConditionRule(field="change_pct", op=">=", value=1.5),
                ConditionRule(field="change_pct", op="<=", value=5.0),
            ],
        ).model_dump(),
        "python_code": "",
        "sort_spec": {"field": "change_pct", "direction": "desc"},
        "max_candidates": 5,
    }
    cfg = BacktestConfig(
        strategy_id="s1",
        start_date=date(2020, 8, 19),
        end_date=date(2020, 8, 27),
        initial_cash=100_000.0,
        rebalance_freq="DAILY",
        holding_days=1,
        max_positions=1,
        stop_loss_pct=0.05,
        slippage_bps=0.0,
    )
    report = run_backtest_from_slices(tmp_path, strategy, cfg)
    assert report["benchmark_is_synthetic"] is True
    assert report["metrics"]["rejected_buys"] >= 1
    assert report["metrics"]["deferred_sells"] >= 1
    trades = report["trades"]
    buys = [t for t in trades if t["side"] == "BUY"]
    sells = [t for t in trades if t["side"] == "SELL"]
    assert len(buys) >= 1 and buys[0]["trade_date"] == "2020-08-24"
    assert all(t["shares"] % 100 == 0 and t["fee"] >= 5.0 for t in buys)
    assert len(sells) >= 1 and sells[0]["trade_date"] == "2020-08-26"
    assert sells[0]["fee"] > buys[0]["fee"]  # sell includes stamp duty


def test_backtest_market_timing_keeps_cash_in_downtrend_and_handles_split(tmp_path: Path) -> None:
    tmp_path.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(
        [
            {"ts_code": "600519.SH", "symbol": "600519", "name": "贵州茅台", "exchange": "SH", "board": "MAIN", "industry": "白酒", "concepts_json": "[]", "list_date": date(2001, 8, 27), "is_st": False, "status": "LISTED", "total_mv": 1e12, "circ_mv": 1e12, "pe_ttm": 20.0, "pb": 6.0},
        ]
    ).write_parquet(tmp_path / "stocks.parquet")

    bars = []
    start = date(2025, 1, 2)
    trading_days = [start + timedelta(days=i) for i in range(40) if (start + timedelta(days=i)).weekday() < 5]
    for idx, d in enumerate(trading_days):
        # Benchmark 000300.SH crashes linearly below MA20 after day 5
        bm_close = 4000.0 - idx * 45.0
        bars.append({"ts_code": "000300.SH", "trade_date": d, "open": bm_close, "high": bm_close, "low": bm_close, "close": bm_close, "pre_close": bm_close + 45.0, "change_pct": -1.1, "volume": 1e7, "amount": 1e11, "turnover_rate": 1.0, "adj_factor": 1.0})
        # Stock undergoes 2-for-1 split on day 15 (price halves, adj_factor doubles -> zero real drawdown)
        split = idx >= 15
        px = 50.0 if split else 100.0
        adj = 2.0 if split else 1.0
        bars.append({"ts_code": "600519.SH", "trade_date": d, "open": px, "high": px * 1.02, "low": px * 0.99, "close": px, "pre_close": px, "change_pct": 2.0, "volume": 5000.0, "amount": 5e7, "turnover_rate": 1.0, "adj_factor": adj})
    pl.DataFrame(bars).write_parquet(tmp_path / "daily_bars.parquet")

    strategy = {
        "strategy_id": "s_timing",
        "strategy_type": "condition",
        "condition_group": ConditionGroup(logic="AND", rules=[ConditionRule(field="change_pct", op=">=", value=1.0)]).model_dump(),
        "python_code": "",
        "sort_spec": {"field": "change_pct", "direction": "desc"},
        "max_candidates": 5,
    }
    # With market timing EMPTY enabled on benchmark below MA20, portfolio should stay flat/cash once MA20 breaks
    cfg_timed = BacktestConfig(
        strategy_id="s_timing",
        start_date=trading_days[20],
        end_date=trading_days[-1],
        initial_cash=200_000.0,
        market_timing_enabled=True,
        market_timing_ma=20,
        market_timing_action="EMPTY",
        benchmark_code="000300.SH",
    )
    res_timed = run_backtest_from_slices(tmp_path, strategy, cfg_timed)
    assert res_timed["benchmark_is_synthetic"] is False
    assert res_timed["metrics"]["total_trades"] == 0
    assert res_timed["metrics"]["total_return_pct"] == pytest.approx(0.0, abs=0.01)

    # Without timing across the 2-for-1 split day (day 15), equity must NOT show a fake -50% crash
    cfg_split = BacktestConfig(
        strategy_id="s_timing",
        start_date=trading_days[10],
        end_date=trading_days[20],
        initial_cash=200_000.0,
        holding_days=10,
        stop_loss_pct=None,
        take_profit_pct=None,
        market_timing_enabled=False,
        slippage_bps=0.0,
        benchmark_code="000300.SH",
    )
    res_split = run_backtest_from_slices(tmp_path, strategy, cfg_split)
    assert res_split["metrics"]["max_drawdown_pct"] > -5.0


def test_every_n_days_retains_top_stock_without_cash_gap_and_hides_future_cache(tmp_path: Path) -> None:
    tmp_path.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(
        [
            {"ts_code": "300308.SZ", "symbol": "300308", "name": "中际旭创", "exchange": "SZ", "board": "CHINEXT", "industry": "光模块", "concepts_json": "[]", "list_date": date(2012, 4, 10), "is_st": False, "status": "LISTED", "total_mv": 1e11, "circ_mv": 1e11, "pe_ttm": 30.0, "pb": 5.0},
        ]
    ).write_parquet(tmp_path / "stocks.parquet")

    start = date(2025, 3, 3)
    days = [start + timedelta(days=i) for i in range(18) if (start + timedelta(days=i)).weekday() < 5][:10]
    bars = [
        {
            "ts_code": "300308.SZ",
            "trade_date": d,
            "open": 100.0 + idx,
            "high": 102.0 + idx,
            "low": 99.0 + idx,
            "close": 101.0 + idx,
            "pre_close": 100.0 + idx,
            "change_pct": 2.0,
            "volume": 5000.0,
            "amount": 5e7,
            "turnover_rate": 2.0,
            "adj_factor": 1.0,
        }
        for idx, d in enumerate(days)
    ]
    pl.DataFrame(bars).write_parquet(tmp_path / "daily_bars.parquet")

    # Python strategy asserts _raw_cache never leaks future dates beyond ctx.as_of_date
    py_code = (
        "def select(ctx):\n"
        "    raw_bars = ctx._raw_cache.get('daily_bars')\n"
        "    if raw_bars is not None and not raw_bars.is_empty():\n"
        "        assert raw_bars['trade_date'].max() <= ctx.as_of_date, 'FUTURE LEAK IN _raw_cache'\n"
        "    return [{'ts_code': '300308.SZ', 'score': 10.0}]\n"
    )
    strategy = {
        "strategy_id": "s_hold",
        "strategy_type": "python",
        "condition_group": {},
        "python_code": py_code,
        "sort_spec": {"field": "change_pct", "direction": "desc"},
        "max_candidates": 5,
    }
    cfg = BacktestConfig(
        strategy_id="s_hold",
        start_date=days[0],
        end_date=days[-1],
        initial_cash=200_000.0,
        rebalance_freq="EVERY_N_DAYS",
        holding_days=5,
        max_positions=1,
        stop_loss_pct=None,
        take_profit_pct=None,
        slippage_bps=0.0,
    )
    res = run_backtest_from_slices(tmp_path, strategy, cfg)
    # Stock stayed #1 every day: should buy once on day 1 and NEVER blindly liquidate on day 7
    sells = [t for t in res["trades"] if t["side"] == "SELL"]
    assert len(sells) == 0
    assert all(pt["exposure_pct"] > 50.0 for pt in res["equity_curve"][1:])


def test_backtest_block_streaming_preserves_valuation_carry_and_hist_st_across_blocks(tmp_path: Path) -> None:
    """Span > 80 trading days (2+ streaming blocks) to verify valuation carry-forward and per-day historical ST limits."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(
        [
            {
                "ts_code": "600001.SH",
                "symbol": "600001",
                "name": "测试股A",
                "exchange": "SH",
                "board": "MAIN",
                "industry": "工业",
                "concepts_json": "[]",
                "list_date": date(2015, 1, 5),
                "is_st": False,
                "status": "LISTED",
                "total_mv": 100e8,
                "circ_mv": 100e8,
                "pe_ttm": 15.0,
                "pb": 1.5,
            },
        ]
    ).write_parquet(tmp_path / "stocks.parquet")

    start = date(2024, 1, 2)
    days = [start + timedelta(days=i) for i in range(160) if (start + timedelta(days=i)).weekday() < 5][:105]
    # Day 90 (inside block 1, after block_size=80): opens at +5% one-word limit-up while hist is_st=True -> rejected buy!
    bars = []
    for idx, d in enumerate(days):
        if idx == 90:
            bars.append(
                {
                    "ts_code": "600001.SH",
                    "trade_date": d,
                    "open": 10.50,
                    "high": 10.50,
                    "low": 10.50,
                    "close": 10.50,
                    "pre_close": 10.00,
                    "change_pct": 5.0,
                    "volume": 5000.0,
                    "amount": 5e6,
                    "turnover_rate": 1.0,
                    "adj_factor": 1.0,
                }
            )
        else:
            chg = 2.0 if idx == 89 else (1.0 if idx >= 91 else 0.0)
            bars.append(
                {
                    "ts_code": "600001.SH",
                    "trade_date": d,
                    "open": 10.0,
                    "high": 10.2,
                    "low": 9.9,
                    "close": 10.0,
                    "pre_close": 10.0,
                    "change_pct": chg,
                    "volume": 10000.0,
                    "amount": 1e7,
                    "turnover_rate": 1.5,
                    "adj_factor": 1.0,
                }
            )
    pl.DataFrame(bars).write_parquet(tmp_path / "daily_bars.parquet")

    # Single valuation row early in block 0 (day 5) must carry forward into block 1 (day 89),
    # and day 90 explicitly flags is_st=True (causing 5% limit-up rejection on day 90).
    pl.DataFrame(
        [
            {"ts_code": "600001.SH", "trade_date": days[5], "pe_ttm": 12.0, "pb": 1.2, "total_mv": 100e8, "is_st": False},
            {"ts_code": "600001.SH", "trade_date": days[90], "pe_ttm": 12.0, "pb": 1.2, "total_mv": 100e8, "is_st": True},
            {"ts_code": "600001.SH", "trade_date": days[91], "pe_ttm": 12.0, "pb": 1.2, "total_mv": 100e8, "is_st": False},
        ]
    ).write_parquet(tmp_path / "daily_valuation_snapshots.parquet")

    strategy = {
        "strategy_id": "s_carry",
        "strategy_type": "condition",
        "condition_group": ConditionGroup(
            logic="AND",
            rules=[
                ConditionRule(field="hist_pe_ttm", op="<=", value=20.0),
                ConditionRule(field="change_pct", op=">=", value=1.0),
            ],
        ).model_dump(),
        "python_code": "",
        "sort_spec": {"field": "change_pct", "direction": "desc"},
        "max_candidates": 5,
    }
    cfg = BacktestConfig(
        strategy_id="s_carry",
        start_date=days[0],
        end_date=days[-1],
        initial_cash=100_000.0,
        rebalance_freq="DAILY",
        holding_days=1,
        max_positions=1,
        stop_loss_pct=None,
        take_profit_pct=None,
        slippage_bps=0.0,
    )
    res = run_backtest_from_slices(tmp_path, strategy, cfg)
    assert len(res["equity_curve"]) == len(days)
    # Day 89 matched via carried hist_pe_ttm=12.0 from day 5; Day 90 buy rejected due to +5% ST one-word limit-up!
    assert res["metrics"]["rejected_buys"] >= 1
    buys = [t for t in res["trades"] if t["side"] == "BUY"]
    assert len(buys) >= 1
    assert buys[0]["trade_date"] == days[91].isoformat()
