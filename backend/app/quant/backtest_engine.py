from __future__ import annotations

import gc
import math
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Optional

import polars as pl

from app.core.rules import Board, calc_limit_prices, get_limit_ratio, infer_board
from app.quant.market_context import MarketContext, compute_causal_bar_features
from app.quant.models import (
    BacktestConfig,
    BacktestMetrics,
    BacktestTrade,
    Candidate,
    ConditionGroup,
    EquityPoint,
    MonthlyReturnCell,
    SortSpec,
)
from app.quant.screener_engine import evaluate_condition_strategy, execute_python_select

_INDEX_CODES = {"000300.SH", "000001.SH", "399001.SZ", "399006.SZ", "000688.SH", "899050.BJ", "000905.SH", "000852.SH"}
ProgressCb = Callable[[int, int, str], None]


@dataclass(slots=True)
class _Bar:
    open: float
    high: float
    low: float
    close: float
    pre_close: float
    change_pct: float
    volume: float
    adj_factor: float


@dataclass(slots=True)
class _Position:
    ts_code: str
    name: str
    board: Board
    shares: int
    avg_cost: float
    buy_date: date
    peak_close: float
    last_adj_factor: float
    last_known_close: float
    holding_days_elapsed: int = 0
    pending_sell_reason: Optional[str] = None


def _calc_buy_fee(gross: float, cfg: BacktestConfig) -> float:
    comm = max(cfg.min_commission, gross * cfg.commission_rate)
    transfer = gross * cfg.transfer_fee_rate
    return round(comm + transfer, 2)


def _calc_sell_fee(gross: float, cfg: BacktestConfig) -> float:
    comm = max(cfg.min_commission, gross * cfg.commission_rate)
    stamp = gross * cfg.stamp_duty_rate
    transfer = gross * cfg.transfer_fee_rate
    return round(comm + stamp + transfer, 2)


def _read_slice_table(slice_dir: Path, table: str) -> pl.DataFrame:
    p = slice_dir / f"{table}.parquet"
    return pl.read_parquet(p) if p.exists() else pl.DataFrame()


def _load_slice_cache(slice_dir: Path) -> dict[str, pl.DataFrame]:
    return {
        tbl: _read_slice_table(slice_dir, tbl)
        for tbl in (
            "stocks",
            "daily_bars",
            "daily_valuation_snapshots",
            "dragon_tiger_records",
            "fund_flows",
            "limit_up_items",
            "financial_reports",
        )
    }


def _build_benchmark_series_from_parquet(
    bars_path: Path,
    benchmark_code: str,
    window_days: list[date],
    ma_window: int,
) -> tuple[dict[date, float], dict[date, Optional[float]], bool]:
    """Return (close_by_date, ma_by_date, is_synthetic) strictly causal using streaming Parquet scans."""
    bm_rows = (
        pl.scan_parquet(bars_path)
        .filter(pl.col("ts_code") == benchmark_code)
        .select(["trade_date", "close"])
        .sort("trade_date")
        .collect()
    )
    window_set = set(window_days)
    in_window_count = (
        bm_rows.filter(pl.col("trade_date").is_in(list(window_set))).height if not bm_rows.is_empty() else 0
    )

    if in_window_count >= max(1, min(3, len(window_days))):
        dates = bm_rows["trade_date"].to_list()
        closes = [float(x) for x in bm_rows["close"].to_list()]
        close_map: dict[date, float] = {}
        ma_map: dict[date, Optional[float]] = {}
        for idx, d in enumerate(dates):
            close_map[d] = closes[idx]
            if idx + 1 >= ma_window:
                ma_map[d] = sum(closes[idx - ma_window + 1 : idx + 1]) / ma_window
            else:
                ma_map[d] = None
        return close_map, ma_map, False

    # Synthetic equal-weight universe index fallback (scans only 2 columns from Parquet)
    daily_ret = (
        pl.scan_parquet(bars_path)
        .filter(~pl.col("ts_code").is_in(list(_INDEX_CODES)))
        .select(["trade_date", "change_pct"])
        .group_by("trade_date")
        .agg(pl.col("change_pct").cast(pl.Float64).fill_null(0.0).mean().alias("avg_chg"))
        .sort("trade_date")
        .collect()
    )
    if daily_ret.is_empty():
        return {d: 1.0 for d in window_days}, {d: None for d in window_days}, True

    dates = daily_ret["trade_date"].to_list()
    chgs = [float(x or 0.0) for x in daily_ret["avg_chg"].to_list()]
    nav = 1.0
    closes_syn: list[float] = []
    close_map_syn: dict[date, float] = {}
    ma_map_syn: dict[date, Optional[float]] = {}
    for idx, d in enumerate(dates):
        if idx > 0:
            nav *= max(0.01, 1.0 + chgs[idx] / 100.0)
        closes_syn.append(nav)
        close_map_syn[d] = nav
        if idx + 1 >= ma_window:
            ma_map_syn[d] = sum(closes_syn[idx - ma_window + 1 : idx + 1]) / ma_window
        else:
            ma_map_syn[d] = None
    return close_map_syn, ma_map_syn, True


def _is_ipo_first_5d(
    list_date: Optional[date],
    trade_date: date,
    board: Board,
    trading_days_index: dict[date, int],
) -> bool:
    if list_date is None or trade_date < list_date:
        return False
    # Registration-based IPO 5-day no-limit rules: STAR (since 2019-07-22), ChiNext (since 2020-08-24),
    # BSE (since 2021-11-15), MAIN (since 2023-04-10)
    if board == "CHINEXT" and trade_date < date(2020, 8, 24):
        return False
    if board == "MAIN" and trade_date < date(2023, 4, 10):
        return False
    if (trade_date - list_date).days > 14:
        return False
    list_idx = trading_days_index.get(list_date)
    cur_idx = trading_days_index.get(trade_date)
    if list_idx is not None and cur_idx is not None:
        return (cur_idx - list_idx) < 5
    return (trade_date - list_date).days < 7


def _compute_monthly_returns(equity_curve: list[EquityPoint]) -> list[MonthlyReturnCell]:
    if not equity_curve:
        return []
    grouped: dict[tuple[int, int], list[float]] = {}
    for pt in equity_curve:
        d = date.fromisoformat(pt.trade_date)
        grouped.setdefault((d.year, d.month), []).append(pt.equity)

    cells: list[MonthlyReturnCell] = []
    prev_end_eq: Optional[float] = None
    for ym in sorted(grouped.keys()):
        vals = grouped[ym]
        base = prev_end_eq if prev_end_eq is not None and prev_end_eq > 0 else vals[0]
        ret = ((vals[-1] / base) - 1.0) * 100.0 if base > 0 else 0.0
        cells.append(MonthlyReturnCell(year=ym[0], month=ym[1], return_pct=round(ret, 2)))
        prev_end_eq = vals[-1]
    return cells


def _compute_metrics(
    *,
    equity_curve: list[EquityPoint],
    trades: list[BacktestTrade],
    initial_cash: float,
    final_equity: float,
    total_turnover_amt: float,
    rejected_buys: int,
    deferred_sells: int,
) -> BacktestMetrics:
    if not equity_curve:
        return BacktestMetrics(
            rejected_buys=rejected_buys,
            deferred_sells=deferred_sells,
            final_equity=round(final_equity, 2),
        )

    navs = [pt.equity for pt in equity_curve]
    bms = [pt.benchmark for pt in equity_curve]
    total_ret = (navs[-1] / navs[0] - 1.0) * 100.0 if navs[0] > 0 else 0.0
    bm_ret = (bms[-1] / bms[0] - 1.0) * 100.0 if bms[0] > 0 else 0.0
    excess_alpha = total_ret - bm_ret

    n_days = max(1, len(navs) - 1)
    if navs[-1] > 0 and navs[0] > 0 and n_days >= 1:
        annual_ret = ((navs[-1] / navs[0]) ** (252.0 / n_days) - 1.0) * 100.0
    else:
        annual_ret = total_ret

    # Max drawdown and interval
    peak_nav = navs[0]
    peak_date = equity_curve[0].trade_date
    max_dd = 0.0
    dd_start: Optional[str] = None
    dd_end: Optional[str] = None
    for pt in equity_curve:
        if pt.equity > peak_nav:
            peak_nav = pt.equity
            peak_date = pt.trade_date
        dd = ((pt.equity / peak_nav) - 1.0) * 100.0 if peak_nav > 0 else 0.0
        if dd < max_dd:
            max_dd = dd
            dd_start = peak_date
            dd_end = pt.trade_date

    # Sharpe (daily returns, rf=2% annual)
    daily_rets: list[float] = []
    for i in range(1, len(navs)):
        if navs[i - 1] > 0:
            daily_rets.append(navs[i] / navs[i - 1] - 1.0)
    sharpe = 0.0
    if len(daily_rets) >= 2:
        mean_r = sum(daily_rets) / len(daily_rets)
        rf_daily = 0.02 / 252.0
        var_r = sum((r - mean_r) ** 2 for r in daily_rets) / (len(daily_rets) - 1)
        std_r = math.sqrt(var_r)
        if std_r > 1e-12:
            sharpe = ((mean_r - rf_daily) / std_r) * math.sqrt(252.0)

    calmar = (annual_ret / abs(max_dd)) if abs(max_dd) > 1e-6 else 0.0

    sell_trades = [t for t in trades if t.side == "SELL" and t.pnl_pct is not None]
    wins = [t.pnl_pct for t in sell_trades if (t.pnl_pct or 0.0) > 0]
    losses = [abs(t.pnl_pct or 0.0) for t in sell_trades if (t.pnl_pct or 0.0) <= 0]
    win_rate = (len(wins) / len(sell_trades) * 100.0) if sell_trades else 0.0
    avg_win = (sum(wins) / len(wins)) if wins else 0.0
    avg_loss = (sum(losses) / len(losses)) if losses else 0.0
    pl_ratio = (avg_win / avg_loss) if avg_loss > 1e-6 else (avg_win if avg_win > 0 else 0.0)

    avg_eq = (sum(navs) / len(navs)) * initial_cash
    turnover_pct = (total_turnover_amt / avg_eq * 100.0) if avg_eq > 0 else 0.0

    return BacktestMetrics(
        total_return_pct=round(total_ret, 2),
        annual_return_pct=round(annual_ret, 2),
        benchmark_return_pct=round(bm_ret, 2),
        excess_alpha_pct=round(excess_alpha, 2),
        max_drawdown_pct=round(max_dd, 2),
        max_drawdown_start=dd_start,
        max_drawdown_end=dd_end,
        sharpe_ratio=round(sharpe, 2),
        calmar_ratio=round(calmar, 2),
        win_rate_pct=round(win_rate, 2),
        profit_loss_ratio=round(pl_ratio, 2),
        turnover_rate_pct=round(turnover_pct, 2),
        total_trades=len(trades),
        rejected_buys=rejected_buys,
        deferred_sells=deferred_sells,
        final_equity=round(final_equity, 2),
    )


def _build_date_bounds(df: pl.DataFrame, dates: list[date]) -> dict[date, tuple[int, int]]:
    """Precompute O(1)-lookup half-open [lo, hi) slice bounds on a DataFrame sorted by trade_date."""
    if df.is_empty():
        return {}
    td_col = df["trade_date"]
    bounds: dict[date, tuple[int, int]] = {}
    for d in dates:
        lo = td_col.search_sorted(d, side="left")
        hi = td_col.search_sorted(d, side="right")
        if hi > lo:
            bounds[d] = (lo, hi)
    return bounds


def _scan_date_window(path: Path, start_d: date, end_d: date) -> pl.DataFrame:
    if not path.exists():
        return pl.DataFrame()
    df = (
        pl.scan_parquet(path)
        .filter((pl.col("trade_date") >= start_d) & (pl.col("trade_date") <= end_d))
        .collect()
    )
    if not df.is_empty() and not df["trade_date"].is_sorted():
        df = df.sort("trade_date")
    return df


def _detach_frame(df: pl.DataFrame) -> pl.DataFrame:
    """Copy a small slice into fresh Arrow buffers so its large parent block can be freed immediately."""
    if df.is_empty():
        return df
    return df.select(pl.all().gather(pl.int_range(0, pl.len())))


def run_backtest_from_slices(
    slice_dir: Path,
    strategy: dict[str, Any],
    config: BacktestConfig,
    *,
    progress_cb: Optional[ProgressCb] = None,
) -> dict[str, Any]:
    """Run deterministic A-share daily backtest strictly from exported Parquet slices in bounded memory."""
    slice_path = Path(slice_dir)
    bars_path = slice_path / "daily_bars.parquet"
    if not bars_path.exists():
        raise ValueError("回测区间内缺少日线历史数据，请先同步日线行情")

    all_dates = (
        pl.scan_parquet(bars_path)
        .select("trade_date")
        .unique()
        .sort("trade_date")
        .collect()["trade_date"]
        .to_list()
    )
    if not all_dates:
        raise ValueError("回测区间内缺少日线历史数据，请先同步日线行情")

    stocks_df = _read_slice_table(slice_path, "stocks")
    fin_df = _read_slice_table(slice_path, "financial_reports")

    # Exclude benchmark index from tradable universe unless explicitly listed in stocks
    listed_codes: set[str] = set()
    stock_meta: dict[str, dict[str, Any]] = {}
    if not stocks_df.is_empty():
        meta_cols = [c for c in ("ts_code", "name", "board", "is_st", "list_date") if c in stocks_df.columns]
        for r in stocks_df.select(meta_cols).iter_rows(named=True):
            code = str(r["ts_code"])
            listed_codes.add(code)
            stock_meta[code] = {
                "name": str(r.get("name") or code),
                "board": str(r.get("board") or infer_board(code)),
                "is_st": bool(r.get("is_st") or False),
                "list_date": r.get("list_date"),
            }
    listed_codes_list = list(listed_codes) if listed_codes else None
    index_codes_list = list(_INDEX_CODES)

    trading_days_index = {d: idx for idx, d in enumerate(all_dates)}
    window_days = [d for d in all_dates if config.start_date <= d <= config.end_date]
    if not window_days:
        raise ValueError(f"指定区间 {config.start_date} 至 {config.end_date} 内无有效交易日数据")

    bm_close_map, bm_ma_map, bm_is_synthetic = _build_benchmark_series_from_parquet(
        bars_path, config.benchmark_code, window_days, config.market_timing_ma
    )
    bm_base = bm_close_map.get(window_days[0]) or 1.0

    strat_type = str(strategy.get("strategy_type") or "condition")
    cond_group = ConditionGroup.model_validate(strategy.get("condition_group") or {}) if strat_type == "condition" else ConditionGroup()
    sort_spec = SortSpec.model_validate(strategy.get("sort_spec") or {})
    py_code = str(strategy.get("python_code") or "")
    max_cands = max(int(strategy.get("max_candidates") or 30), config.max_positions * 2)

    val_path = slice_path / "daily_valuation_snapshots.parquet"
    lhb_path = slice_path / "dragon_tiger_records.parquet"
    flow_path = slice_path / "fund_flows.parquet"
    lim_path = slice_path / "limit_up_items.parquet"

    # Carry forward latest valuation snapshot prior to window_days[0] so block streaming preserves exact point-in-time valuations
    carry_val = pl.DataFrame()
    if val_path.exists():
        carry_val = (
            pl.scan_parquet(val_path)
            .filter(pl.col("trade_date") < window_days[0])
            .sort(["ts_code", "trade_date"])
            .group_by("ts_code", maintain_order=False)
            .last()
            .collect()
        )

    cash: float = float(config.initial_cash)
    positions: dict[str, _Position] = {}
    pending_buys: list[Candidate] = []
    next_target_exposure: float = 1.0
    trades: list[BacktestTrade] = []
    equity_curve: list[EquityPoint] = []
    rejected_buys = 0
    deferred_sells = 0
    total_turnover_amt = 0.0
    peak_nav = 1.0

    total_days = len(window_days)
    progress_stride = max(1, total_days // 20)
    last_tech_frame: Optional[pl.DataFrame] = None

    # Stream the backtest in bounded trading-day blocks so peak RAM stays O(1) regardless of multi-year span
    block_size = 60 if strat_type == "python" else 80
    warmup_calendar_days = 365 if strat_type == "python" else 240

    for block_start_idx in range(0, total_days, block_size):
        block_days = window_days[block_start_idx : block_start_idx + block_size]
        block_start = block_days[0]
        block_end = block_days[-1]
        warmup_start = block_start - timedelta(days=warmup_calendar_days)

        bars_lf = pl.scan_parquet(bars_path).filter(
            (pl.col("trade_date") >= warmup_start) & (pl.col("trade_date") <= block_end)
        )
        if listed_codes_list is not None:
            bars_lf = bars_lf.filter(pl.col("ts_code").is_in(listed_codes_list))
        else:
            bars_lf = bars_lf.filter(~pl.col("ts_code").is_in(index_codes_list))
        block_bars = bars_lf.collect()

        block_tech_df = compute_causal_bar_features(
            block_bars,
            start_date=block_start,
            end_date=block_end,
        )

        screener_cache: dict[str, pl.DataFrame] = {
            "stocks": stocks_df,
            "financial_reports": fin_df,
        }
        if strat_type == "python":
            screener_cache["daily_bars"] = (
                block_bars
                if block_bars.is_empty() or block_bars["trade_date"].is_sorted()
                else block_bars.sort("trade_date")
            )
        else:
            screener_cache["daily_bars"] = pl.DataFrame()
        del block_bars

        if not block_tech_df.is_empty() and not block_tech_df["trade_date"].is_sorted():
            block_tech_df = block_tech_df.sort("trade_date")
        tech_day_bounds = _build_date_bounds(block_tech_df, block_days)

        block_val_df = pl.DataFrame()
        if val_path.exists():
            b_val = _scan_date_window(val_path, block_start, block_end)
            if not carry_val.is_empty() and not b_val.is_empty():
                block_val_df = pl.concat([carry_val, b_val], how="vertical")
            elif not b_val.is_empty():
                block_val_df = b_val
            else:
                block_val_df = carry_val
            if not block_val_df.is_empty() and not block_val_df["trade_date"].is_sorted():
                block_val_df = block_val_df.sort("trade_date")
        screener_cache["daily_valuation_snapshots"] = block_val_df
        val_has_st = not block_val_df.is_empty() and "is_st" in block_val_df.columns
        val_day_bounds = _build_date_bounds(block_val_df, block_days) if val_has_st else {}

        aux_start = block_start - timedelta(days=30)
        screener_cache["dragon_tiger_records"] = _scan_date_window(lhb_path, aux_start, block_end)
        screener_cache["fund_flows"] = _scan_date_window(flow_path, aux_start, block_end)
        screener_cache["limit_up_items"] = _scan_date_window(lim_path, aux_start, block_end)

        for local_idx, d in enumerate(block_days):
            day_idx = block_start_idx + local_idx
            day_tech_slice: Optional[pl.DataFrame] = None
            bounds = tech_day_bounds.get(d)
            if bounds is not None:
                lo, hi = bounds
                day_tech_slice = block_tech_df.slice(lo, hi - lo)
                last_tech_frame = day_tech_slice

            # Extract execution bars and historical ST flags only for active positions and pending buys
            day_bars: dict[str, _Bar] = {}
            day_hist_st: dict[str, bool] = {}
            needed_codes = set(positions.keys()) | {c.ts_code for c in pending_buys}
            if needed_codes:
                needed_list = list(needed_codes)
                if day_tech_slice is not None:
                    sub = day_tech_slice.filter(pl.col("ts_code").is_in(needed_list))
                    for code, op, hi_px, lo_px, cl, pc, chg, vol, adj in sub.select(
                        ["ts_code", "open", "high", "low", "close", "pre_close", "change_pct", "volume", "adj_factor"]
                    ).iter_rows():
                        day_bars[str(code)] = _Bar(
                            open=float(op),
                            high=float(hi_px),
                            low=float(lo_px),
                            close=float(cl),
                            pre_close=float(pc or op),
                            change_pct=float(chg or 0.0),
                            volume=float(vol or 0.0),
                            adj_factor=float(adj or 1.0),
                        )
                if val_has_st:
                    v_bounds = val_day_bounds.get(d)
                    if v_bounds is not None:
                        vlo, vhi = v_bounds
                        vsub = (
                            block_val_df.slice(vlo, vhi - vlo)
                            .filter(pl.col("ts_code").is_in(needed_list) & pl.col("is_st").is_not_null())
                            .select(["ts_code", "is_st"])
                        )
                        for code, is_st in vsub.iter_rows():
                            day_hist_st[str(code)] = bool(is_st)

            # --- Step A: Morning corporate action / split adjustment ---
            for pos in positions.values():
                bar = day_bars.get(pos.ts_code)
                if bar is None or bar.adj_factor <= 0 or pos.last_adj_factor <= 0:
                    continue
                ratio = bar.adj_factor / pos.last_adj_factor
                if abs(ratio - 1.0) > 1e-6:
                    if ratio >= 1.05 or ratio <= 0.95:
                        pos.shares = max(100, int(round(pos.shares * ratio)))
                        pos.avg_cost = pos.avg_cost / ratio
                        pos.peak_close = pos.peak_close / ratio
                    elif ratio > 1.0:
                        # Cash dividend credited directly to cash
                        cash += (ratio - 1.0) * pos.shares * bar.pre_close
                    pos.last_adj_factor = bar.adj_factor

            # --- Step B: Morning open sells (strict T+1, suspension skip, limit-down deferral) ---
            for code in list(positions.keys()):
                pos = positions[code]
                if not pos.pending_sell_reason:
                    continue
                if d <= pos.buy_date:
                    # Strict T+1: cannot sell on purchase date
                    continue
                bar = day_bars.get(code)
                if bar is None or bar.volume <= 0:
                    # Suspended: keep pending sell for next tradable day
                    continue
                meta = stock_meta.get(code, {})
                board: Board = meta.get("board") or infer_board(code)  # type: ignore[assignment]
                is_st_d = day_hist_st.get(code, bool(meta.get("is_st", False)))
                ipo_5d = _is_ipo_first_5d(meta.get("list_date"), d, board, trading_days_index)
                ratio = get_limit_ratio(board, is_st_d, d, ipo_5d)
                _, limit_down = calc_limit_prices(bar.pre_close, ratio)
                if limit_down is not None and bar.open <= limit_down + 1e-4 and bar.high <= limit_down + 1e-4:
                    deferred_sells += 1
                    continue

                fill_px = max(0.01, bar.open * (1.0 - config.slippage_bps / 10000.0))
                gross = fill_px * pos.shares
                fee = _calc_sell_fee(gross, config)
                cash += gross - fee
                total_turnover_amt += gross
                pnl_pct = ((fill_px - pos.avg_cost) / pos.avg_cost * 100.0) if pos.avg_cost > 0 else 0.0
                trades.append(
                    BacktestTrade(
                        trade_date=d.isoformat(),
                        ts_code=code,
                        name=pos.name,
                        side="SELL",
                        price=round(fill_px, 3),
                        shares=pos.shares,
                        amount=round(gross, 2),
                        fee=fee,
                        pnl_pct=round(pnl_pct, 2),
                        reason=pos.pending_sell_reason,
                    )
                )
                del positions[code]

            # --- Step C: Morning open buys (100-share lots, suspension skip, limit-up rejection) ---
            if pending_buys and next_target_exposure > 0 and len(positions) < config.max_positions:
                # Estimate morning equity
                pos_val = sum(
                    p.shares * (day_bars[p.ts_code].open if p.ts_code in day_bars else p.last_known_close)
                    for p in positions.values()
                )
                morning_eq = cash + pos_val
                target_invested = morning_eq * next_target_exposure
                buy_budget_total = max(0.0, min(cash, target_invested - pos_val))
                open_slots = config.max_positions - len(positions)

                eligible: list[Candidate] = [c for c in pending_buys if c.ts_code not in positions]
                if buy_budget_total > 0 and eligible:
                    # Compute per-slot weights for up to open_slots candidates
                    selected_cands = eligible[: max(open_slots * 2, open_slots)]
                    raw_weights: dict[str, float] = {}
                    if config.position_sizing == "SCORE_WEIGHTED":
                        top_slice = selected_cands[:open_slots]
                        min_s = min((c.score for c in top_slice), default=0.0)
                        shifted = [(c.ts_code, max(0.1, c.score - min_s + 1.0)) for c in top_slice]
                        w_sum = sum(w for _, w in shifted) or 1.0
                        raw_weights = {code: w / w_sum for code, w in shifted}

                    filled_slots = 0
                    for cand in selected_cands:
                        if filled_slots >= open_slots or cash <= 0:
                            break
                        code = cand.ts_code
                        bar = day_bars.get(code)
                        if bar is None or bar.volume <= 0:
                            continue
                        meta = stock_meta.get(code, {})
                        board = meta.get("board") or infer_board(code)  # type: ignore[assignment]
                        is_st_d = day_hist_st.get(code, bool(meta.get("is_st", False)))
                        ipo_5d = _is_ipo_first_5d(meta.get("list_date"), d, board, trading_days_index)
                        ratio = get_limit_ratio(board, is_st_d, d, ipo_5d)
                        limit_up, _ = calc_limit_prices(bar.pre_close, ratio)
                        if limit_up is not None and bar.open >= limit_up - 1e-4 and bar.low >= limit_up - 1e-4:
                            rejected_buys += 1
                            continue

                        fill_px = bar.open * (1.0 + config.slippage_bps / 10000.0)
                        if fill_px <= 0:
                            continue
                        rem_slots = max(1, open_slots - filled_slots)
                        slot_budget = (
                            buy_budget_total * raw_weights[code]
                            if code in raw_weights
                            else (min(cash, buy_budget_total) / rem_slots)
                        )
                        slot_budget = min(slot_budget, cash)
                        # Reserve commission + transfer fee
                        est_fee_mult = 1.0 + config.commission_rate + config.transfer_fee_rate
                        usable = max(0.0, slot_budget - config.min_commission)
                        lots = int(usable // (fill_px * 100.0 * est_fee_mult))
                        shares = lots * 100
                        while shares >= 100:
                            gross = fill_px * shares
                            fee = _calc_buy_fee(gross, config)
                            if gross + fee <= cash + 1e-6:
                                break
                            shares -= 100
                        if shares < 100:
                            continue

                        gross = fill_px * shares
                        fee = _calc_buy_fee(gross, config)
                        cash -= gross + fee
                        total_turnover_amt += gross
                        positions[code] = _Position(
                            ts_code=code,
                            name=str(meta.get("name") or cand.name or code),
                            board=board,
                            shares=shares,
                            avg_cost=fill_px,
                            buy_date=d,
                            peak_close=bar.close,
                            last_adj_factor=bar.adj_factor,
                            last_known_close=bar.close,
                            holding_days_elapsed=0,
                        )
                        trades.append(
                            BacktestTrade(
                                trade_date=d.isoformat(),
                                ts_code=code,
                                name=positions[code].name,
                                side="BUY",
                                price=round(fill_px, 3),
                                shares=shares,
                                amount=round(gross, 2),
                                fee=fee,
                                pnl_pct=None,
                                reason="信号买入",
                            )
                        )
                        filled_slots += 1
            pending_buys = []

            # --- Step D: Market close valuation & signal generation for T+1 ---
            close_pos_val = 0.0
            for pos in positions.values():
                bar = day_bars.get(pos.ts_code)
                if bar is not None:
                    pos.last_known_close = bar.close
                    if bar.close > pos.peak_close:
                        pos.peak_close = bar.close
                if d > pos.buy_date:
                    pos.holding_days_elapsed += 1
                close_pos_val += pos.shares * pos.last_known_close

            total_equity = cash + close_pos_val
            nav = total_equity / config.initial_cash if config.initial_cash > 0 else 1.0
            if nav > peak_nav:
                peak_nav = nav
            dd_pct = ((nav / peak_nav) - 1.0) * 100.0 if peak_nav > 0 else 0.0
            bm_nav = (bm_close_map.get(d, bm_base) / bm_base) if bm_base > 0 else 1.0
            exposure_pct = (close_pos_val / total_equity * 100.0) if total_equity > 0 else 0.0
            equity_curve.append(
                EquityPoint(
                    trade_date=d.isoformat(),
                    equity=round(nav, 6),
                    benchmark=round(bm_nav, 6),
                    drawdown_pct=round(dd_pct, 2),
                    exposure_pct=round(exposure_pct, 1),
                )
            )

            # Last day doesn't need next-day signals
            if day_idx < total_days - 1:
                # 1. Market timing check at close of day d
                next_target_exposure = 1.0
                if config.market_timing_enabled:
                    bm_c = bm_close_map.get(d)
                    bm_ma = bm_ma_map.get(d)
                    if bm_c is not None and bm_ma is not None and bm_c < bm_ma:
                        if config.market_timing_action == "EMPTY":
                            next_target_exposure = 0.0
                            for pos in positions.values():
                                if not pos.pending_sell_reason:
                                    pos.pending_sell_reason = f"大盘跌破MA{config.market_timing_ma}空仓避险"
                        else:
                            next_target_exposure = 0.5
                            max_half = max(1, config.max_positions // 2)
                            active_held = [p for p in positions.values() if not p.pending_sell_reason]
                            if len(active_held) > max_half:
                                active_held.sort(key=lambda p: (p.last_known_close / p.avg_cost) if p.avg_cost > 0 else 0.0)
                                for p in active_held[: len(active_held) - max_half]:
                                    p.pending_sell_reason = f"大盘跌破MA{config.market_timing_ma}降半仓"

                # 2. Individual stop-loss / take-profit / trailing-stop at close of day d
                for pos in positions.values():
                    if pos.pending_sell_reason:
                        continue
                    ret = (pos.last_known_close / pos.avg_cost - 1.0) if pos.avg_cost > 0 else 0.0
                    if config.stop_loss_pct is not None and ret <= -config.stop_loss_pct:
                        pos.pending_sell_reason = f"触及止损({ret * 100:.1f}%)"
                    elif config.take_profit_pct is not None and ret >= config.take_profit_pct:
                        pos.pending_sell_reason = f"触及止盈(+{ret * 100:.1f}%)"
                    elif config.trailing_stop_pct is not None and pos.peak_close > 0:
                        pullback = pos.last_known_close / pos.peak_close - 1.0
                        if pullback <= -config.trailing_stop_pct:
                            pos.pending_sell_reason = f"触及移动止盈回撤({pullback * 100:.1f}%)"

                # 3. Rebalance & stateless strategy evaluation strictly at as_of_date = d
                next_d = window_days[day_idx + 1]
                if config.rebalance_freq == "DAILY":
                    is_rebalance = True
                elif config.rebalance_freq == "WEEKLY":
                    is_rebalance = day_idx == 0 or (next_d.isocalendar()[:2] != d.isocalendar()[:2])
                else:
                    is_rebalance = (day_idx % config.holding_days) == 0

                active_positions = [p for p in positions.values() if not p.pending_sell_reason]
                has_matured_holding = config.rebalance_freq == "EVERY_N_DAYS" and any(
                    p.holding_days_elapsed >= config.holding_days for p in active_positions
                )
                need_eval = next_target_exposure > 0 and (
                    is_rebalance or has_matured_holding or len(active_positions) < config.max_positions
                )
                candidates: list[Candidate] = []
                if need_eval:
                    pre_tech = day_tech_slice if day_tech_slice is not None else last_tech_frame
                    ctx = MarketContext(
                        slice_path,
                        as_of_date=d,
                        _cache=screener_cache,
                        _cache_sorted_by_date=True,
                        _precomputed_tech=pre_tech,
                    )
                    if strat_type == "python":
                        candidates = execute_python_select(ctx, py_code, max_candidates=max_cands)
                    else:
                        candidates = evaluate_condition_strategy(ctx, cond_group, sort_spec, max_candidates=max_cands)

                top_codes = {c.ts_code for c in candidates[: config.max_positions]}
                # Rotate out positions that completed holding period (or dropped off top list on rebalance)
                for pos in active_positions:
                    if config.rebalance_freq == "DAILY" and pos.ts_code not in top_codes:
                        pos.pending_sell_reason = "日度调仓轮出"
                    elif config.rebalance_freq == "WEEKLY" and is_rebalance and pos.ts_code not in top_codes:
                        pos.pending_sell_reason = "周度调仓轮出"
                    elif (
                        config.rebalance_freq == "EVERY_N_DAYS"
                        and pos.holding_days_elapsed >= config.holding_days
                        and pos.ts_code not in top_codes
                    ):
                        pos.pending_sell_reason = f"持股满{config.holding_days}日轮出"

                if next_target_exposure > 0 and candidates:
                    pending_buys = candidates

            if progress_cb is not None and (day_idx % progress_stride == 0 or day_idx == total_days - 1):
                progress_cb(day_idx + 1, total_days, d.isoformat())

        # Carry forward compact single-row-per-stock valuation & detached last tech frame, then free block buffers
        if not block_val_df.is_empty():
            carry_val = _detach_frame(block_val_df.unique(subset=["ts_code"], keep="last"))
        if last_tech_frame is not None:
            last_tech_frame = _detach_frame(last_tech_frame)
        del block_tech_df, block_val_df, screener_cache
        gc.collect()

    final_equity = cash + sum(p.shares * p.last_known_close for p in positions.values())
    metrics = _compute_metrics(
        equity_curve=equity_curve,
        trades=trades,
        initial_cash=config.initial_cash,
        final_equity=final_equity,
        total_turnover_amt=total_turnover_amt,
        rejected_buys=rejected_buys,
        deferred_sells=deferred_sells,
    )
    monthly = _compute_monthly_returns(equity_curve)

    return {
        "benchmark_is_synthetic": bm_is_synthetic,
        "metrics": metrics.model_dump(mode="json"),
        "equity_curve": [pt.model_dump(mode="json") for pt in equity_curve],
        "monthly_returns": [m.model_dump(mode="json") for m in monthly],
        "trades": [t.model_dump(mode="json") for t in trades],
    }
