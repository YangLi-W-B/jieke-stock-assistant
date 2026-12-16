from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Optional

from app.core.calendar import SHANGHAI_TZ, TradingCalendar
from app.scheduler.models import CalendarMode


def _parse_cron_field(token: str, min_val: int, max_val: int, *, normalize_dow: bool = False) -> set[int]:
    out: set[int] = set()
    for part in token.split(","):
        p = part.strip()
        if not p:
            continue
        step = 1
        if "/" in p:
            base, step_str = p.split("/", 1)
            step = int(step_str)
            if step <= 0:
                raise ValueError(f"Invalid cron step: {token}")
        else:
            base = p
        if base == "*":
            lo, hi = min_val, max_val
        elif "-" in base:
            a, b = base.split("-", 1)
            lo, hi = int(a), int(b)
        else:
            lo = hi = int(base)
        if lo < min_val or hi > max_val or lo > hi:
            raise ValueError(f"Cron value out of range ({min_val}-{max_val}): {token}")
        for v in range(lo, hi + 1, step):
            if normalize_dow and v == 7:
                out.add(0)
            else:
                out.add(v)
    if not out:
        raise ValueError(f"Empty cron field: {token}")
    return out


def parse_cron_expr(cron_expr: str) -> tuple[set[int], set[int], set[int], set[int], set[int]]:
    """Parse standard 5-field cron expression: minute hour day_of_month month day_of_week (0/7=Sun, 1=Mon..6=Sat)."""
    parts = cron_expr.strip().split()
    if len(parts) != 5:
        raise ValueError("Cron 表达式必须包含 5 段（分 时 日 月 周），如：50 8 * * 1-5")
    mins = _parse_cron_field(parts[0], 0, 59)
    hours = _parse_cron_field(parts[1], 0, 23)
    doms = _parse_cron_field(parts[2], 1, 31)
    months = _parse_cron_field(parts[3], 1, 12)
    dows = _parse_cron_field(parts[4], 0, 7, normalize_dow=True)
    return mins, hours, doms, months, dows


def validate_cron_expr(cron_expr: str) -> None:
    parse_cron_expr(cron_expr)


def _cron_dow(d: date) -> int:
    # Python weekday(): Mon=0..Sat=5, Sun=6 -> Cron dow: Sun=0, Mon=1..Sat=6
    return (d.weekday() + 1) % 7


def _date_allowed(d: date, calendar_mode: CalendarMode, calendar: TradingCalendar) -> bool:
    if calendar_mode == "TRADING_DAY_ONLY":
        return calendar.is_trading_day(d)
    return True


def should_fire_at(
    cron_expr: str,
    calendar_mode: CalendarMode,
    calendar: TradingCalendar,
    dt: datetime,
) -> bool:
    local = dt.astimezone(SHANGHAI_TZ) if dt.tzinfo else dt.replace(tzinfo=SHANGHAI_TZ)
    if not _date_allowed(local.date(), calendar_mode, calendar):
        return False
    mins, hours, doms, months, dows = parse_cron_expr(cron_expr)
    return (
        local.minute in mins
        and local.hour in hours
        and local.day in doms
        and local.month in months
        and _cron_dow(local.date()) in dows
    )


def compute_next_run(
    cron_expr: str,
    calendar_mode: CalendarMode,
    calendar: TradingCalendar,
    after_dt: Optional[datetime] = None,
) -> Optional[datetime]:
    """Compute the next Asia/Shanghai firing timestamp strictly after after_dt, skipping closed holidays."""
    mins, hours, doms, months, dows = parse_cron_expr(cron_expr)
    sorted_hours = sorted(hours)
    sorted_mins = sorted(mins)

    base = after_dt or datetime.now(SHANGHAI_TZ)
    local = base.astimezone(SHANGHAI_TZ) if base.tzinfo else base.replace(tzinfo=SHANGHAI_TZ)
    start_dt = local.replace(second=0, microsecond=0) + timedelta(minutes=1)

    for day_offset in range(0, 367):
        cand_date = start_dt.date() + timedelta(days=day_offset)
        if cand_date.month not in months:
            continue
        if cand_date.day not in doms:
            continue
        if _cron_dow(cand_date) not in dows:
            continue
        if not _date_allowed(cand_date, calendar_mode, calendar):
            continue

        for h in sorted_hours:
            if day_offset == 0 and h < start_dt.hour:
                continue
            for m in sorted_mins:
                if day_offset == 0 and h == start_dt.hour and m < start_dt.minute:
                    continue
                return datetime(cand_date.year, cand_date.month, cand_date.day, h, m, tzinfo=SHANGHAI_TZ)
    return None
