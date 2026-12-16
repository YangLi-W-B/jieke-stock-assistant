from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Iterable, Literal
from zoneinfo import ZoneInfo

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
MarketSession = Literal["PRE", "AUCTION", "INTRADAY", "NOON_BREAK", "POST", "CLOSED"]

# Built-in fallback statutory A-share holidays (2024-2026); can be augmented from synced calendar
_BUILTIN_HOLIDAYS: set[date] = {
    # 2025 major holidays
    date(2025, 1, 1),
    date(2025, 1, 28), date(2025, 1, 29), date(2025, 1, 30), date(2025, 1, 31),
    date(2025, 2, 3), date(2025, 2, 4),
    date(2025, 4, 4),
    date(2025, 5, 1), date(2025, 5, 2), date(2025, 5, 5),
    date(2025, 6, 2),
    date(2025, 10, 1), date(2025, 10, 2), date(2025, 10, 3),
    date(2025, 10, 6), date(2025, 10, 7), date(2025, 10, 8),
    # 2026 major holidays
    date(2026, 1, 1), date(2026, 1, 2),
    date(2026, 2, 16), date(2026, 2, 17), date(2026, 2, 18), date(2026, 2, 19), date(2026, 2, 20),
    date(2026, 4, 6),
    date(2026, 5, 1), date(2026, 5, 4), date(2026, 5, 5),
    date(2026, 6, 19),
    date(2026, 9, 25),
    date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 5), date(2026, 10, 6), date(2026, 10, 7),
}


class TradingCalendar:
    """A-share trading day and intraday session calendar in Asia/Shanghai (UTC+8)."""

    def __init__(self, extra_holidays: Iterable[date] = ()) -> None:
        self._holidays: set[date] = set(_BUILTIN_HOLIDAYS) | set(extra_holidays)

    def add_holidays(self, holidays: Iterable[date]) -> None:
        self._holidays.update(holidays)

    def is_trading_day(self, d: date) -> bool:
        if d.weekday() >= 5:
            return False
        return d not in self._holidays

    def last_trading_day(self, d: date) -> date:
        cur = d
        for _ in range(30):
            if self.is_trading_day(cur):
                return cur
            cur -= timedelta(days=1)
        return d

    def previous_trading_day(self, d: date) -> date:
        return self.last_trading_day(d - timedelta(days=1))

    def get_session(self, dt: datetime | None = None) -> MarketSession:
        if dt is None:
            now = datetime.now(SHANGHAI_TZ)
        elif dt.tzinfo is None:
            now = dt.replace(tzinfo=SHANGHAI_TZ)
        else:
            now = dt.astimezone(SHANGHAI_TZ)
        if not self.is_trading_day(now.date()):
            return "CLOSED"
        t = now.time()
        if t < time(9, 15):
            return "PRE"
        if time(9, 15) <= t < time(9, 30):
            return "AUCTION"
        if time(9, 30) <= t <= time(11, 30):
            return "INTRADAY"
        if time(11, 30) < t < time(13, 0):
            return "NOON_BREAK"
        if time(13, 0) <= t <= time(15, 0):
            return "INTRADAY"
        return "POST"

    def is_live_polling_session(self, dt: datetime | None = None) -> bool:
        return self.get_session(dt) in ("AUCTION", "INTRADAY")

    def market_data_day(self, dt: datetime) -> date:
        local = dt.astimezone(SHANGHAI_TZ) if dt.tzinfo else dt.replace(tzinfo=SHANGHAI_TZ)
        if self.get_session(local) == "PRE":
            return self.previous_trading_day(local.date())
        return self.last_trading_day(local.date())

    def completed_session_day(self, dt: datetime) -> date:
        day = self.market_data_day(dt)
        if self.get_session(dt) in ("AUCTION", "INTRADAY", "NOON_BREAK"):
            return self.previous_trading_day(day)
        return day
