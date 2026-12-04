from datetime import date, datetime, timezone

import pytest

from gfms.core import ruleset as rs
from gfms.core.calendar import (
    CalendarRangeError,
    SessionState,
    TradingCalendar,
    to_epoch_ms,
)


def utc_ms(year: int, month: int, day: int, hour: int, minute: int = 0) -> int:
    return to_epoch_ms(datetime(year, month, day, hour, minute, tzinfo=timezone.utc))


def make_calendar(ruleset, tz: str, holidays: tuple[str, ...] = (), years: tuple[int, ...] = (2026,)) -> TradingCalendar:
    return TradingCalendar(tz, ruleset.sessions, frozenset(holidays), frozenset(years))


def test_us_session_crosses_daylight_saving() -> None:
    cal = make_calendar(rs.US, "America/New_York")
    # 2026-03-08 美东进入夏令时：前一天 09:30 EST = 14:30 UTC，后一周 09:30 EDT = 13:30 UTC
    assert cal.open_ms(date(2026, 3, 6)) == utc_ms(2026, 3, 6, 14, 30)
    assert cal.open_ms(date(2026, 3, 13)) == utc_ms(2026, 3, 13, 13, 30)
    assert cal.close_ms(date(2026, 3, 6)) == utc_ms(2026, 3, 6, 21, 0)
    assert cal.close_ms(date(2026, 3, 13)) == utc_ms(2026, 3, 13, 20, 0)


def test_europe_session_crosses_daylight_saving() -> None:
    cal = make_calendar(rs.EU, "Europe/London")
    # 2026-03-29 英国进入夏令时
    assert cal.open_ms(date(2026, 3, 27)) == utc_ms(2026, 3, 27, 8, 0)
    assert cal.open_ms(date(2026, 4, 3)) == utc_ms(2026, 4, 3, 7, 0)


def test_asia_sessions_have_no_daylight_saving() -> None:
    cn = make_calendar(rs.CN, "Asia/Shanghai")
    jp = make_calendar(rs.JP, "Asia/Tokyo")
    assert cn.open_ms(date(2026, 3, 6)) == utc_ms(2026, 3, 6, 1, 30)
    assert cn.open_ms(date(2026, 3, 13)) == utc_ms(2026, 3, 13, 1, 30)
    assert jp.open_ms(date(2026, 3, 6)) == utc_ms(2026, 3, 6, 0, 0)
    assert jp.close_ms(date(2026, 3, 6)) == utc_ms(2026, 3, 6, 6, 0)


def test_session_states_include_lunch_break() -> None:
    cal = make_calendar(rs.CN, "Asia/Shanghai")
    day = date(2026, 3, 6)
    assert cal.session_state(utc_ms(2026, 3, 6, 0, 30)) is SessionState.PRE_OPEN
    assert cal.session_state(utc_ms(2026, 3, 6, 2, 0)) is SessionState.CONTINUOUS
    assert cal.session_state(utc_ms(2026, 3, 6, 4, 0)) is SessionState.LUNCH
    assert cal.session_state(utc_ms(2026, 3, 6, 6, 0)) is SessionState.CONTINUOUS
    assert cal.session_state(utc_ms(2026, 3, 6, 8, 0)) is SessionState.CLOSED
    assert cal.is_trading_day(day)


def test_weekend_and_holiday_are_closed() -> None:
    cal = make_calendar(rs.CN, "Asia/Shanghai", holidays=("2026-10-01",))
    assert not cal.is_trading_day(date(2026, 3, 7))  # 周六
    assert not cal.is_trading_day(date(2026, 10, 1))
    assert cal.session_state(utc_ms(2026, 10, 1, 2, 0)) is SessionState.HOLIDAY


def test_calendar_out_of_range_raises() -> None:
    cal = make_calendar(rs.US, "America/New_York", years=(2026,))
    with pytest.raises(CalendarRangeError):
        cal.is_trading_day(date(2030, 1, 2))


def test_next_trading_day_skips_weekend() -> None:
    cal = make_calendar(rs.US, "America/New_York")
    assert cal.next_trading_day(date(2026, 3, 6)) == date(2026, 3, 9)
