from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal, Optional

Exchange = Literal["SH", "SZ", "BJ"]
Board = Literal["MAIN", "CHINEXT", "STAR", "BSE"]

CHINEXT_REFORM_DATE = date(2020, 8, 24)

_EXCHANGE_PREFIX_RE = re.compile(r"^(sh|sz|bj)[._-]?(\d{6})$", re.IGNORECASE)
_CANONICAL_RE = re.compile(r"^(\d{6})\.(sh|sz|bj)$", re.IGNORECASE)
_SIX_DIGIT_RE = re.compile(r"^(\d{6})$")


def infer_exchange(symbol: str) -> Exchange:
    if symbol.startswith(("6", "5", "9")):
        # Note: 920xxx is Beijing Stock Exchange (BSE) new code segment since 2024
        if symbol.startswith("920"):
            return "BJ"
        return "SH"
    if symbol.startswith(("0", "3", "1", "2")):
        return "SZ"
    if symbol.startswith(("43", "83", "87", "88", "82", "40")):
        return "BJ"
    raise ValueError(f"Cannot infer A-share exchange for symbol: {symbol}")


def normalize_ts_code(raw: str) -> str:
    """Normalize vendor-specific A-share codes into canonical XXXXXX.SH|SZ|BJ format."""
    text = raw.strip()
    if m := _CANONICAL_RE.match(text):
        return f"{m.group(1)}.{m.group(2).upper()}"
    if m := _EXCHANGE_PREFIX_RE.match(text):
        return f"{m.group(2)}.{m.group(1).upper()}"
    # EastMoney format like "1.600519" (1=SH, 0=SZ/BJ)
    if "." in text:
        parts = text.split(".", 1)
        if parts[0] in ("0", "1") and _SIX_DIGIT_RE.match(parts[1]):
            symbol = parts[1]
            ex: Exchange = "SH" if parts[0] == "1" else infer_exchange(symbol)
            return f"{symbol}.{ex}"
    if m := _SIX_DIGIT_RE.match(text):
        symbol = m.group(1)
        return f"{symbol}.{infer_exchange(symbol)}"
    raise ValueError(f"Invalid A-share stock code: {raw!r}")


def split_ts_code(ts_code: str) -> tuple[str, Exchange]:
    canon = normalize_ts_code(ts_code)
    symbol, ex = canon.split(".")
    return symbol, ex  # type: ignore[return-value]


def infer_board(ts_code: str) -> Board:
    symbol, ex = split_ts_code(ts_code)
    if ex == "BJ":
        return "BSE"
    if ex == "SH" and symbol.startswith(("688", "689")):
        return "STAR"
    if ex == "SZ" and symbol.startswith(("300", "301")):
        return "CHINEXT"
    return "MAIN"


def get_limit_ratio(
    board: Board,
    is_st: bool,
    trade_date: date,
    is_ipo_first_5d: bool = False,
) -> Optional[float]:
    """Return A-share daily price limit ratio honoring historical reform effective dates."""
    if is_ipo_first_5d:
        return None
    if board == "BSE":
        return 0.30
    if board == "STAR":
        return 0.20
    if board == "CHINEXT":
        if trade_date >= CHINEXT_REFORM_DATE:
            return 0.20
        return 0.05 if is_st else 0.10
    # MAIN board
    return 0.05 if is_st else 0.10


def calc_limit_prices(
    pre_close: float,
    ratio: Optional[float],
) -> tuple[Optional[float], Optional[float]]:
    """Compute exact 2-decimal half-up A-share limit-up and limit-down prices."""
    if ratio is None or pre_close <= 0:
        return None, None
    base = Decimal(str(pre_close))
    r = Decimal(str(ratio))
    up = float((base * (Decimal("1") + r)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    down = float((base * (Decimal("1") - r)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return up, down
