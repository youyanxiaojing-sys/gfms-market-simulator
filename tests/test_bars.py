from datetime import date

from gfms.core import ruleset as rs
from gfms.core.bars import aggregate, daily_bars, index_levels
from gfms.core.calendar import TradingCalendar
from gfms.core.matching import Trade


def trade(trade_id: int, ts: int, price: int, qty: int = 100) -> Trade:
    return Trade(trade_id, 1, 2, "a", "b", price, qty, ts)


def test_minute_bars_ohlcv() -> None:
    trades = [trade(1, 0, 10_000), trade(2, 30_000, 10_200), trade(3, 59_999, 9_900), trade(4, 61_000, 10_100)]
    bars = aggregate(trades, 60_000)
    assert len(bars) == 2
    first = bars[0]
    assert (first.open, first.high, first.low, first.close) == (10_000, 10_200, 9_900, 9_900)
    assert first.volume == 300 and first.trades == 3
    assert bars[1].start_ms == 60_000 and bars[1].close == 10_100


def test_daily_bars_use_exchange_local_date() -> None:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    day1 = calendar.open_ms(date(2026, 3, 2)) + 1_000
    day2 = calendar.open_ms(date(2026, 3, 3)) + 1_000
    trades = [trade(1, day1, 10_000), trade(2, day1 + 3_600_000, 10_300), trade(3, day2, 10_200)]
    bars = daily_bars(trades, calendar)
    assert len(bars) == 2
    assert bars[0].close == 10_300 and bars[0].volume == 200
    assert bars[1].open == 10_200


def test_index_starts_at_base() -> None:
    levels = index_levels([10_000, 10_500, 9_500])
    assert levels == [1_000, 1_050, 950]
