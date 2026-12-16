from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.core.calendar import TradingCalendar
from app.core.crypto import SecretBox, mask_secret
from app.core.rules import calc_limit_prices, get_limit_ratio, infer_board, normalize_ts_code

TZ = ZoneInfo("Asia/Shanghai")


def test_secret_box_roundtrip_and_mask() -> None:
    box = SecretBox("unit-test-secret")
    cipher = box.encrypt("sk-1234567890abcdef")
    assert "sk-1234567890abcdef" not in cipher
    assert box.decrypt(cipher) == "sk-1234567890abcdef"
    assert mask_secret("sk-1234567890abcdef") == "sk-****cdef"


def test_normalize_ts_code_and_board() -> None:
    assert normalize_ts_code("sh600519") == "600519.SH"
    assert normalize_ts_code("sz300308") == "300308.SZ"
    assert normalize_ts_code("1.600519") == "600519.SH"
    assert normalize_ts_code("688041") == "688041.SH"
    assert normalize_ts_code("920001.bj") == "920001.BJ"
    assert infer_board("600519.SH") == "MAIN"
    assert infer_board("300308.SZ") == "CHINEXT"
    assert infer_board("688041.SH") == "STAR"
    assert infer_board("920001.BJ") == "BSE"


def test_historical_limit_ratio_chinext_boundary_and_st() -> None:
    # Review Focus #2: ChiNext switched 10% -> 20% on 2020-08-24
    assert get_limit_ratio("CHINEXT", False, date(2020, 8, 21)) == 0.10
    assert get_limit_ratio("CHINEXT", False, date(2020, 8, 24)) == 0.20
    assert get_limit_ratio("MAIN", True, date(2026, 12, 10)) == 0.05
    assert get_limit_ratio("STAR", False, date(2026, 12, 10)) == 0.20
    assert get_limit_ratio("BSE", False, date(2026, 12, 10)) == 0.30
    assert get_limit_ratio("STAR", False, date(2026, 12, 10), is_ipo_first_5d=True) is None
    assert calc_limit_prices(10.00, 0.10) == (11.00, 9.00)


def test_trading_calendar_sessions() -> None:
    cal = TradingCalendar()
    assert cal.is_trading_day(date(2026, 12, 10)) is True
    assert cal.is_trading_day(date(2026, 12, 12)) is False
    assert cal.get_session(datetime(2026, 12, 10, 9, 20, tzinfo=TZ)) == "AUCTION"
    assert cal.get_session(datetime(2026, 12, 10, 10, 30, tzinfo=TZ)) == "INTRADAY"
    assert cal.get_session(datetime(2026, 12, 10, 12, 0, tzinfo=TZ)) == "NOON_BREAK"
    assert cal.get_session(datetime(2026, 12, 10, 15, 30, tzinfo=TZ)) == "POST"
    assert cal.get_session(datetime(2026, 12, 12, 10, 30, tzinfo=TZ)) == "CLOSED"
