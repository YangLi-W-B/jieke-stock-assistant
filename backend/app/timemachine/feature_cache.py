from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Optional

import numpy as np

from app.storage.duckdb_store import DuckDBWarehouse

MIN_STOCK_VALID_BARS = 25


@dataclass(slots=True)
class StockBarSeries:
    """Contiguous qfq-adjusted float32 bar series and precomputed features for one stock."""

    ts_code: str
    name: str
    industry: str
    concepts: list[str]
    dates: list[date]
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    volume: np.ndarray
    change_pct: np.ndarray
    ma20_bias: np.ndarray
    log_close: np.ndarray
    log_vol: np.ndarray


@dataclass(slots=True)
class FeatureCacheSnapshot:
    """Immutable point-in-time snapshot of all cached stock series keyed by DuckDB watermark."""

    watermark: tuple[int, Optional[date]]
    series: dict[str, StockBarSeries]
    total_bars: int


def _compute_ma20_bias(qfq_close: np.ndarray) -> np.ndarray:
    """Compute clipped [-0.35, 0.35] MA20 bias with expanding mean for the first <20 bars."""
    n = len(qfq_close)
    if n == 0:
        return np.empty(0, dtype=np.float32)

    valid = np.isfinite(qfq_close) & (qfq_close > 0.0)
    if bool(np.all(valid)):
        cumsum = np.cumsum(qfq_close, dtype=np.float64)
        shifted = np.empty_like(cumsum)
        shifted[:20] = 0.0
        if n > 20:
            shifted[20:] = cumsum[:-20]
        counts = np.minimum(np.arange(1, n + 1, dtype=np.float64), 20.0)
        ma20 = (cumsum - shifted) / counts
        bias = np.clip((qfq_close - ma20) / ma20, -0.35, 0.35)
        return np.ascontiguousarray(bias, dtype=np.float32)

    safe_close = np.where(valid, qfq_close, 0.0)
    valid_int = valid.astype(np.float64)
    cumsum_v = np.cumsum(safe_close, dtype=np.float64)
    cumsum_c = np.cumsum(valid_int, dtype=np.float64)
    shifted_v = np.empty_like(cumsum_v)
    shifted_c = np.empty_like(cumsum_c)
    shifted_v[:20] = 0.0
    shifted_c[:20] = 0.0
    if n > 20:
        shifted_v[20:] = cumsum_v[:-20]
        shifted_c[20:] = cumsum_c[:-20]
    win_sum = cumsum_v - shifted_v
    win_cnt = cumsum_c - shifted_c
    bias = np.zeros(n, dtype=np.float64)
    ok = valid & (win_cnt > 0.0) & (win_sum > 0.0)
    ma20_ok = win_sum[ok] / win_cnt[ok]
    bias[ok] = np.clip((qfq_close[ok] - ma20_ok) / ma20_ok, -0.35, 0.35)
    return np.ascontiguousarray(bias, dtype=np.float32)


def _to_float64_array(arr: Any, default_fill: float = np.nan) -> np.ndarray:
    if isinstance(arr, np.ma.MaskedArray):
        return np.asarray(arr.filled(default_fill), dtype=np.float64)
    return np.asarray(arr, dtype=np.float64)


def _to_date_list(arr: Any) -> list[date]:
    if isinstance(arr, np.ma.MaskedArray):
        arr = arr.filled(None)
    if isinstance(arr, np.ndarray) and np.issubdtype(arr.dtype, np.datetime64):
        # Convert datetime64 -> datetime64[D] -> python date objects in C via .tolist()
        raw_list = arr.astype("datetime64[D]").tolist()
        return [d.date() if isinstance(d, datetime) else d for d in raw_list]
    return [d.date() if isinstance(d, datetime) else d for d in list(arr)]


def _build_stock_series_arrays(
    ts_code: str,
    name: str,
    industry: str,
    concepts: list[str],
    dates: list[date],
    open_arr: np.ndarray,
    high_arr: np.ndarray,
    low_arr: np.ndarray,
    close_arr: np.ndarray,
    vol_arr: np.ndarray,
    chg_arr: np.ndarray,
    adj_arr: np.ndarray,
) -> Optional[StockBarSeries]:
    valid_ohlc = (
        np.isfinite(open_arr)
        & np.isfinite(high_arr)
        & np.isfinite(low_arr)
        & np.isfinite(close_arr)
        & (open_arr > 0.0)
        & (high_arr > 0.0)
        & (low_arr > 0.0)
        & (close_arr > 0.0)
    )
    if int(np.sum(valid_ohlc)) < MIN_STOCK_VALID_BARS:
        return None

    valid_adj = np.isfinite(adj_arr) & (adj_arr > 0.0)
    latest_adj = float(adj_arr[np.nonzero(valid_adj)[0][-1]]) if bool(np.any(valid_adj)) else 1.0
    if latest_adj <= 0.0:
        latest_adj = 1.0
    clean_adj = np.where(valid_adj, adj_arr, latest_adj)
    scale = clean_adj / latest_adj

    qfq_open = open_arr * scale
    qfq_high = high_arr * scale
    qfq_low = low_arr * scale
    qfq_close = close_arr * scale

    ma20_bias = _compute_ma20_bias(qfq_close)
    chg_clean = np.where(np.isfinite(chg_arr), chg_arr, 0.0)

    valid_close = np.isfinite(qfq_close) & (qfq_close > 0.0)
    safe_close = np.where(valid_close, qfq_close, 1.0)
    log_close = np.where(valid_close, np.log(safe_close), 0.0)

    vol_pos = np.where(np.isfinite(vol_arr) & (vol_arr > 0.0), vol_arr, 0.0)
    log_vol = np.log1p(vol_pos)

    return StockBarSeries(
        ts_code=ts_code,
        name=name,
        industry=industry,
        concepts=concepts,
        dates=dates,
        open=np.ascontiguousarray(qfq_open, dtype=np.float32),
        high=np.ascontiguousarray(qfq_high, dtype=np.float32),
        low=np.ascontiguousarray(qfq_low, dtype=np.float32),
        close=np.ascontiguousarray(qfq_close, dtype=np.float32),
        volume=np.ascontiguousarray(vol_arr, dtype=np.float32),
        change_pct=np.ascontiguousarray(chg_clean, dtype=np.float32),
        ma20_bias=ma20_bias,
        log_close=np.ascontiguousarray(log_close, dtype=np.float32),
        log_vol=np.ascontiguousarray(log_vol, dtype=np.float32),
    )


def _build_stock_series(
    ts_code: str,
    name: str,
    industry: str,
    concepts: list[str],
    dates: list[date],
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    volumes: list[float],
    change_pcts: list[float],
    adj_factors: list[float],
) -> Optional[StockBarSeries]:
    return _build_stock_series_arrays(
        ts_code,
        name,
        industry,
        concepts,
        dates,
        np.asarray(opens, dtype=np.float64),
        np.asarray(highs, dtype=np.float64),
        np.asarray(lows, dtype=np.float64),
        np.asarray(closes, dtype=np.float64),
        np.asarray(volumes, dtype=np.float64),
        np.asarray(change_pcts, dtype=np.float64),
        np.asarray(adj_factors, dtype=np.float64),
    )


class KlineFeatureCache:
    """In-memory qfq-adjusted feature cache invalidated automatically by DuckDB watermark."""

    def __init__(self, warehouse: DuckDBWarehouse) -> None:
        self._warehouse = warehouse
        self._lock = asyncio.Lock()
        self._snapshot: Optional[FeatureCacheSnapshot] = None

    def invalidate(self) -> None:
        self._snapshot = None

    async def get_snapshot(self) -> FeatureCacheSnapshot:
        async with self._lock:
            watermark = await self._warehouse.get_daily_bars_watermark()
            if self._snapshot is not None and self._snapshot.watermark == watermark:
                return self._snapshot
            columnar_fn = getattr(self._warehouse, "load_stock_bars_for_analog_columnar", None)
            if columnar_fn is not None:
                meta, cols = await columnar_fn()
                snapshot = await asyncio.to_thread(self._build_snapshot_columnar, watermark, meta, cols)
            else:
                rows = await self._warehouse.load_stock_bars_for_analog()
                snapshot = await asyncio.to_thread(self._build_snapshot, watermark, rows)
            self._snapshot = snapshot
            return snapshot

    @staticmethod
    def _build_snapshot_columnar(
        watermark: tuple[int, Optional[date]],
        meta: dict[str, tuple[str, str, list[str]]],
        cols: dict[str, Any],
    ) -> FeatureCacheSnapshot:
        series: dict[str, StockBarSeries] = {}
        total_bars = 0
        codes = cols.get("ts_code")
        if codes is None or len(codes) == 0:
            return FeatureCacheSnapshot(watermark=watermark, series=series, total_bars=0)

        n = len(codes)
        all_dates = _to_date_list(cols["trade_date"])
        open_all = _to_float64_array(cols["open"], 0.0)
        high_all = _to_float64_array(cols["high"], 0.0)
        low_all = _to_float64_array(cols["low"], 0.0)
        close_all = _to_float64_array(cols["close"], 0.0)
        vol_all = _to_float64_array(cols["volume"], 0.0)
        chg_all = _to_float64_array(cols["change_pct"], 0.0)
        adj_all = _to_float64_array(cols["adj_factor"], 1.0)

        boundaries = np.flatnonzero(codes[1:] != codes[:-1]) + 1
        starts = np.concatenate(([0], boundaries))
        ends = np.concatenate((boundaries, [n]))

        for s_idx, e_idx in zip(starts.tolist(), ends.tolist()):
            if (e_idx - s_idx) < MIN_STOCK_VALID_BARS:
                continue
            code = str(codes[s_idx])
            name, industry, concepts = meta.get(code, (code, "", []))
            built = _build_stock_series_arrays(
                code,
                name,
                industry,
                list(concepts),
                all_dates[s_idx:e_idx],
                open_all[s_idx:e_idx],
                high_all[s_idx:e_idx],
                low_all[s_idx:e_idx],
                close_all[s_idx:e_idx],
                vol_all[s_idx:e_idx],
                chg_all[s_idx:e_idx],
                adj_all[s_idx:e_idx],
            )
            if built is not None:
                series[code] = built
                total_bars += len(built.dates)

        return FeatureCacheSnapshot(watermark=watermark, series=series, total_bars=total_bars)

    @staticmethod
    def _build_snapshot(
        watermark: tuple[int, Optional[date]],
        rows: list[tuple[str, str, str, list[str], date, float, float, float, float, float, float, float]],
    ) -> FeatureCacheSnapshot:
        series: dict[str, StockBarSeries] = {}
        total_bars = 0
        if not rows:
            return FeatureCacheSnapshot(watermark=watermark, series=series, total_bars=0)

        cur_code: Optional[str] = None
        cur_name = ""
        cur_industry = ""
        cur_concepts: list[str] = []
        dates: list[date] = []
        opens: list[float] = []
        highs: list[float] = []
        lows: list[float] = []
        closes: list[float] = []
        volumes: list[float] = []
        change_pcts: list[float] = []
        adj_factors: list[float] = []

        def _flush() -> None:
            nonlocal total_bars
            if cur_code is None:
                return
            built = _build_stock_series(
                cur_code,
                cur_name,
                cur_industry,
                cur_concepts,
                dates,
                opens,
                highs,
                lows,
                closes,
                volumes,
                change_pcts,
                adj_factors,
            )
            if built is not None:
                series[cur_code] = built
                total_bars += len(built.dates)

        for r in rows:
            code = r[0]
            if code != cur_code:
                _flush()
                cur_code = code
                cur_name = r[1]
                cur_industry = r[2]
                cur_concepts = r[3]
                dates = []
                opens = []
                highs = []
                lows = []
                closes = []
                volumes = []
                change_pcts = []
                adj_factors = []
            dates.append(r[4])
            opens.append(r[5])
            highs.append(r[6])
            lows.append(r[7])
            closes.append(r[8])
            volumes.append(r[9])
            change_pcts.append(r[10])
            adj_factors.append(r[11])

        _flush()
        return FeatureCacheSnapshot(watermark=watermark, series=series, total_bars=total_bars)
