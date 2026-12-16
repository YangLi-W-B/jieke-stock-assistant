from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Optional

import polars as pl

from app.core.calendar import TradingCalendar


def _is_sorted_by_code_date(df: pl.DataFrame) -> bool:
    if df.height <= 1:
        return True
    if not df["ts_code"].is_sorted():
        return False
    out_of_order = df.select(
        (
            (pl.col("ts_code") == pl.col("ts_code").shift(1))
            & (pl.col("trade_date") < pl.col("trade_date").shift(1))
        ).any()
    ).item()
    return not bool(out_of_order)


def _compute_causal_bar_features_chunk(
    bars: pl.DataFrame,
    *,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    only_latest: bool = False,
) -> pl.DataFrame:
    """Compute strictly causal forward-adjusted technical features on bars sorted by (ts_code, trade_date)."""
    cols = set(bars.columns)
    raw_adj = (
        pl.col("adj_factor").cast(pl.Float64).fill_null(1.0)
        if "adj_factor" in cols
        else pl.lit(1.0, dtype=pl.Float64)
    )
    open_expr = pl.col("open").cast(pl.Float64) if "open" in cols else pl.col("close").cast(pl.Float64)
    high_expr = pl.col("high").cast(pl.Float64) if "high" in cols else pl.col("close").cast(pl.Float64)
    low_expr = pl.col("low").cast(pl.Float64) if "low" in cols else pl.col("close").cast(pl.Float64)
    pre_close_expr = pl.col("pre_close").cast(pl.Float64) if "pre_close" in cols else open_expr
    chg_expr = pl.col("change_pct").cast(pl.Float64) if "change_pct" in cols else pl.lit(0.0, dtype=pl.Float64)
    vol_expr = pl.col("volume").cast(pl.Float64) if "volume" in cols else pl.lit(0.0, dtype=pl.Float64)
    amt_expr = pl.col("amount").cast(pl.Float64) if "amount" in cols else pl.lit(None, dtype=pl.Float64)
    turn_expr = pl.col("turnover_rate").cast(pl.Float64) if "turnover_rate" in cols else pl.lit(None, dtype=pl.Float64)

    # Scale OHLC by cumulative adj_factor; dividing linear indicators by each row's own adj_factor
    # produces the exact point-in-time forward-adjusted values at that row's trade_date with zero lookahead.
    work = (
        bars.with_columns(
            pl.when(raw_adj > 0).then(raw_adj).otherwise(1.0).alias("_adj"),
            pl.int_range(1, pl.len() + 1).over("ts_code").alias("_bar_count"),
            vol_expr.fill_null(0.0).alias("_vol"),
            amt_expr.alias("_amt"),
            chg_expr.alias("_chg"),
        )
        .with_columns(
            (pl.col("close").cast(pl.Float64) * pl.col("_adj")).alias("_rc"),
            (high_expr * pl.col("_adj")).alias("_rh"),
            pl.when(~((pl.col("_chg") > 0).fill_null(False)))
            .then(pl.col("_bar_count"))
            .otherwise(None)
            .forward_fill()
            .fill_null(0)
            .over("ts_code")
            .alias("_last_non_up"),
        )
        .with_columns(
            pl.col("_rc").rolling_mean(5, min_samples=1).over("ts_code").alias("_rma5"),
            pl.col("_rc").rolling_mean(10, min_samples=1).over("ts_code").alias("_rma10"),
            pl.col("_rc").rolling_mean(20, min_samples=1).over("ts_code").alias("_rma20"),
            pl.col("_rc").rolling_mean(60, min_samples=1).over("ts_code").alias("_rma60"),
            pl.col("_rh").shift(1).rolling_max(20, min_samples=5).over("ts_code").alias("_r_prev20h"),
            pl.col("_vol").shift(1).rolling_mean(5, min_samples=1).over("ts_code").alias("_prev_5d_vol"),
            pl.col("_rc").shift(5).over("ts_code").alias("_rc5"),
            pl.col("_rc").shift(20).over("ts_code").alias("_rc20"),
            (pl.col("_rc") - pl.col("_rc").shift(1).over("ts_code")).alias("_rdiff"),
            pl.col("_rc").ewm_mean(span=12, adjust=False).over("ts_code").alias("_rema12"),
            pl.col("_rc").ewm_mean(span=26, adjust=False).over("ts_code").alias("_rema26"),
        )
        .with_columns(
            (pl.col("_rema12") - pl.col("_rema26")).alias("_rdif"),
            pl.when(pl.col("_rdiff") > 0).then(pl.col("_rdiff")).otherwise(0.0).alias("_rgain"),
            pl.when(pl.col("_rdiff") < 0).then(-pl.col("_rdiff")).otherwise(0.0).alias("_rloss"),
        )
        .with_columns(
            pl.col("_rdif").ewm_mean(span=9, adjust=False).over("ts_code").alias("_rdea"),
            pl.col("_rgain").rolling_mean(14, min_samples=3).over("ts_code").alias("_ravg_gain"),
            pl.col("_rloss").rolling_mean(14, min_samples=3).over("ts_code").alias("_ravg_loss"),
        )
    )

    if only_latest:
        work = work.group_by("ts_code", maintain_order=True).last()
    else:
        if start_date is not None:
            work = work.filter(pl.col("trade_date") >= start_date)
        if end_date is not None:
            work = work.filter(pl.col("trade_date") <= end_date)

    return work.select(
        "ts_code",
        "trade_date",
        open_expr.alias("open"),
        high_expr.alias("high"),
        low_expr.alias("low"),
        pl.col("close").cast(pl.Float64).alias("close"),
        pre_close_expr.alias("pre_close"),
        pl.col("_chg").alias("change_pct"),
        vol_expr.alias("volume"),
        pl.col("_amt").alias("amount"),
        turn_expr.alias("turnover_rate"),
        pl.col("_adj").alias("adj_factor"),
        (pl.col("_rma5") / pl.col("_adj")).alias("ma5"),
        (pl.col("_rma10") / pl.col("_adj")).alias("ma10"),
        (pl.col("_rma20") / pl.col("_adj")).alias("ma20"),
        (pl.col("_rma60") / pl.col("_adj")).alias("ma60"),
        (pl.col("_amt") / 1e8).round(4).alias("amount_yi"),
        pl.when((pl.col("_prev_5d_vol").is_not_null()) & (pl.col("_prev_5d_vol") > 0))
        .then((pl.col("_vol") / pl.col("_prev_5d_vol")).round(3))
        .otherwise(None)
        .alias("volume_ratio_5d"),
        pl.when((pl.col("_rc5").is_not_null()) & (pl.col("_rc5") > 0))
        .then(((pl.col("_rc") / pl.col("_rc5") - 1.0) * 100.0).round(2))
        .otherwise(None)
        .alias("return_5d"),
        pl.when((pl.col("_rc20").is_not_null()) & (pl.col("_rc20") > 0))
        .then(((pl.col("_rc") / pl.col("_rc20") - 1.0) * 100.0).round(2))
        .otherwise(None)
        .alias("return_20d"),
        ((pl.col("_bar_count") >= 5) & pl.col("_r_prev20h").is_not_null() & (pl.col("_rc") >= pl.col("_r_prev20h")))
        .alias("breakout_20d_high"),
        (pl.col("_rma5") > pl.col("_rma20")).alias("ma5_above_ma20"),
        (pl.col("_rma20") > pl.col("_rma60")).alias("ma20_above_ma60"),
        (pl.col("_rc") >= pl.col("_rma10")).alias("close_above_ma10"),
        (pl.col("_rc") >= pl.col("_rma20")).alias("close_above_ma20"),
        (((pl.col("_rdif") - pl.col("_rdea")) * 2.0) / pl.col("_adj")).round(4).alias("macd_hist"),
        pl.when(pl.col("_ravg_loss").is_null() | (pl.col("_ravg_loss") == 0))
        .then(pl.when(pl.col("_ravg_gain").fill_null(0.0) > 0).then(100.0).otherwise(50.0))
        .otherwise((100.0 - 100.0 / (1.0 + pl.col("_ravg_gain") / pl.col("_ravg_loss"))).round(2))
        .alias("rsi14"),
        (pl.col("_bar_count") - pl.col("_last_non_up")).cast(pl.Int64).fill_null(0).alias("consecutive_up_days"),
    )


def compute_causal_bar_features(
    bars: pl.DataFrame,
    *,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    only_latest: bool = False,
) -> pl.DataFrame:
    """Compute point-in-time causal technical features in bounded-memory stock chunks."""
    if bars.is_empty():
        return pl.DataFrame()
    sorted_bars = bars if _is_sorted_by_code_date(bars) else bars.sort(["ts_code", "trade_date"])
    n = sorted_bars.height
    if n <= 600_000:
        return _compute_causal_bar_features_chunk(
            sorted_bars,
            start_date=start_date,
            end_date=end_date,
            only_latest=only_latest,
        )

    ts_col = sorted_bars["ts_code"]
    n_chunks = min(16, max(2, (n + 499_999) // 500_000))
    chunks: list[pl.DataFrame] = []
    start_idx = 0
    for i in range(1, n_chunks + 1):
        if i == n_chunks:
            end_idx = n
        else:
            target = (n * i) // n_chunks
            if target <= start_idx:
                continue
            end_idx = ts_col.search_sorted(ts_col[target], side="right")
        if end_idx > start_idx:
            sub = sorted_bars.slice(start_idx, end_idx - start_idx)
            start_idx = end_idx
            chunks.append(
                _compute_causal_bar_features_chunk(
                    sub,
                    start_date=start_date,
                    end_date=end_date,
                    only_latest=only_latest,
                )
            )
    if not chunks:
        return pl.DataFrame()
    return pl.concat(chunks, how="vertical")


class MarketContext:
    """Read-only point-in-time Parquet slice context enforcing strict trade_date <= as_of_date (zero lookahead)."""

    pl = pl

    def __init__(
        self,
        slice_dir: Path,
        as_of_date: date,
        *,
        _cache: Optional[dict[str, pl.DataFrame]] = None,
        include_current_snapshots: bool = True,
        _cache_sorted_by_date: bool = False,
        _precomputed_tech: Optional[pl.DataFrame] = None,
    ) -> None:
        self._slice_dir = Path(slice_dir)
        self.as_of_date = as_of_date
        self._include_current_snapshots = include_current_snapshots
        # Strictly enforce point-in-time cutoff on every cached dated table so no future row is ever exposed
        filtered_cache: dict[str, pl.DataFrame] = {}
        sorted_tables: set[str] = set()
        if _cache is not None:
            for tbl, df in _cache.items():
                if not df.is_empty() and "trade_date" in df.columns:
                    if _cache_sorted_by_date:
                        hi = df["trade_date"].search_sorted(as_of_date, side="right")
                        filtered_cache[tbl] = df.slice(0, hi)
                        sorted_tables.add(tbl)
                    else:
                        filtered_cache[tbl] = df.filter(pl.col("trade_date") <= as_of_date)
                else:
                    filtered_cache[tbl] = df
        self._raw_cache: dict[str, pl.DataFrame] = filtered_cache
        self._sorted_tables: set[str] = sorted_tables
        self._precomputed_tech: Optional[pl.DataFrame] = _precomputed_tech
        self._features_cache: Optional[pl.DataFrame] = None

    def _load_raw(self, table: str) -> pl.DataFrame:
        if table in self._raw_cache:
            return self._raw_cache[table]
        path = self._slice_dir / f"{table}.parquet"
        if not path.exists():
            df = pl.DataFrame()
        else:
            df = pl.read_parquet(path)
            if not df.is_empty() and "trade_date" in df.columns:
                df = df.filter(pl.col("trade_date") <= self.as_of_date)
        self._raw_cache[table] = df
        return df

    def _slice_lookback(self, table: str, min_d: date) -> pl.DataFrame:
        df = self._load_raw(table)
        if df.is_empty():
            return df
        if table in self._sorted_tables:
            lo = df["trade_date"].search_sorted(min_d, side="left")
            return df.slice(lo, df.height - lo)
        return df.filter((pl.col("trade_date") <= self.as_of_date) & (pl.col("trade_date") >= min_d))

    @property
    def stocks(self) -> pl.DataFrame:
        return self._load_raw("stocks")

    def daily_bars(self, lookback_days: int = 120) -> pl.DataFrame:
        min_d = self.as_of_date - timedelta(days=max(1, int(lookback_days * 1.6)) + 10)
        return self._slice_lookback("daily_bars", min_d)

    def valuations(self) -> pl.DataFrame:
        df = self._load_raw("daily_valuation_snapshots")
        if df.is_empty() or "daily_valuation_snapshots" in self._sorted_tables:
            return df
        return df.filter(pl.col("trade_date") <= self.as_of_date)

    def dragon_tiger(self, lookback_days: int = 10) -> pl.DataFrame:
        min_d = self.as_of_date - timedelta(days=max(1, lookback_days))
        return self._slice_lookback("dragon_tiger_records", min_d)

    def fund_flows(self, lookback_days: int = 10) -> pl.DataFrame:
        min_d = self.as_of_date - timedelta(days=max(1, lookback_days))
        return self._slice_lookback("fund_flows", min_d)

    def limit_ups(self, lookback_days: int = 5) -> pl.DataFrame:
        min_d = self.as_of_date - timedelta(days=max(1, lookback_days))
        return self._slice_lookback("limit_up_items", min_d)

    def financials(self) -> pl.DataFrame:
        if not self._include_current_snapshots:
            return pl.DataFrame()
        return self._load_raw("financial_reports")

    def features_frame(self) -> pl.DataFrame:
        """Compute point-in-time forward-adjusted technical & multi-table feature snapshot per stock."""
        if self._features_cache is not None:
            return self._features_cache

        stocks_df = self.stocks
        if self._precomputed_tech is not None:
            feat = self._precomputed_tech
            if feat.is_empty():
                self._features_cache = pl.DataFrame()
                return self._features_cache
            latest_market_date = feat["trade_date"].max()
            if latest_market_date is not None:
                feat = feat.filter(
                    (pl.col("trade_date") == latest_market_date) & (pl.col("volume").fill_null(0.0) > 0)
                )
        else:
            bars = self.daily_bars(lookback_days=140)
            if bars.is_empty():
                self._features_cache = pl.DataFrame()
                return self._features_cache
            latest = compute_causal_bar_features(bars, only_latest=True)
            latest_market_date = latest["trade_date"].max()
            # Filter out stale/suspended stocks whose last bar predates the active market date
            if latest_market_date is not None:
                feat = latest.filter(
                    (pl.col("trade_date") == latest_market_date) & (pl.col("volume").fill_null(0.0) > 0)
                )
            else:
                feat = latest

        # Expose forward-adjusted OHLC aliases on the single-day snapshot without duplicating 3 columns across multi-year slices
        if not feat.is_empty() and "adj_close" not in feat.columns:
            feat = feat.with_columns(
                pl.col("close").alias("adj_close"),
                pl.col("high").alias("adj_high"),
                pl.col("low").alias("adj_low"),
            )

        # Join static stock metadata
        if not stocks_df.is_empty():
            s_cols = [
                c
                for c in ["ts_code", "name", "board", "industry", "concepts_json", "is_st", "pe_ttm", "total_mv"]
                if c in stocks_df.columns
            ]
            s_clean = stocks_df.select(s_cols).with_columns(
                pl.col("concepts_json").cast(pl.Utf8).replace("", None).replace("[]", None).alias("concepts")
                if "concepts_json" in s_cols
                else pl.lit(None, dtype=pl.Utf8).alias("concepts"),
                pl.col("pe_ttm").cast(pl.Float64).alias("latest_pe_ttm")
                if "pe_ttm" in s_cols
                else pl.lit(None, dtype=pl.Float64).alias("latest_pe_ttm"),
                (pl.col("total_mv").cast(pl.Float64) / 1e8).round(2).alias("latest_total_mv_yi")
                if "total_mv" in s_cols
                else pl.lit(None, dtype=pl.Float64).alias("latest_total_mv_yi"),
            )
            drop_cols = [c for c in ["concepts_json", "pe_ttm", "total_mv"] if c in s_clean.columns]
            if drop_cols:
                s_clean = s_clean.drop(drop_cols)
            feat = feat.join(s_clean, on="ts_code", how="left")
        else:
            feat = feat.with_columns(
                pl.col("ts_code").alias("name"),
                pl.lit("MAIN").alias("board"),
                pl.lit(None, dtype=pl.Utf8).alias("industry"),
                pl.lit(None, dtype=pl.Utf8).alias("concepts"),
                pl.lit(None, dtype=pl.Boolean).alias("is_st"),
                pl.lit(None, dtype=pl.Float64).alias("latest_pe_ttm"),
                pl.lit(None, dtype=pl.Float64).alias("latest_total_mv_yi"),
            )

        if not self._include_current_snapshots:
            feat = feat.with_columns(
                pl.lit(None, dtype=pl.Utf8).alias("concepts"),
                pl.lit(None, dtype=pl.Utf8).alias("industry"),
                pl.lit(None, dtype=pl.Float64).alias("latest_pe_ttm"),
                pl.lit(None, dtype=pl.Float64).alias("latest_total_mv_yi"),
            )
        elif "industry" in feat.columns:
            feat = feat.with_columns(pl.col("industry").replace("", None))

        # Optional point-in-time historical valuation snapshots
        val_df = self.valuations()
        if not val_df.is_empty():
            if "daily_valuation_snapshots" in self._sorted_tables and latest_market_date is not None:
                vlo = val_df["trade_date"].search_sorted(latest_market_date, side="left")
                day_val = val_df.slice(vlo, val_df.height - vlo).unique(subset=["ts_code"], keep="last")
                if feat.join(day_val.select("ts_code"), on="ts_code", how="anti").is_empty():
                    val_latest = day_val
                else:
                    val_latest = val_df.unique(subset=["ts_code"], keep="last")
            elif "daily_valuation_snapshots" in self._sorted_tables:
                val_latest = val_df.unique(subset=["ts_code"], keep="last")
            else:
                val_latest = val_df.sort(["ts_code", "trade_date"]).group_by("ts_code", maintain_order=False).last()
            val_sel = val_latest.select(
                "ts_code",
                pl.col("pe_ttm").cast(pl.Float64).alias("hist_pe_ttm"),
                pl.col("pb").cast(pl.Float64).alias("hist_pb"),
                (pl.col("total_mv").cast(pl.Float64) / 1e8).round(2).alias("hist_total_mv_yi"),
                pl.col("is_st").cast(pl.Boolean).alias("_hist_is_st"),
            )
            feat = feat.join(val_sel, on="ts_code", how="left").with_columns(
                pl.coalesce([pl.col("_hist_is_st"), pl.col("is_st")]).alias("is_st")
            ).drop("_hist_is_st")
        else:
            feat = feat.with_columns(
                pl.lit(None, dtype=pl.Float64).alias("hist_pe_ttm"),
                pl.lit(None, dtype=pl.Float64).alias("hist_pb"),
                pl.lit(None, dtype=pl.Float64).alias("hist_total_mv_yi"),
            )

        # Optional point-in-time LHB 5-trading-day institutional net buy (holiday-safe)
        lhb_df = self.dragon_tiger(lookback_days=25)
        recent_5_tdays: list[date] = []
        if not lhb_df.is_empty() and latest_market_date is not None:
            calendar = TradingCalendar()
            day = calendar.last_trading_day(latest_market_date)
            for _ in range(5):
                recent_5_tdays.append(day)
                day = calendar.previous_trading_day(day)
            lhb_window = lhb_df.filter(pl.col("trade_date").is_in(recent_5_tdays))
        else:
            lhb_window = pl.DataFrame()
        if not lhb_window.is_empty() and lhb_window["trade_date"].n_unique() == len(recent_5_tdays):
            inst_net = pl.col("inst_net_buy").cast(pl.Float64)
            lhb_agg = lhb_window.group_by("ts_code").agg(
                pl.when(inst_net.is_not_null().all()).then((inst_net.sum() / 1e8).round(4))
                .otherwise(None).alias("lhb_5d_inst_net_yi")
            )
            feat = feat.join(lhb_agg, on="ts_code", how="left")
        else:
            feat = feat.with_columns(pl.lit(None, dtype=pl.Float64).alias("lhb_5d_inst_net_yi"))

        # Optional point-in-time daily fund flows (strictly latest_market_date — never attribute stale prior-day flow)
        flow_df = self.fund_flows(lookback_days=3)
        if not flow_df.is_empty() and latest_market_date is not None:
            stock_flows = flow_df.filter(
                (pl.col("target_type") == "STOCK") & (pl.col("trade_date") == latest_market_date)
            )
        else:
            stock_flows = pl.DataFrame()
        if not stock_flows.is_empty():
            fl_day = stock_flows.select(
                pl.col("target_code").alias("ts_code"),
                (pl.col("main_net_inflow").cast(pl.Float64) / 1e8).round(4).alias("main_net_inflow_yi"),
            )
            feat = feat.join(fl_day, on="ts_code", how="left")
        else:
            feat = feat.with_columns(pl.lit(None, dtype=pl.Float64).alias("main_net_inflow_yi"))

        # Optional point-in-time limit-up consecutive boards
        lim_df = self.limit_ups(lookback_days=2)
        if not lim_df.is_empty() and latest_market_date is not None:
            lim_day = (
                lim_df.filter((pl.col("trade_date") == latest_market_date) & (pl.col("status") == "SEALED"))
                .select("ts_code", pl.col("consecutive_days").cast(pl.Int64).alias("consecutive_boards"))
            )
            feat = feat.join(lim_day, on="ts_code", how="left")
        else:
            feat = feat.with_columns(pl.lit(None, dtype=pl.Int64).alias("consecutive_boards"))

        # Optional static latest financial snapshots (live_only fields)
        fin_df = self.financials()
        if not fin_df.is_empty():
            fin_latest = (
                fin_df.sort(["ts_code", "report_period"])
                .group_by("ts_code", maintain_order=False)
                .last()
                .select(
                    "ts_code",
                    pl.col("revenue_yoy").cast(pl.Float64).alias("latest_revenue_yoy"),
                    pl.col("roe").cast(pl.Float64).alias("latest_roe"),
                )
            )
            feat = feat.join(fin_latest, on="ts_code", how="left")
        else:
            feat = feat.with_columns(
                pl.lit(None, dtype=pl.Float64).alias("latest_revenue_yoy"),
                pl.lit(None, dtype=pl.Float64).alias("latest_roe"),
            )

        self._features_cache = feat
        return feat
