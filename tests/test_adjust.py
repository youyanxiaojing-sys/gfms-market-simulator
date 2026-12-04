from datetime import date

from gfms.core import ruleset as rs
from gfms.core.bars import aggregate
from gfms.core.calendar import TradingCalendar
from gfms.core.matching import Trade
from gfms.lab.market import MarketWorld


def world(seed: int = 901) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                       agent_count=3, extra_lev=0, extra_alloc=0)


def test_adjustment_modes_differ_around_split() -> None:
    w = world()
    w.closes = [10_000, 12_000, 6_000, 6_300]
    w.adjust_events = [(2, 2)]  # 第三根K线起二比一拆股
    raw = w.adjusted_closes("none")
    backward = w.adjusted_closes("backward")
    forward = w.adjusted_closes("forward")
    assert raw == [10_000, 12_000, 6_000, 6_300]
    assert backward[:2] == [20_000, 24_000] and backward[2:] == [6_000, 6_300]
    assert forward[:2] == [10_000, 12_000] and forward[2:] == [3_000, 3_150]


def test_bar_periods_group_trades_consistently() -> None:
    trades = [
        Trade(1, 1, 2, "a", "b", 10_000, 100, 60_000),
        Trade(2, 3, 4, "a", "b", 10_100, 100, 120_000),
        Trade(3, 5, 6, "a", "b", 9_900, 100, 300_000),
    ]
    one = aggregate(trades, 60_000)
    five = aggregate(trades, 300_000)
    assert len(one) == 3
    assert len(five) == 2
    assert five[0].volume == 200 and five[0].close == 10_100
    assert five[1].open == 9_900
