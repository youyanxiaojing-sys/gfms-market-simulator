from datetime import date

from gfms.content.holidays import HOLIDAYS_2026, VERIFICATION
from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar

TZ = {"US": "America/New_York", "CN": "Asia/Shanghai", "JP": "Asia/Tokyo", "EU": "Europe/London"}


def calendar_for(key: str) -> TradingCalendar:
    return TradingCalendar(TZ[key], rs.RULESETS[key].sessions, HOLIDAYS_2026[key], frozenset({2026}))


def test_known_holidays_are_closed() -> None:
    assert not calendar_for("US").is_trading_day(date(2026, 7, 3))
    assert not calendar_for("CN").is_trading_day(date(2026, 10, 1))
    assert not calendar_for("JP").is_trading_day(date(2026, 1, 1))
    assert not calendar_for("EU").is_trading_day(date(2026, 12, 25))


def test_normal_days_are_open() -> None:
    assert calendar_for("US").is_trading_day(date(2026, 3, 2))
    assert calendar_for("CN").is_trading_day(date(2026, 3, 2))


def test_holidays_are_marked_pending_verification() -> None:
    assert "待确认" in VERIFICATION
