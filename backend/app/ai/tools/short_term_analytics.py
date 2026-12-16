from __future__ import annotations

import math
from datetime import date, datetime, time
from typing import Any

from app.ai.tools.indicators import _compute_atr14_ordered, _sma
from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.domain.models import DailyBar, LimitUpItem, RealtimeQuote

_CALENDAR = TradingCalendar()


def _finite(value: Any) -> float | None:
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _elapsed_trading_minutes(dt: datetime) -> float:
    """Compute A-share trading minutes elapsed (09:30-11:30 + 13:00-15:00), floored at 15.0 min."""
    local = dt.astimezone(SHANGHAI_TZ) if dt.tzinfo else dt.replace(tzinfo=SHANGHAI_TZ)
    minute_of_day = local.hour * 60.0 + local.minute + local.second / 60.0
    if minute_of_day < 9 * 60 + 30:
        raw = 0.0
    elif minute_of_day <= 11 * 60 + 30:
        raw = minute_of_day - (9 * 60 + 30)
    elif minute_of_day < 13 * 60:
        raw = 120.0
    elif minute_of_day <= 15 * 60:
        raw = 120.0 + (minute_of_day - 13 * 60)
    else:
        raw = 240.0
    return max(15.0, min(240.0, raw))


def _extract_vcp_contractions(
    highs: list[float],
    lows: list[float],
    *,
    rev_threshold: float = 0.02,
) -> tuple[list[float], bool]:
    """Extract trailing peak-to-trough contraction legs (%) in the recent 60 bars via 2% ZigZag."""
    win_h = highs[-60:]
    win_l = lows[-60:]
    m = len(win_h)
    if m < 6:
        return [], False

    state: str | None = None
    peak = win_h[0]
    trough = win_l[0]
    cur_peak = win_h[0]
    cur_trough = win_l[0]
    legs: list[tuple[float, float]] = []

    for i in range(1, m):
        h = win_h[i]
        l = win_l[i]
        if state is None:
            if h > peak:
                peak = h
            if l < trough:
                trough = l
            drop = (l - peak) / peak if peak > 0 else 0.0
            rise = (h - trough) / trough if trough > 0 else 0.0
            if drop <= -rev_threshold and (rise < rev_threshold or abs(drop) >= rise):
                state = "DOWN"
                cur_peak = peak
                cur_trough = l
            elif rise >= rev_threshold:
                state = "UP"
                cur_trough = trough
                cur_peak = h
        elif state == "DOWN":
            if l < cur_trough:
                cur_trough = l
            elif cur_trough > 0 and (h - cur_trough) / cur_trough >= rev_threshold:
                legs.append((cur_peak, cur_trough))
                state = "UP"
                cur_peak = h
        elif state == "UP":
            if h > cur_peak:
                cur_peak = h
            elif cur_peak > 0 and (l - cur_peak) / cur_peak <= -rev_threshold:
                state = "DOWN"
                cur_trough = l

    if state == "DOWN" and cur_peak > 0 and (cur_trough - cur_peak) / cur_peak <= -rev_threshold:
        legs.append((cur_peak, cur_trough))

    raw_c = [
        round((tr - pk) / pk * 100.0, 2)
        for pk, tr in legs
        if pk > 0 and math.isfinite((tr - pk) / pk)
    ]
    if len(raw_c) >= 2:
        deepest_idx = min(range(len(raw_c)), key=lambda idx: raw_c[idx])
        if len(raw_c) - deepest_idx >= 2:
            raw_c = raw_c[deepest_idx:]
    contractions_pct = raw_c[-4:]
    depths = [abs(x) for x in contractions_pct]
    is_contracting = (
        len(depths) >= 2
        and all(depths[i] < depths[i - 1] for i in range(1, len(depths)))
        and depths[-1] <= 12.0
    )
    return contractions_pct, is_contracting


def compute_pivot_and_vcp(
    bars: list[DailyBar],
    *,
    live_quote: RealtimeQuote | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute Minervini Stage-2 Trend Template, VCP contractions, Livermore pivots, and ATR risk plan.

    Structural metrics (Trend Template, VCP contractions, ``vcp_dryup_vol_ratio``, pivots, ATR14) are
    anchored strictly to completed ``bars`` so early-morning partial volume never triggers false dry-ups.
    When an intraday ``live_quote`` is supplied, price-relative levels (``reference_price``,
    ``pivot_distance_pct``, stop loss, 2R/3R targets, and 15-minute floored ``intraday_projected_vol_ratio``)
    are anchored to the live quote.
    """
    if not bars:
        return {
            "has_data": False,
            "missing_history_warning": "暂无历史日线数据",
            "price_basis": "none",
            "reference_price": None,
            "intraday_elapsed_min": None,
            "intraday_projected_vol_ratio": None,
            "trend_template": {
                "passed": False,
                "passed_count": 0,
                "total_checks": 6,
                "checks": {},
            },
            "vcp": {
                "contractions_pct": [],
                "is_contracting": False,
                "vcp_dryup_vol_ratio": None,
                "is_dryup": False,
            },
            "pivots": {},
            "risk_plan": {},
            "pyramid_levels": {},
        }

    ordered = sorted(bars, key=lambda b: b.trade_date)
    n = len(ordered)
    closes = [float(b.close) for b in ordered]
    highs = [float(b.high) for b in ordered]
    lows = [float(b.low) for b in ordered]
    vols = [max(0.0, float(b.volume)) if math.isfinite(float(b.volume)) else 0.0 for b in ordered]
    latest_bar = ordered[-1]
    last_close = closes[-1]

    missing_history_warning: str | None = None
    if n < 20:
        missing_history_warning = (
            f"历史日线不足（仅 {n} 根，不足 20 根无法计算完整枢轴与 VCP，不足 200 根无法验证第二阶段趋势模板）"
        )
    elif n < 200:
        missing_history_warning = f"历史日线偏少（仅 {n} 根，不足 200 根，无法完整验证 MA200 第二阶段趋势模板）"
    elif n < 220:
        missing_history_warning = f"历史日线不足 220 根（仅 {n} 根），MA200 近 20 日斜率样本不足"

    ma50 = _sma(closes, 50)
    ma150 = _sma(closes, 150)
    ma200 = _sma(closes, 200)
    ma200_20d_ago = _sma(closes[:-20], 200) if n >= 220 else None
    ma200_slope_20d = (
        round(ma200 - ma200_20d_ago, 3)
        if (ma200 is not None and ma200_20d_ago is not None)
        else None
    )
    high_250d = max(highs[-250:])
    low_250d = min(lows[-250:])

    checks = {
        "close_above_ma50": bool(ma50 is not None and last_close > ma50),
        "ma50_above_ma150": bool(ma50 is not None and ma150 is not None and ma50 > ma150),
        "ma150_above_ma200": bool(ma150 is not None and ma200 is not None and ma150 > ma200),
        "ma200_uptrend": bool(ma200_slope_20d is not None and ma200_slope_20d > 0),
        "above_low_250d_30pct": bool(low_250d > 0 and last_close >= 1.3 * low_250d),
        "within_25pct_of_high_250d": bool(high_250d > 0 and last_close >= 0.75 * high_250d),
    }
    passed_count = sum(1 for ok in checks.values() if ok)
    tt_passed = bool(n >= 200 and all(checks.values()))

    contractions_pct, is_contracting = _extract_vcp_contractions(highs, lows)

    vcp_dryup_vol_ratio: float | None = None
    is_dryup = False
    if n >= 20:
        base_win = vols[-50:]
        avg_vol_50d = sum(base_win) / len(base_win)
        avg_vol_5d = sum(vols[-5:]) / 5.0
        if avg_vol_50d > 0:
            vcp_dryup_vol_ratio = round(avg_vol_5d / avg_vol_50d, 3)
            is_dryup = vcp_dryup_vol_ratio < 0.7

    pivot_20d = round(max(highs[-min(20, n) :]), 2)
    pivot_60d = round(max(highs[-60:]), 2) if n >= 60 else None
    pivot_120d = round(max(highs[-120:]), 2) if n >= 120 else None
    box_low_20d = round(min(lows[-min(20, n) :]), 2)
    prior_20d_high = (
        round(max(highs[-21:-1]), 2)
        if n >= 21
        else (round(max(highs[:-1]), 2) if n >= 2 else pivot_20d)
    )
    if n >= 2 and last_close > prior_20d_high:
        pivot_price = prior_20d_high
        breakout_bar_base = prior_20d_high
    else:
        pivot_price = pivot_20d
        breakout_bar_base = round(min(lows[-1], float(latest_bar.open)), 2)

    atr14, atr14_pct = _compute_atr14_ordered(ordered)

    # Intraday live_quote overlay
    use_live = False
    q_dt: datetime | None = None
    now_local: datetime | None = None
    if now is not None:
        now_local = now.astimezone(SHANGHAI_TZ) if now.tzinfo else now.replace(tzinfo=SHANGHAI_TZ)

    if live_quote is not None and _finite(live_quote.price) and live_quote.price > 0:
        q_dt = (
            live_quote.trade_time.astimezone(SHANGHAI_TZ)
            if live_quote.trade_time.tzinfo
            else live_quote.trade_time.replace(tzinfo=SHANGHAI_TZ)
        )
        if q_dt.date() > latest_bar.trade_date:
            use_live = True
        elif q_dt.date() == latest_bar.trade_date:
            # Bars already include this date; only overlay an active pre-close session quote.
            now_is_live = (
                now_local is None
                or (
                    now_local.date() == q_dt.date()
                    and _CALENDAR.is_live_polling_session(now_local)
                    and now_local.time() < time(15, 0)
                )
            )
            quote_is_live = _CALENDAR.is_live_polling_session(q_dt) and q_dt.time() < time(15, 0)
            if now_is_live and quote_is_live:
                use_live = True

    if use_live and live_quote is not None and q_dt is not None:
        price_basis = "intraday_quote"
        reference_price = float(live_quote.price)
        # Volume on live_quote is always accumulated up to q_dt, never a future/other-day `now`.
        elapsed_min = _elapsed_trading_minutes(q_dt)
        progress = elapsed_min / 240.0
        live_vol = max(0.0, _finite(live_quote.volume) or 0.0)
        avg_vol_base = sum(vols[-min(50, n) :]) / min(50, n)
        projected_vol_ratio = (
            round((live_vol / progress) / avg_vol_base, 3)
            if avg_vol_base > 0
            else None
        )
        as_of_date = q_dt.date().isoformat()
        intraday_elapsed_min: float | None = round(elapsed_min, 1)
    else:
        price_basis = "last_close"
        reference_price = float(latest_bar.close)
        projected_vol_ratio = None
        as_of_date = latest_bar.trade_date.isoformat()
        intraday_elapsed_min = None

    if pivot_price and pivot_price > 0 and math.isfinite(reference_price):
        pivot_distance_pct: float | None = round((reference_price - pivot_price) / pivot_price * 100.0, 2)
        if pivot_distance_pct < -3.0:
            buy_zone_status = "below_pivot"
        elif pivot_distance_pct <= 3.0:
            buy_zone_status = "in_buy_zone"
        elif pivot_distance_pct <= 5.0:
            buy_zone_status = "slightly_extended"
        else:
            buy_zone_status = "extended"
    else:
        pivot_distance_pct = None
        buy_zone_status = "unknown"

    swing_low_10d = min(lows[-min(10, n) :])
    struct_stop = swing_low_10d * 0.99
    atr_stop = (reference_price - 1.5 * atr14) if (atr14 is not None and atr14 > 0) else None

    stop_loss_price: float | None = None
    stop_loss_pct: float | None = None
    stop_loss_within_8pct = False
    stop_basis = "unavailable"
    target_2r: float | None = None
    target_3r: float | None = None
    rr_to_2r: float | None = None
    rr_to_3r: float | None = None

    if math.isfinite(reference_price) and reference_price > 0:
        stop_cands: list[tuple[str, float]] = []
        if 0 < struct_stop < reference_price:
            stop_cands.append(("10日结构低点下方1%", struct_stop))
        if atr_stop is not None and 0 < atr_stop < reference_price:
            stop_cands.append(("1.5x ATR14", atr_stop))
        if stop_cands:
            stop_basis, raw_stop = max(stop_cands, key=lambda item: item[1])
        else:
            stop_basis, raw_stop = "5%固定风控线", reference_price * 0.95

        stop_loss_price = round(raw_stop, 2)
        if stop_loss_price >= reference_price:
            stop_loss_price = round(reference_price * 0.98, 2)
        if stop_loss_price >= reference_price:
            stop_loss_price = round(reference_price * 0.98, 4)

        risk = reference_price - stop_loss_price
        stop_loss_pct = round((stop_loss_price - reference_price) / reference_price * 100.0, 2)
        stop_loss_within_8pct = abs(stop_loss_pct) <= 8.0
        if risk > 0:
            target_2r = round(reference_price + 2.0 * risk, 2)
            target_3r = round(reference_price + 3.0 * risk, 2)
            rr_to_2r = round((target_2r - reference_price) / risk, 2)
            rr_to_3r = round((target_3r - reference_price) / risk, 2)

    step = atr14 if (atr14 is not None and atr14 > 0) else (reference_price * 0.03 if reference_price > 0 else 0.0)
    probe_entry = (
        pivot_price
        if (pivot_price and pivot_price > 0 and buy_zone_status == "below_pivot")
        else round(reference_price, 2)
    )
    pyramid_levels = {
        "probe_entry": probe_entry,
        "probe_weight_pct": 25,
        "add_1_trigger": round(probe_entry + 0.5 * step, 2) if probe_entry > 0 else None,
        "add_1_weight_pct": 35,
        "add_2_trigger": round(probe_entry + 1.0 * step, 2) if probe_entry > 0 else None,
        "add_2_weight_pct": 40,
    }

    return {
        "has_data": True,
        "ts_code": latest_bar.ts_code,
        "as_of_date": as_of_date,
        "bars_count": n,
        "price_basis": price_basis,
        "reference_price": reference_price,
        "missing_history_warning": missing_history_warning,
        "intraday_elapsed_min": intraday_elapsed_min,
        "intraday_projected_vol_ratio": projected_vol_ratio,
        "trend_template": {
            "passed": tt_passed,
            "passed_count": passed_count,
            "total_checks": len(checks),
            "checks": checks,
            "ma50": round(ma50, 2) if ma50 is not None else None,
            "ma150": round(ma150, 2) if ma150 is not None else None,
            "ma200": round(ma200, 2) if ma200 is not None else None,
            "ma200_slope_20d": ma200_slope_20d,
            "high_250d": round(high_250d, 2),
            "low_250d": round(low_250d, 2),
        },
        "vcp": {
            "contractions_pct": contractions_pct,
            "is_contracting": is_contracting,
            "vcp_dryup_vol_ratio": vcp_dryup_vol_ratio,
            "is_dryup": is_dryup,
        },
        "pivots": {
            "pivot_price": pivot_price,
            "pivot_20d": pivot_20d,
            "pivot_60d": pivot_60d,
            "pivot_120d": pivot_120d,
            "box_low_20d": box_low_20d,
            "breakout_bar_base": breakout_bar_base,
            "pivot_distance_pct": pivot_distance_pct,
            "buy_zone_status": buy_zone_status,
        },
        "risk_plan": {
            "atr14": atr14,
            "atr14_pct": atr14_pct,
            "swing_low_10d": round(swing_low_10d, 2),
            "stop_loss_price": stop_loss_price,
            "stop_loss_pct": stop_loss_pct,
            "stop_loss_within_8pct": stop_loss_within_8pct,
            "stop_basis": stop_basis,
            "target_2r": target_2r,
            "target_3r": target_3r,
            "rr_to_2r": rr_to_2r,
            "rr_to_3r": rr_to_3r,
        },
        "pyramid_levels": pyramid_levels,
    }


def _assign_rps_percentiles(rows: list[dict[str, Any]], ret_key: str) -> dict[str, float | None]:
    valid: list[tuple[str, float]] = []
    for row in rows:
        code = str(row.get("ts_code") or "")
        val = _finite(row.get(ret_key))
        if code and val is not None:
            valid.append((code, val))
    m = len(valid)
    if m == 0:
        return {}
    if m == 1:
        return {valid[0][0]: 100.0}

    valid.sort(key=lambda item: item[1])
    scores: dict[str, float | None] = {}
    i = 0
    while i < m:
        j = i
        while j + 1 < m and valid[j + 1][1] == valid[i][1]:
            j += 1
        avg_idx = (i + j) / 2.0
        pct = round((avg_idx / (m - 1)) * 100.0, 2)
        for k in range(i, j + 1):
            scores[valid[k][0]] = pct
        i = j + 1
    return scores


def compute_rps_rankings(
    frame_rows: list[dict[str, Any]],
    *,
    window_days: int = 60,
    min_avg_amount_yi: float = 1.0,
) -> list[dict[str, Any]]:
    """Compute O'Neil RPS (0-100) percentile rankings and Stage-2 filter over market frame rows."""
    if not frame_rows:
        return []
    win = window_days if window_days in (20, 60, 120) else 60
    min_amt = max(0.0, float(min_avg_amount_yi)) * 1e8

    eligible: list[dict[str, Any]] = []
    for row in frame_rows:
        if bool(row.get("is_st")):
            continue
        latest_close = _finite(row.get("latest_close"))
        avg_amt = _finite(row.get("avg_amount_20d"))
        if latest_close is None or latest_close <= 0:
            continue
        if avg_amt is None or avg_amt < min_amt:
            continue
        eligible.append(row)

    if not eligible:
        return []

    rps20_map = _assign_rps_percentiles(eligible, "ret_20d")
    rps60_map = _assign_rps_percentiles(eligible, "ret_60d")
    rps120_map = _assign_rps_percentiles(eligible, "ret_120d")

    primary_key = f"rps_{win}"
    ret_primary_key = f"ret_{win}d"

    results: list[dict[str, Any]] = []
    for row in eligible:
        code = str(row["ts_code"])
        c = float(row["latest_close"])
        ma50 = _finite(row.get("ma50"))
        ma150 = _finite(row.get("ma150"))
        ma200 = _finite(row.get("ma200"))
        ma200_ago = _finite(row.get("ma200_20d_ago"))
        h250 = _finite(row.get("high_250d"))
        l250 = _finite(row.get("low_250d"))
        bars_cnt = int(row.get("bars_count") or 0)

        stage2_passed = bool(
            bars_cnt >= 200
            and ma50 is not None
            and ma150 is not None
            and ma200 is not None
            and ma200_ago is not None
            and h250 is not None
            and l250 is not None
            and h250 > 0
            and l250 > 0
            and c > ma50 > ma150 > ma200
            and ma200 > ma200_ago
            and c >= 1.3 * l250
            and c >= 0.75 * h250
        )
        dist_250d_high_pct = (
            round((c - h250) / h250 * 100.0, 2)
            if h250 is not None and h250 > 0
            else None
        )
        avg_amt_20d = float(row["avg_amount_20d"])
        rps_20 = rps20_map.get(code)
        rps_60 = rps60_map.get(code)
        rps_120 = rps120_map.get(code)
        item = {
            "ts_code": code,
            "name": str(row.get("name") or code),
            "industry": str(row.get("industry") or ""),
            "latest_close": round(c, 2),
            "avg_amount_yi": round(avg_amt_20d / 1e8, 2),
            "ret_20d": _finite(row.get("ret_20d")),
            "ret_60d": _finite(row.get("ret_60d")),
            "ret_120d": _finite(row.get("ret_120d")),
            "rps_20": rps_20,
            "rps_60": rps_60,
            "rps_120": rps_120,
            "rps": {"20": rps_20, "60": rps_60, "120": rps_120}.get(str(win)),
            "stage2_passed": stage2_passed,
            "dist_250d_high_pct": dist_250d_high_pct,
            "bars_count": bars_cnt,
        }
        results.append(item)

    results.sort(
        key=lambda r: (
            r[primary_key] is None,
            -(r[primary_key] if r[primary_key] is not None else -1.0),
            -(r[ret_primary_key] if r[ret_primary_key] is not None else -9999.0),
            r["ts_code"],
        )
    )
    for idx, item in enumerate(results, start=1):
        item["rank"] = idx
    return results


def _classify_emotion_stage(
    *,
    days_available: int,
    sealed_count: int,
    prev_sealed_count: int | None,
    limit_down_count: int,
    seal_rate_pct: float | None,
    max_boards: int,
    promo_1_to_2: float | None,
    promo_2plus: float | None,
    prev_avg_pct: float | None,
    nuclear_pct: float | None,
) -> tuple[str, int, str]:
    if days_available == 0:
        return "数据缺失", 20, "0-20%"

    if days_available < 2:
        if sealed_count <= 20 or limit_down_count >= 15:
            return "冰点防守", 20, "0-20%"
        if sealed_count >= 80 and (seal_rate_pct or 0.0) >= 75.0:
            return "高潮过热", 60, "40-60%"
        if sealed_count >= 35 and (seal_rate_pct or 0.0) >= 65.0:
            return "主升发酵", 70, "50-70%"
        return "高位分歧", 45, "30-50%"

    # 1) Retreating / severe negative feedback
    if (
        (nuclear_pct is not None and nuclear_pct >= 25.0)
        or (prev_avg_pct is not None and prev_avg_pct <= -1.5)
        or (
            limit_down_count >= 10
            and prev_avg_pct is not None
            and prev_avg_pct < 0
            and (promo_1_to_2 is not None and promo_1_to_2 < 12.0)
        )
    ):
        return "退潮期", 20, "0-20%"

    # 2) Freezing defense
    if sealed_count <= 20 or (limit_down_count >= 15 and sealed_count < 35):
        if prev_avg_pct is not None and prev_avg_pct > 0.5 and (nuclear_pct or 0.0) < 15.0:
            return "冰点修复", 40, "20-40%"
        return "冰点防守", 20, "0-20%"

    # 3) Climax / overheated
    if (
        sealed_count >= 90
        or (
            max_boards >= 6
            and (seal_rate_pct or 0.0) >= 75.0
            and (prev_avg_pct or 0.0) >= 3.5
            and (promo_1_to_2 or 0.0) >= 30.0
        )
    ):
        return "高潮过热", 60, "40-60%"

    # 4) Recovery from low base
    if (
        prev_sealed_count is not None
        and prev_sealed_count <= 30
        and sealed_count > prev_sealed_count
        and (prev_avg_pct or 0.0) > 0.0
        and (nuclear_pct or 0.0) < 15.0
        and max_boards <= 4
    ):
        return "冰点修复", 40, "20-40%"

    # 5) Main expansion
    if (
        sealed_count >= 35
        and (seal_rate_pct is None or seal_rate_pct >= 65.0)
        and (prev_avg_pct is None or prev_avg_pct >= 1.0)
        and (nuclear_pct is None or nuclear_pct <= 15.0)
        and (promo_1_to_2 is None or promo_1_to_2 >= 15.0)
        and max_boards >= 3
    ):
        return "主升发酵", 80, "60-80%"

    # 6) High-level divergence
    return "高位分歧", 50, "30-50%"


def compute_emotion_cycle(
    daily_limit_ups: dict[date, list[LimitUpItem]],
    next_day_returns: dict[tuple[str, date], float],
    *,
    days: int = 5,
) -> dict[str, Any]:
    """Compute A-share short-term emotion cycle series, promotion rates, nuclear-button ratio, and stage.

    ``next_day_returns`` maps ``(ts_code, prior_limit_up_date) -> next_trading_day_change_pct``.
    Explicitly marks ``is_degraded=True`` when fewer than 2 days of history exist.
    """
    all_dates = sorted(daily_limit_ups.keys())
    days_available = len(all_dates)
    if days_available == 0:
        return {
            "as_of_date": None,
            "days_requested": days,
            "days_available": 0,
            "is_degraded": True,
            "degraded_reason": "暂无涨跌停历史归档数据",
            "sealed_count": 0,
            "broken_count": 0,
            "limit_down_count": 0,
            "seal_rate_pct": None,
            "max_consecutive_boards": 0,
            "promotion_1_to_2_pct": None,
            "promotion_2plus_pct": None,
            "prev_limit_up_avg_pct": None,
            "nuclear_button_pct": None,
            "cycle_stage": "数据缺失",
            "position_cap_pct": 20,
            "position_cap_range": "0-20%",
            "daily_series": [],
        }

    series: list[dict[str, Any]] = []
    for idx, td in enumerate(all_dates):
        items = daily_limit_ups[td]
        sealed_items = [it for it in items if it.status == "SEALED"]
        broken_items = [it for it in items if it.status == "BROKEN"]
        limit_down_items = [it for it in items if it.status == "LIMIT_DOWN"]

        sealed_count = len(sealed_items)
        broken_count = len(broken_items)
        limit_down_count = len(limit_down_items)
        attempts = sealed_count + broken_count
        seal_rate_pct = round(sealed_count / attempts * 100.0, 2) if attempts > 0 else None
        max_boards = max(
            (int(it.consecutive_days) for it in sealed_items if it.consecutive_days is not None),
            default=(1 if sealed_items else 0),
        )

        promo_1_to_2: float | None = None
        promo_2plus: float | None = None
        prev_avg_pct: float | None = None
        nuclear_pct: float | None = None

        if idx > 0:
            prev_d = all_dates[idx - 1]
            prev_sealed = [it for it in daily_limit_ups[prev_d] if it.status == "SEALED"]
            today_sealed_codes = {it.ts_code for it in sealed_items}

            prev_1b = [it for it in prev_sealed if (it.consecutive_days or 1) == 1]
            if prev_1b:
                promoted_1 = sum(1 for it in prev_1b if it.ts_code in today_sealed_codes)
                promo_1_to_2 = round(promoted_1 / len(prev_1b) * 100.0, 2)

            prev_2p = [it for it in prev_sealed if (it.consecutive_days or 1) >= 2]
            if prev_2p:
                promoted_2 = sum(1 for it in prev_2p if it.ts_code in today_sealed_codes)
                promo_2plus = round(promoted_2 / len(prev_2p) * 100.0, 2)

            rets: list[float] = []
            for it in prev_sealed:
                val = _finite(next_day_returns.get((it.ts_code, prev_d)))
                if val is not None:
                    rets.append(val)
            if rets:
                prev_avg_pct = round(sum(rets) / len(rets), 2)
                nuclear_cnt = sum(1 for r in rets if r <= -5.0)
                nuclear_pct = round(nuclear_cnt / len(rets) * 100.0, 2)

        series.append(
            {
                "trade_date": td.isoformat(),
                "sealed_count": sealed_count,
                "broken_count": broken_count,
                "limit_down_count": limit_down_count,
                "seal_rate_pct": seal_rate_pct,
                "max_consecutive_boards": max_boards,
                "promotion_1_to_2_pct": promo_1_to_2,
                "promotion_2plus_pct": promo_2plus,
                "prev_limit_up_avg_pct": prev_avg_pct,
                "nuclear_button_pct": nuclear_pct,
            }
        )

    latest = series[-1]
    prev_entry = series[-2] if len(series) >= 2 else None
    stage, cap_pct, cap_range = _classify_emotion_stage(
        days_available=days_available,
        sealed_count=latest["sealed_count"],
        prev_sealed_count=prev_entry["sealed_count"] if prev_entry else None,
        limit_down_count=latest["limit_down_count"],
        seal_rate_pct=latest["seal_rate_pct"],
        max_boards=latest["max_consecutive_boards"],
        promo_1_to_2=latest["promotion_1_to_2_pct"],
        promo_2plus=latest["promotion_2plus_pct"],
        prev_avg_pct=latest["prev_limit_up_avg_pct"],
        nuclear_pct=latest["nuclear_button_pct"],
    )

    is_degraded = days_available < 2
    degraded_reason = (
        f"历史涨跌停归档仅 {days_available} 日（不足 2 日），无法计算连板晋级率与昨涨停溢价"
        if is_degraded
        else None
    )

    return {
        "as_of_date": latest["trade_date"],
        "days_requested": days,
        "days_available": days_available,
        "is_degraded": is_degraded,
        "degraded_reason": degraded_reason,
        "sealed_count": latest["sealed_count"],
        "broken_count": latest["broken_count"],
        "limit_down_count": latest["limit_down_count"],
        "seal_rate_pct": latest["seal_rate_pct"],
        "max_consecutive_boards": latest["max_consecutive_boards"],
        "promotion_1_to_2_pct": latest["promotion_1_to_2_pct"],
        "promotion_2plus_pct": latest["promotion_2plus_pct"],
        "prev_limit_up_avg_pct": latest["prev_limit_up_avg_pct"],
        "nuclear_button_pct": latest["nuclear_button_pct"],
        "cycle_stage": stage,
        "position_cap_pct": cap_pct,
        "position_cap_range": cap_range,
        "daily_series": series[-max(1, days) :],
    }
