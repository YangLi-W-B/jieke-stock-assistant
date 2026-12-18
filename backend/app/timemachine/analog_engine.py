from __future__ import annotations

import asyncio
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date
from typing import Optional

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from app.core.rules import normalize_ts_code
from app.storage.duckdb_store import DuckDBWarehouse
from app.timemachine.feature_cache import FeatureCacheSnapshot, KlineFeatureCache, StockBarSeries
from app.timemachine.models import (
    AnalogBarPoint,
    AnalogCaseItem,
    AnalogScope,
    AnalogSearchRequest,
    AnalogSearchResponse,
    FanSeries,
    HorizonStats,
)

BATCH_STOCKS = 256
MAX_BATCH_WINDOWS = 150_000
MAX_ZERO_VOL_RATIO = 0.30


@dataclass(slots=True)
class _QueryFeatures:
    end_idx: int
    shape_unit: np.ndarray
    shape_flat: bool
    ret: float
    sigma: float
    vol_unit: np.ndarray
    vol_flat: bool
    bias_unit: np.ndarray
    bias_flat: bool


@dataclass(slots=True)
class _CandidateMatch:
    score: float
    shape_sim: float
    scale_sim: float
    volume_sim: float
    ma_sim: float
    series: StockBarSeries
    end_idx: int
    effective_max_idx: int


def _normalize_unit(vec: np.ndarray, *, center: bool) -> tuple[np.ndarray, bool]:
    arr = vec.astype(np.float64, copy=False)
    if center:
        arr = arr - np.mean(arr)
    norm = float(np.linalg.norm(arr))
    if not np.isfinite(norm) or norm <= 1e-12:
        return np.zeros_like(arr, dtype=np.float64), True
    return arr / norm, False


def _build_query_features(series: StockBarSeries, end_idx: int, window_size: int) -> _QueryFeatures:
    start_idx = end_idx - window_size + 1
    closes = series.close[start_idx : end_idx + 1].astype(np.float64)
    opens = series.open[start_idx : end_idx + 1].astype(np.float64)
    highs = series.high[start_idx : end_idx + 1].astype(np.float64)
    lows = series.low[start_idx : end_idx + 1].astype(np.float64)
    if not (
        bool(np.all(np.isfinite(closes) & (closes > 0.0)))
        and bool(np.all(np.isfinite(opens) & (opens > 0.0)))
        and bool(np.all(np.isfinite(highs) & (highs > 0.0)))
        and bool(np.all(np.isfinite(lows) & (lows > 0.0)))
    ):
        raise ValueError(f"Query window for {series.ts_code} contains invalid or non-positive prices")

    log_p = np.log(closes / closes[0])
    shape_unit, shape_flat = _normalize_unit(log_p, center=True)

    ret = float(closes[-1] / closes[0] - 1.0)
    daily_rets = closes[1:] / closes[:-1] - 1.0
    sigma = float(np.std(daily_rets))

    vols_raw = series.volume[start_idx : end_idx + 1].astype(np.float64)
    vols = np.where(np.isfinite(vols_raw) & (vols_raw > 0.0), vols_raw, 0.0)
    vol_med = float(np.median(vols))
    log_v = np.log((vols + 1.0) / (vol_med + 1.0))
    vol_unit, vol_flat = _normalize_unit(log_v, center=True)

    bias_raw = series.ma20_bias[start_idx : end_idx + 1].astype(np.float64)
    bias = np.where(np.isfinite(bias_raw), bias_raw, 0.0)
    bias_unit, bias_flat = _normalize_unit(bias, center=False)

    return _QueryFeatures(
        end_idx=end_idx,
        shape_unit=shape_unit,
        shape_flat=shape_flat,
        ret=ret,
        sigma=sigma,
        vol_unit=vol_unit,
        vol_flat=vol_flat,
        bias_unit=bias_unit,
        bias_flat=bias_flat,
    )


def _score_batch(
    batch_items: list[
        tuple[StockBarSeries, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, int]
    ],
    q: _QueryFeatures,
    window_size: int,
    top_k: int,
    min_score_cutoff: float = -1.0,
) -> list[_CandidateMatch]:
    if not batch_items:
        return []

    win_close = np.concatenate([item[1] for item in batch_items], axis=0).astype(np.float32, copy=False)
    win_log_p = np.concatenate([item[2] for item in batch_items], axis=0).astype(np.float32, copy=False)
    win_log_v = np.concatenate([item[3] for item in batch_items], axis=0).astype(np.float32, copy=False)
    win_bias = np.concatenate([item[4] for item in batch_items], axis=0).astype(np.float32, copy=False)

    q_shape32 = q.shape_unit.astype(np.float32, copy=False)
    q_vol32 = q.vol_unit.astype(np.float32, copy=False)
    q_bias32 = q.bias_unit.astype(np.float32, copy=False)

    # 1. shape_sim (weight 0.45): z-scored ln(C_t / C_0) == centered ln(C_t) -> 0.5 * (cos + 1)
    log_p_c = win_log_p - np.mean(win_log_p, axis=1, keepdims=True)
    p_norm = np.sqrt(np.einsum("ij,ij->i", log_p_c, log_p_c))
    p_zero = p_norm <= 1e-6
    if q.shape_flat:
        cos_shape = np.where(p_zero, np.float32(1.0), np.float32(0.0))
    else:
        dot_p = log_p_c @ q_shape32
        cos_shape = np.clip(dot_p / np.where(p_zero, np.float32(1.0), p_norm), -1.0, 1.0)
        cos_shape = np.where(p_zero, np.float32(0.0), cos_shape)
    shape_sim = np.float32(0.5) * (cos_shape + np.float32(1.0))

    # 2. scale_sim (weight 0.15): 0.6*exp(-|R_q-R_c|/0.15) + 0.4*exp(-|sigma_q-sigma_c|/0.025)
    cand_ret = win_close[:, -1] / win_close[:, 0] - np.float32(1.0)
    daily_rets = win_close[:, 1:] / win_close[:, :-1] - np.float32(1.0)
    cand_sigma = np.std(daily_rets, axis=1)
    scale_sim = np.float32(0.6) * np.exp(
        -np.abs(np.float32(q.ret) - cand_ret) / np.float32(0.15)
    ) + np.float32(0.4) * np.exp(
        -np.abs(np.float32(q.sigma) - cand_sigma) / np.float32(0.025)
    )

    # 3. volume_sim (weight 0.25): centered ln((vol+1)/(median+1)) == centered ln(vol+1)
    log_v_c = win_log_v - np.mean(win_log_v, axis=1, keepdims=True)
    v_norm = np.sqrt(np.einsum("ij,ij->i", log_v_c, log_v_c))
    v_zero = v_norm <= 1e-6
    if q.vol_flat:
        cos_vol = np.where(v_zero, np.float32(1.0), np.float32(0.0))
    else:
        dot_v = log_v_c @ q_vol32
        cos_vol = np.clip(dot_v / np.where(v_zero, np.float32(1.0), v_norm), -1.0, 1.0)
        cos_vol = np.where(v_zero, np.float32(0.0), cos_vol)
    volume_sim = np.float32(0.5) * (cos_vol + np.float32(1.0))

    # 4. ma_sim (weight 0.15): L2-normalized clipped bias20 preserving sign -> 0.5 * (cos + 1)
    b_norm = np.sqrt(np.einsum("ij,ij->i", win_bias, win_bias))
    b_zero = b_norm <= 1e-6
    if q.bias_flat:
        cos_ma = np.where(b_zero, np.float32(1.0), np.float32(0.0))
    else:
        dot_b = win_bias @ q_bias32
        cos_ma = np.clip(dot_b / np.where(b_zero, np.float32(1.0), b_norm), -1.0, 1.0)
        cos_ma = np.where(b_zero, np.float32(0.0), cos_ma)
    ma_sim = np.float32(0.5) * (cos_ma + np.float32(1.0))

    total_score = np.float32(100.0) * (
        np.float32(0.45) * shape_sim
        + np.float32(0.15) * scale_sim
        + np.float32(0.25) * volume_sim
        + np.float32(0.15) * ma_sim
    )

    # Exact per-stock greedy NMS (gap >= W trading days) before global merge
    survivors: list[_CandidateMatch] = []
    offset = 0
    for series, w_close, _, _, _, valid_ends, eff_max_idx in batch_items:
        count = len(w_close)
        s_scores = total_score[offset : offset + count]
        s_shape = shape_sim[offset : offset + count]
        s_scale = scale_sim[offset : offset + count]
        s_vol = volume_sim[offset : offset + count]
        s_ma = ma_sim[offset : offset + count]
        offset += count

        if count <= 0:
            continue
        if min_score_cutoff > 0.0 and float(np.max(s_scores)) < min_score_cutoff:
            continue

        order = np.argsort(-s_scores, kind="mergesort")
        picked_ends: list[int] = []
        for idx in order:
            sc = float(s_scores[idx])
            if min_score_cutoff > 0.0 and sc < min_score_cutoff:
                break
            cand_end = int(valid_ends[idx])
            if all(abs(cand_end - prev) >= window_size for prev in picked_ends):
                picked_ends.append(cand_end)
                survivors.append(
                    _CandidateMatch(
                        score=sc,
                        shape_sim=float(s_shape[idx]),
                        scale_sim=float(s_scale[idx]),
                        volume_sim=float(s_vol[idx]),
                        ma_sim=float(s_ma[idx]),
                        series=series,
                        end_idx=cand_end,
                        effective_max_idx=eff_max_idx,
                    )
                )
                if len(picked_ends) >= top_k:
                    break
    return survivors


def _horizon_metrics(
    cand_close: np.ndarray,
    cand_end_idx: int,
    effective_max_idx: int,
    horizon_days: int,
) -> Optional[tuple[float, float, float]]:
    if cand_end_idx + horizon_days > effective_max_idx:
        return None
    seg = cand_close[cand_end_idx : cand_end_idx + horizon_days + 1]
    if not bool(np.all(np.isfinite(seg) & (seg > 0.0))):
        return None
    base = float(seg[0])
    rel_pct = (seg[1:].astype(np.float64) / base - 1.0) * 100.0
    ret = float(rel_pct[-1])
    max_dd = float(min(0.0, float(np.min(rel_pct))))
    max_ru = float(max(0.0, float(np.max(rel_pct))))
    return ret, max_dd, max_ru


def _aggregate_horizon_stats(
    horizon_days: int,
    samples: list[tuple[float, float, float]],
) -> HorizonStats:
    n = len(samples)
    if n == 0:
        return HorizonStats(
            horizon=horizon_days,
            sample_count=0,
            win_rate=0.0,
            strong_up_rate=0.0,
            strong_down_rate=0.0,
            median_return=0.0,
            mean_return=0.0,
            median_max_drawdown=0.0,
            median_max_runup=0.0,
            profit_loss_ratio=None,
        )
    rets = [s[0] for s in samples]
    dds = [s[1] for s in samples]
    rus = [s[2] for s in samples]

    wins = [r for r in rets if r > 0.0]
    losses = [abs(r) for r in rets if r < 0.0]
    if not losses:
        pl_ratio: Optional[float] = None
    elif not wins:
        pl_ratio = 0.0
    else:
        pl_ratio = round((sum(wins) / len(wins)) / (sum(losses) / len(losses)), 2)

    return HorizonStats(
        horizon=horizon_days,
        sample_count=n,
        win_rate=round(sum(1 for r in rets if r > 0.0) / n * 100.0, 1),
        strong_up_rate=round(sum(1 for r in rets if r >= 5.0) / n * 100.0, 1),
        strong_down_rate=round(sum(1 for r in rets if r <= -5.0) / n * 100.0, 1),
        median_return=round(float(np.median(rets)), 2),
        mean_return=round(float(np.mean(rets)), 2),
        median_max_drawdown=round(float(np.median(dds)), 2),
        median_max_runup=round(float(np.median(rus)), 2),
        profit_loss_ratio=pl_ratio,
    )


def _scan_and_rank(
    eligible: list[StockBarSeries],
    query_code: str,
    q: _QueryFeatures,
    window_size: int,
    horizon: int,
    top_k: int,
    cutoff_date: Optional[date],
) -> tuple[int, list[_CandidateMatch]]:
    scanned_windows = 0
    all_survivors: list[_CandidateMatch] = []
    batch_items: list[
        tuple[StockBarSeries, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, int]
    ] = []
    batch_window_count = 0
    min_score_cutoff = -1.0

    def _flush_batch() -> None:
        nonlocal batch_items, batch_window_count, all_survivors, min_score_cutoff
        if not batch_items:
            return
        all_survivors.extend(_score_batch(batch_items, q, window_size, top_k, min_score_cutoff))
        if len(all_survivors) > top_k * 2:
            all_survivors.sort(key=lambda m: (-m.score, m.series.ts_code, -m.end_idx))
            all_survivors = all_survivors[:top_k]
            min_score_cutoff = all_survivors[-1].score - 1e-3
        elif len(all_survivors) >= top_k:
            all_survivors.sort(key=lambda m: (-m.score, m.series.ts_code, -m.end_idx))
            min_score_cutoff = all_survivors[top_k - 1].score - 1e-3
        batch_items = []
        batch_window_count = 0

    for series in eligible:
        n = len(series.dates)
        if cutoff_date is not None:
            effective_max_idx = bisect_right(series.dates, cutoff_date) - 1
        else:
            effective_max_idx = n - 1

        max_cand_end = effective_max_idx - horizon
        if max_cand_end < window_size - 1:
            continue

        num_wins = max_cand_end - window_size + 2
        win_slice_len = max_cand_end + 1
        fwd_slice_len = effective_max_idx + 1

        valid_ohlc = (
            np.isfinite(series.open[:win_slice_len])
            & np.isfinite(series.high[:win_slice_len])
            & np.isfinite(series.low[:win_slice_len])
            & np.isfinite(series.close[:win_slice_len])
            & (series.open[:win_slice_len] > 0.0)
            & (series.high[:win_slice_len] > 0.0)
            & (series.low[:win_slice_len] > 0.0)
            & (series.close[:win_slice_len] > 0.0)
        )
        valid_fwd_close = np.isfinite(series.close[window_size:fwd_slice_len]) & (
            series.close[window_size:fwd_slice_len] > 0.0
        )

        win_price_ok = np.all(sliding_window_view(valid_ohlc, window_size), axis=1)
        fwd_price_ok = np.all(sliding_window_view(valid_fwd_close, horizon), axis=1)[:num_wins]

        vols = series.volume[:win_slice_len]
        vol_finite = np.all(sliding_window_view(np.isfinite(vols), window_size), axis=1)
        zero_vols = vols <= 0.0
        zero_vol_counts = np.sum(sliding_window_view(zero_vols, window_size), axis=1)
        vol_ok = vol_finite & (zero_vol_counts <= MAX_ZERO_VOL_RATIO * window_size + 1e-9)

        cand_ends = np.arange(window_size - 1, max_cand_end + 1, dtype=np.int32)
        if series.ts_code == query_code:
            non_overlap = np.abs(cand_ends - q.end_idx) >= window_size
            mask = win_price_ok & fwd_price_ok & vol_ok & non_overlap
        else:
            mask = win_price_ok & fwd_price_ok & vol_ok

        valid_count = int(np.sum(mask))
        if valid_count == 0:
            continue

        scanned_windows += valid_count
        w_close = sliding_window_view(series.close[:win_slice_len], window_size)[mask]
        w_log_p = sliding_window_view(series.log_close[:win_slice_len], window_size)[mask]
        w_log_v = sliding_window_view(series.log_vol[:win_slice_len], window_size)[mask]
        w_bias = sliding_window_view(series.ma20_bias[:win_slice_len], window_size)[mask]
        valid_ends = cand_ends[mask]

        batch_items.append((series, w_close, w_log_p, w_log_v, w_bias, valid_ends, effective_max_idx))
        batch_window_count += valid_count

        if len(batch_items) >= BATCH_STOCKS or batch_window_count >= MAX_BATCH_WINDOWS:
            _flush_batch()

    _flush_batch()

    all_survivors.sort(key=lambda m: (-m.score, m.series.ts_code, -m.end_idx))
    return scanned_windows, all_survivors[:top_k]


class AnalogEngine:
    """Zero-LLM vectorized multi-feature historical K-line analog search engine."""

    def __init__(self, warehouse: DuckDBWarehouse, cache: KlineFeatureCache) -> None:
        self._warehouse = warehouse
        self._cache = cache

    @property
    def cache(self) -> KlineFeatureCache:
        return self._cache

    async def search(
        self,
        req: AnalogSearchRequest,
        *,
        candidate_codes: Optional[set[str]] = None,
        cutoff_date: Optional[date] = None,
        effective_scope: AnalogScope = "all",
        scope_note: str = "",
        resolved_concepts: Optional[list[str]] = None,
        peer_total: Optional[int] = None,
        peer_with_bars: Optional[int] = None,
    ) -> AnalogSearchResponse:
        query_code = normalize_ts_code(req.ts_code)
        window_size = int(req.window_size)
        horizon = int(req.horizon)
        top_k = int(req.top_k)

        snapshot: FeatureCacheSnapshot = await self._cache.get_snapshot()
        query_series = snapshot.series.get(query_code)
        if query_series is None:
            raise ValueError(f"Stock {query_code} has insufficient local daily bars (< 25)")

        if req.end_date and req.end_date.strip():
            parsed_end = date.fromisoformat(req.end_date.strip()[:10])
            target_date = min(parsed_end, cutoff_date) if cutoff_date is not None else parsed_end
        elif cutoff_date is not None:
            target_date = cutoff_date
        else:
            target_date = query_series.dates[-1]

        query_end_idx = bisect_right(query_series.dates, target_date) - 1
        if query_end_idx < window_size - 1:
            raise ValueError(
                f"Stock {query_code} has fewer than {window_size} bars on or before {target_date.isoformat()}"
            )

        q_features = _build_query_features(query_series, query_end_idx, window_size)

        display_len = max(60, window_size + 20)
        bar_start = max(0, query_end_idx + 1 - display_len)
        def _safe_price(arr: np.ndarray, idx: int, fallback: float = 0.0) -> float:
            val = float(arr[idx])
            return round(val, 2) if np.isfinite(val) else fallback

        query_bars = [
            AnalogBarPoint(
                trade_date=query_series.dates[i].isoformat(),
                open=_safe_price(query_series.open, i),
                high=_safe_price(query_series.high, i),
                low=_safe_price(query_series.low, i),
                close=_safe_price(query_series.close, i),
                volume=float(query_series.volume[i]) if np.isfinite(query_series.volume[i]) else 0.0,
                change_pct=_safe_price(query_series.change_pct, i),
            )
            for i in range(bar_start, query_end_idx + 1)
        ]
        match_window_start_idx = len(query_bars) - window_size

        if candidate_codes is not None:
            norm_codes = {normalize_ts_code(c) for c in candidate_codes if str(c).strip()}
            eligible = [s for code, s in snapshot.series.items() if code in norm_codes]
            eff_scope = effective_scope
        elif req.scope == "self":
            eligible = [query_series]
            eff_scope = "self"
        else:
            eligible = list(snapshot.series.values())
            eff_scope = effective_scope

        scanned_stocks = len(eligible)
        scanned_windows, top_matches = await asyncio.to_thread(
            _scan_and_rank,
            eligible,
            query_code,
            q_features,
            window_size,
            horizon,
            top_k,
            cutoff_date,
        )

        cases: list[AnalogCaseItem] = []
        samples_by_h: dict[int, list[tuple[float, float, float]]] = {5: [], 10: [], 20: []}

        for m in top_matches:
            s = m.series
            start_idx = m.end_idx - window_size + 1
            base_close = float(s.close[m.end_idx])
            window_path = [
                round((float(s.close[i]) / base_close - 1.0) * 100.0, 2)
                for i in range(start_idx, m.end_idx + 1)
            ]
            forward_path = [
                round((float(s.close[m.end_idx + t]) / base_close - 1.0) * 100.0, 2)
                for t in range(0, horizon + 1)
            ]

            m5 = _horizon_metrics(s.close, m.end_idx, m.effective_max_idx, 5)
            m10 = _horizon_metrics(s.close, m.end_idx, m.effective_max_idx, 10)
            m20 = _horizon_metrics(s.close, m.end_idx, m.effective_max_idx, 20)
            if m5 is not None:
                samples_by_h[5].append(m5)
            if m10 is not None:
                samples_by_h[10].append(m10)
            if m20 is not None:
                samples_by_h[20].append(m20)

            end_d = s.dates[m.end_idx].isoformat()
            cases.append(
                AnalogCaseItem(
                    case_id=f"{s.ts_code}:{end_d}",
                    ts_code=s.ts_code,
                    stock_name=s.name,
                    industry=s.industry,
                    start_date=s.dates[start_idx].isoformat(),
                    end_date=end_d,
                    forward_end_date=s.dates[m.end_idx + horizon].isoformat(),
                    similarity=round(m.score, 1),
                    shape_sim=round(100.0 * m.shape_sim, 1),
                    scale_sim=round(100.0 * m.scale_sim, 1),
                    volume_sim=round(100.0 * m.volume_sim, 1),
                    ma_sim=round(100.0 * m.ma_sim, 1),
                    window_path=window_path,
                    forward_path=forward_path,
                    return_5d=round(m5[0], 2) if m5 is not None else None,
                    return_10d=round(m10[0], 2) if m10 is not None else None,
                    return_20d=round(m20[0], 2) if m20 is not None else None,
                    max_drawdown_20d=round(m20[1], 2) if m20 is not None else None,
                    max_runup_20d=round(m20[2], 2) if m20 is not None else None,
                )
            )

        steps = list(range(0, horizon + 1))
        if cases:
            fwd_mat = np.asarray([c.forward_path for c in cases], dtype=np.float64)
            fan = FanSeries(
                steps=steps,
                p25=[round(float(x), 2) for x in np.percentile(fwd_mat, 25, axis=0)],
                p50=[round(float(x), 2) for x in np.percentile(fwd_mat, 50, axis=0)],
                p75=[round(float(x), 2) for x in np.percentile(fwd_mat, 75, axis=0)],
                min_vals=[round(float(x), 2) for x in np.min(fwd_mat, axis=0)],
                max_vals=[round(float(x), 2) for x in np.max(fwd_mat, axis=0)],
            )
        else:
            zeros = [0.0] * (horizon + 1)
            fan = FanSeries(
                steps=steps,
                p25=list(zeros),
                p50=list(zeros),
                p75=list(zeros),
                min_vals=list(zeros),
                max_vals=list(zeros),
            )

        horizon_stats = {
            str(h): _aggregate_horizon_stats(h, samples_by_h[h]) for h in (5, 10, 20)
        }

        return AnalogSearchResponse(
            ts_code=query_code,
            stock_name=query_series.name,
            industry=query_series.industry,
            concepts=list(query_series.concepts),
            end_date=query_series.dates[query_end_idx].isoformat(),
            window_size=window_size,
            horizon=horizon,
            requested_scope=req.scope,
            effective_scope=eff_scope,
            scope_note=scope_note,
            resolved_concepts=list(resolved_concepts or []),
            peer_total=peer_total,
            peer_with_bars=peer_with_bars,
            scanned_stocks=scanned_stocks,
            scanned_windows=scanned_windows,
            query_bars=query_bars,
            match_window_start_idx=match_window_start_idx,
            fan=fan,
            horizon_stats=horizon_stats,
            cases=cases,
        )
