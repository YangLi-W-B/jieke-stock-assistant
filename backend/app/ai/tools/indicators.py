from __future__ import annotations

import math
from typing import Any

from app.domain.models import DailyBar


def _sma(values: list[float], n: int) -> float | None:
    if len(values) < n:
        return None
    return round(sum(values[-n:]) / n, 3)


def _ema_series(values: list[float], n: int) -> list[float]:
    if not values:
        return []
    alpha = 2.0 / (n + 1.0)
    out = [values[0]]
    for v in values[1:]:
        out.append(alpha * v + (1.0 - alpha) * out[-1])
    return out


def _compute_atr14_ordered(ordered: list[DailyBar]) -> tuple[float | None, float | None]:
    """Compute 14-period True Range SMA and ATR% relative to latest close on date-sorted bars."""
    if len(ordered) < 14:
        return None, None
    trs: list[float] = []
    for idx, bar in enumerate(ordered):
        hi = float(bar.high)
        lo = float(bar.low)
        if idx == 0:
            prev_close = float(bar.pre_close) if bar.pre_close and bar.pre_close > 0 else float(bar.close)
        else:
            prev_close = float(ordered[idx - 1].close) if ordered[idx - 1].close > 0 else float(bar.pre_close)
        tr = max(0.0, hi - lo, abs(hi - prev_close), abs(lo - prev_close))
        if math.isfinite(tr):
            trs.append(tr)
    if len(trs) < 14:
        return None, None
    atr_raw = sum(trs[-14:]) / 14.0
    if not math.isfinite(atr_raw):
        return None, None
    latest_close = float(ordered[-1].close)
    atr14 = round(atr_raw, 3)
    atr14_pct = (
        round(atr_raw / latest_close * 100.0, 2)
        if latest_close > 0 and math.isfinite(latest_close)
        else None
    )
    return atr14, atr14_pct


def compute_atr14(bars: list[DailyBar]) -> tuple[float | None, float | None]:
    """Compute 14-period True Range SMA and ATR% relative to latest close."""
    if len(bars) < 14:
        return None, None
    ordered = sorted(bars, key=lambda b: b.trade_date)
    return _compute_atr14_ordered(ordered)


def compute_technical_summary(bars: list[DailyBar]) -> dict[str, Any]:
    """Deterministic Python calculation of MA/MACD/KDJ/RSI14/BOLL/ATR14 & support/resistance over DailyBar[]."""
    if not bars:
        return {"has_data": False, "signals": ["暂无历史日线数据"]}

    ordered = sorted(bars, key=lambda b: b.trade_date)
    closes = [b.close for b in ordered]
    highs = [b.high for b in ordered]
    lows = [b.low for b in ordered]
    vols = [b.volume for b in ordered]
    latest = ordered[-1]

    ma5 = _sma(closes, 5)
    ma10 = _sma(closes, 10)
    ma20 = _sma(closes, 20)
    ma60 = _sma(closes, 60)
    ma120 = _sma(closes, 120)
    ma250 = _sma(closes, 250)
    atr14, atr14_pct = _compute_atr14_ordered(ordered)

    # MACD (12, 26, 9)
    ema12 = _ema_series(closes, 12)
    ema26 = _ema_series(closes, 26)
    dif_series = [a - b for a, b in zip(ema12, ema26)]
    dea_series = _ema_series(dif_series, 9)
    dif = round(dif_series[-1], 3)
    dea = round(dea_series[-1], 3)
    macd_hist = round((dif - dea) * 2.0, 3)

    # RSI14
    rsi14 = 50.0
    if len(closes) >= 15:
        gains = []
        losses = []
        for i in range(len(closes) - 14, len(closes)):
            diff = closes[i] - closes[i - 1]
            gains.append(max(diff, 0.0))
            losses.append(max(-diff, 0.0))
        avg_g = sum(gains) / 14.0
        avg_l = sum(losses) / 14.0
        if avg_l == 0:
            rsi14 = 100.0 if avg_g > 0 else 50.0
        else:
            rs = avg_g / avg_l
            rsi14 = round(100.0 - (100.0 / (1.0 + rs)), 2)

    # KDJ (9, 3, 3)
    k_val, d_val = 50.0, 50.0
    for i in range(len(ordered)):
        lo_n = min(lows[max(0, i - 8) : i + 1])
        hi_n = max(highs[max(0, i - 8) : i + 1])
        rsv = 50.0 if hi_n == lo_n else (closes[i] - lo_n) / (hi_n - lo_n) * 100.0
        k_val = (2.0 / 3.0) * k_val + (1.0 / 3.0) * rsv
        d_val = (2.0 / 3.0) * d_val + (1.0 / 3.0) * k_val
    j_val = 3.0 * k_val - 2.0 * d_val

    # BOLL (20, 2)
    boll: dict[str, float | None] = {"mid": ma20, "upper": None, "lower": None}
    if ma20 is not None and len(closes) >= 20:
        win = closes[-20:]
        var = sum((x - ma20) ** 2 for x in win) / len(win)
        std = math.sqrt(var)
        boll = {
            "mid": round(ma20, 2),
            "upper": round(ma20 + 2.0 * std, 2),
            "lower": round(ma20 - 2.0 * std, 2),
        }

    win20_hi = max(highs[-20:])
    win20_lo = min(lows[-20:])
    win250_hi = max(highs[-250:])
    dist_20d_high_pct = (
        round((latest.close - win20_hi) / win20_hi * 100.0, 2)
        if win20_hi > 0 and math.isfinite(win20_hi) and math.isfinite(latest.close)
        else None
    )
    dist_250d_high_pct = (
        round((latest.close - win250_hi) / win250_hi * 100.0, 2)
        if win250_hi > 0 and math.isfinite(win250_hi) and math.isfinite(latest.close)
        else None
    )
    vol_ma5 = _sma(vols, 5) or latest.volume
    vol_ratio_5d = round(latest.volume / vol_ma5, 2) if vol_ma5 > 0 else 1.0

    signals: list[str] = []
    if ma5 and ma10 and ma20 and ma5 > ma10 > ma20:
        signals.append("多头排列")
    elif ma5 and ma10 and ma20 and ma5 < ma10 < ma20:
        signals.append("空头排列")
    if len(dif_series) >= 2 and dif_series[-2] <= dea_series[-2] and dif_series[-1] > dea_series[-1]:
        signals.append("MACD金叉")
    elif len(dif_series) >= 2 and dif_series[-2] >= dea_series[-2] and dif_series[-1] < dea_series[-1]:
        signals.append("MACD死叉")
    if rsi14 >= 75:
        signals.append("RSI超买")
    elif rsi14 <= 25:
        signals.append("RSI超卖")
    if vol_ratio_5d >= 1.8 and latest.change_pct > 0:
        signals.append("放量上攻")
    if len(ordered) >= 5 and latest.close >= win20_hi * 0.99:
        signals.append("逼近20日新高")

    return {
        "has_data": True,
        "trade_date": latest.trade_date.isoformat(),
        "bars_count": len(ordered),
        "latest_close": round(latest.close, 2),
        "change_pct": round(latest.change_pct, 2),
        "ma5": round(ma5, 2) if ma5 is not None else None,
        "ma10": round(ma10, 2) if ma10 is not None else None,
        "ma20": round(ma20, 2) if ma20 is not None else None,
        "ma60": round(ma60, 2) if ma60 is not None else None,
        "ma120": round(ma120, 2) if ma120 is not None else None,
        "ma250": round(ma250, 2) if ma250 is not None else None,
        "atr14": atr14,
        "atr14_pct": atr14_pct,
        "dist_20d_high_pct": dist_20d_high_pct,
        "dist_250d_high_pct": dist_250d_high_pct,
        "macd": {"dif": dif, "dea": dea, "hist": macd_hist},
        "kdj": {"k": round(k_val, 1), "d": round(d_val, 1), "j": round(j_val, 1)},
        "rsi14": rsi14,
        "boll": boll,
        "support_20d": round(win20_lo, 2),
        "resistance_20d": round(win20_hi, 2),
        "vol_ratio_5d": vol_ratio_5d,
        "signals": signals or ["震荡整理"],
    }
