from datetime import date, timedelta
from pathlib import Path

import polars as pl
import pytest

from app.quant.market_context import MarketContext, compute_causal_bar_features
from app.quant.models import ConditionGroup, ConditionRule, SortSpec
from app.quant.screener_engine import evaluate_condition_strategy
from app.quant.validator import validate_strategy


def _write_test_slices(slice_dir: Path) -> None:
    slice_dir.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(
        [
            {
                "ts_code": "300308.SZ",
                "symbol": "300308",
                "name": "中际旭创",
                "exchange": "SZ",
                "board": "CHINEXT",
                "industry": "光模块",
                "concepts_json": '["算力CPO","AI硬件"]',
                "list_date": date(2012, 4, 10),
                "is_st": False,
                "status": "LISTED",
                "total_mv": 1800e8,
                "circ_mv": 1600e8,
                "pe_ttm": 34.0,
                "pb": 7.5,
            },
            {
                "ts_code": "600519.SH",
                "symbol": "600519",
                "name": "贵州茅台",
                "exchange": "SH",
                "board": "MAIN",
                "industry": "白酒",
                "concepts_json": '["大消费"]',
                "list_date": date(2001, 8, 27),
                "is_st": False,
                "status": "LISTED",
                "total_mv": 19000e8,
                "circ_mv": 19000e8,
                "pe_ttm": 22.0,
                "pb": 8.0,
            },
        ]
    ).write_parquet(slice_dir / "stocks.parquet")

    rows = []
    start = date(2026, 1, 2)
    for i in range(25):
        d = start + timedelta(days=i)
        c1 = 100.0 + i * 1.5 + (6.0 if i == 23 else 0.0) + (14.0 if i == 24 else 0.0)
        v1 = 2000.0 if i < 23 else 5000.0
        rows.append(
            {
                "ts_code": "300308.SZ",
                "trade_date": d,
                "open": c1 - 1,
                "high": c1 + 1,
                "low": c1 - 2,
                "close": c1,
                "pre_close": max(1.0, c1 - 1.5),
                "change_pct": 4.2 if i == 23 else (9.5 if i == 24 else 1.2),
                "volume": v1,
                "amount": c1 * v1 * 100,
                "turnover_rate": 3.5,
                "adj_factor": 1.0,
            }
        )
        c2 = 1520.0 - i * 1.0
        rows.append(
            {
                "ts_code": "600519.SH",
                "trade_date": d,
                "open": c2 + 1,
                "high": c2 + 2,
                "low": c2 - 2,
                "close": c2,
                "pre_close": c2 + 1,
                "change_pct": -0.2,
                "volume": 1000.0,
                "amount": c2 * 1000 * 100,
                "turnover_rate": 0.4,
                "adj_factor": 1.0,
            }
        )
    pl.DataFrame(rows).write_parquet(slice_dir / "daily_bars.parquet")


def test_polars_screener_no_lookahead_and_live_only_validation(tmp_path: Path) -> None:
    _write_test_slices(tmp_path)
    as_of = date(2026, 1, 2) + timedelta(days=23)
    ctx = MarketContext(tmp_path, as_of_date=as_of)

    assert ctx.daily_bars(lookback_days=60)["trade_date"].max() == as_of

    group = ConditionGroup(
        logic="AND",
        rules=[
            ConditionRule(field="breakout_20d_high", op="==", value=True),
            ConditionRule(field="volume_ratio_5d", op=">=", value=1.8),
        ],
    )
    candidates = evaluate_condition_strategy(ctx, group, SortSpec(field="change_pct", direction="desc"))
    assert [c.ts_code for c in candidates] == ["300308.SZ"]
    assert candidates[0].change_pct == pytest.approx(4.2, abs=0.1)

    cov = {
        "daily_bars": {"rows": 50, "min_date": "2026-01-02", "max_date": "2026-01-26"},
        "dragon_tiger_records": {"rows": 0, "min_date": None, "max_date": None},
    }
    report_ok = validate_strategy("condition", group, "", cov)
    assert report_ok.live_only is False
    assert report_ok.available_start_date == date(2026, 1, 2)

    live_group = ConditionGroup(logic="AND", rules=[ConditionRule(field="concepts", op="contains", value="算力")])
    report_live = validate_strategy("condition", live_group, "", cov)
    assert report_live.live_only is True
    assert any("概念" in r for r in report_live.live_only_reasons)

    # Python AST validation: static concepts reference flags live_only; banned import yields error
    py_static = "def select(ctx):\n    return ctx.stocks.filter(ctx.pl.col('concepts_json').str.contains('AI')).to_dicts()\n"
    rep_py_live = validate_strategy("python", None, py_static, cov)
    assert rep_py_live.live_only is True
    rep_py_bad = validate_strategy("python", None, "import subprocess\ndef select(ctx):\n    return []\n", cov)
    assert len(rep_py_bad.errors) >= 1


def test_validator_flags_python_financials_static_cols_and_market_context_flow_lhb_dates(tmp_path: Path) -> None:
    cov = {
        "daily_bars": {"rows": 100, "min_date": "2025-09-20", "max_date": "2025-10-15"},
        "dragon_tiger_records": {"rows": 10, "min_date": "2025-09-20", "max_date": "2025-10-15"},
    }
    # C2: Python calling ctx.financials() or reading static industry/pe_ttm/total_mv must be live_only
    for snippet in [
        "def select(ctx):\n    f = ctx.financials()\n    return []\n",
        "def select(ctx):\n    return ctx.stocks.filter(ctx.pl.col('industry') == '白酒').to_dicts()\n",
        "def select(ctx):\n    return ctx.stocks.filter(ctx.pl.col('pe_ttm') < 20).to_dicts()\n",
    ]:
        rep = validate_strategy("python", None, snippet, cov)
        assert rep.live_only is True, f"Expected live_only=True for: {snippet}"

    # Historical valuation fields must remain backtestable
    rep_hist = validate_strategy(
        "python",
        None,
        "def select(ctx):\n    return ctx.features_frame().filter(ctx.pl.col('hist_pe_ttm') < 20).to_dicts()\n",
        {**cov, "daily_valuation_snapshots": {"rows": 50, "min_date": "2025-09-20", "max_date": "2025-10-15"}},
    )
    assert rep_hist.live_only is False

    # I4: Stale fund_flows must NOT be attributed to today; LHB 5-trading-day window must survive 8-day holiday
    slice_dir = tmp_path / "holiday_slice"
    slice_dir.mkdir(parents=True)
    pl.DataFrame(
        [
            {"ts_code": "300308.SZ", "symbol": "300308", "name": "中际旭创", "exchange": "SZ", "board": "CHINEXT", "industry": "光模块", "concepts_json": "[]", "list_date": date(2012, 4, 10), "is_st": False, "status": "LISTED", "total_mv": 1e11, "circ_mv": 1e11, "pe_ttm": 30.0, "pb": 5.0},
        ]
    ).write_parquet(slice_dir / "stocks.parquet")
    # 5 trading days separated by an 8-day Golden Week holiday (Sep 26, 29, 30 -> Oct 9, 10)
    tdays = [date(2025, 9, 26), date(2025, 9, 29), date(2025, 9, 30), date(2025, 10, 9), date(2025, 10, 10)]
    pl.DataFrame(
        [
            {"ts_code": "300308.SZ", "trade_date": d, "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "pre_close": 100.0, "change_pct": 1.0, "volume": 1000.0, "amount": 1e8, "turnover_rate": 2.0, "adj_factor": 1.0}
            for d in tdays
        ]
    ).write_parquet(slice_dir / "daily_bars.parquet")
    # A flow from Sep 30 remains missing on Oct 10.
    pl.DataFrame(
        [
            {"target_type": "STOCK", "target_code": "300308.SZ", "target_name": "中际旭创", "trade_date": date(2025, 9, 30), "ts": "2025-09-30T15:00:00", "main_net_inflow": 2.5e8, "super_large_net": 0.0, "large_net": 0.0, "medium_net": 0.0, "small_net": 0.0, "main_net_ratio": 5.0},
        ]
    ).write_parquet(slice_dir / "fund_flows.parquet")
    # Complete the available sessions to isolate the 5-session window across the holiday.
    pl.DataFrame(
        [
            {"ts_code": "300308.SZ", "trade_date": day, "inst_net_buy": 6e7 if day == date(2025, 9, 29) else 0.0}
            for day in tdays
        ]
    ).write_parquet(slice_dir / "dragon_tiger_records.parquet")

    ctx = MarketContext(slice_dir, as_of_date=date(2025, 10, 10))
    row = ctx.features_frame().to_dicts()[0]
    assert row["main_net_inflow_yi"] is None
    assert row["lhb_5d_inst_net_yi"] == pytest.approx(0.6, abs=1e-4)


def test_causal_bar_features_vectorized_streaks_splits_and_zero_lookahead(tmp_path: Path) -> None:
    start = date(2025, 1, 2)
    days = [start + timedelta(days=i) for i in range(40) if (start + timedelta(days=i)).weekday() < 5][:25]
    # Stock A: mixed streaks including None, 0.0, negative, plus 2-for-1 split on day 15
    chgs_a = [1.0, 2.0, 0.0, None, 0.5, 1.5, 2.5, -1.0, 0.2, 0.3, 0.4, 0.5, -0.1, 1.0, 2.0, 1.2, 1.3, 1.4, -0.5, 0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
    rows = []
    for idx, d in enumerate(days):
        split = idx >= 15
        adj = 2.0 if split else 1.0
        base_px = 100.0 + idx * 1.2
        px = base_px / adj
        rows.append(
            {
                "ts_code": "000001.SZ",
                "trade_date": d,
                "open": px,
                "high": px * 1.02,
                "low": px * 0.98,
                "close": px,
                "pre_close": px,
                "change_pct": chgs_a[idx],
                "volume": 1000.0 + idx * 100.0,
                "amount": px * (1000.0 + idx * 100.0) * 100.0,
                "turnover_rate": 1.5,
                "adj_factor": adj,
            }
        )
        # Stock B: all positive (every day up)
        rows.append(
            {
                "ts_code": "000002.SZ",
                "trade_date": d,
                "open": 20.0 + idx,
                "high": 20.5 + idx,
                "low": 19.5 + idx,
                "close": 20.0 + idx,
                "pre_close": 19.5 + idx,
                "change_pct": 1.0,
                "volume": 5000.0,
                "amount": 1e8,
                "turnover_rate": 2.0,
                "adj_factor": 1.0,
            }
        )

    bars_df = pl.DataFrame(rows)
    feat_all = compute_causal_bar_features(bars_df)

    # Verify exact consecutive_up_days at multiple checkpoints
    a_by_d = {
        r["trade_date"]: r
        for r in feat_all.filter(pl.col("ts_code") == "000001.SZ").iter_rows(named=True)
    }
    assert a_by_d[days[0]]["consecutive_up_days"] == 1
    assert a_by_d[days[1]]["consecutive_up_days"] == 2
    assert a_by_d[days[2]]["consecutive_up_days"] == 0  # 0.0 resets streak
    assert a_by_d[days[3]]["consecutive_up_days"] == 0  # None resets streak
    assert a_by_d[days[6]]["consecutive_up_days"] == 3  # days 4,5,6 positive
    assert a_by_d[days[7]]["consecutive_up_days"] == 0  # negative resets streak
    assert a_by_d[days[24]]["consecutive_up_days"] == 5  # days 20..24 positive

    b_last = feat_all.filter((pl.col("ts_code") == "000002.SZ") & (pl.col("trade_date") == days[-1])).row(0, named=True)
    assert b_last["consecutive_up_days"] == len(days)

    # Verify split-day forward-adjusted indicators show smooth uptrend (not a fake -50% crash)
    assert a_by_d[days[16]]["return_5d"] > 0
    assert a_by_d[days[16]]["close_above_ma20"] is True
    assert a_by_d[days[16]]["ma5_above_ma20"] is True

    # Strict zero-lookahead test: radically mutate all bars AFTER cutoff_day and assert cutoff_day features are identical
    cutoff = days[18]
    mutated_df = bars_df.with_columns(
        pl.when(pl.col("trade_date") > cutoff).then(pl.col("close") * 99.0).otherwise(pl.col("close")).alias("close"),
        pl.when(pl.col("trade_date") > cutoff).then(pl.col("high") * 99.0).otherwise(pl.col("high")).alias("high"),
        pl.when(pl.col("trade_date") > cutoff).then(-9.9).otherwise(pl.col("change_pct")).alias("change_pct"),
        pl.when(pl.col("trade_date") > cutoff).then(5.0).otherwise(pl.col("adj_factor")).alias("adj_factor"),
    )
    feat_mut = compute_causal_bar_features(mutated_df)
    orig_cut = feat_all.filter(pl.col("trade_date") == cutoff).sort("ts_code")
    mut_cut = feat_mut.filter(pl.col("trade_date") == cutoff).sort("ts_code")
    assert orig_cut.equals(mut_cut), "Future bar mutation leaked into causal features at cutoff date"

    # Sorted _cache slicing in MarketContext must strictly enforce trade_date <= as_of_date
    sorted_bars = bars_df.sort("trade_date")
    ctx_sorted = MarketContext(tmp_path, as_of_date=cutoff, _cache={"daily_bars": sorted_bars}, _cache_sorted_by_date=True)
    assert ctx_sorted.daily_bars(lookback_days=60)["trade_date"].max() == cutoff
    assert ctx_sorted._raw_cache["daily_bars"]["trade_date"].max() == cutoff
