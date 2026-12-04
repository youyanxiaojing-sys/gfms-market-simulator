from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.market import MarketWorld
from gfms.lab.snapshot import dumps, loads


def make_world() -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    return MarketWorld(
        121, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=6, extra_lev=0, extra_alloc=0,
    )


def test_resumed_world_matches_uninterrupted_run() -> None:
    straight = make_world()
    straight.run_days(30)
    expected = straight.chain.digests()

    interrupted = make_world()
    interrupted.run_days(10)
    restored = loads(dumps(interrupted))
    days = restored.trading_dates(30)
    for day in days[10:]:
        restored.run_day(day)

    assert restored.chain.digests() == expected
    assert restored.book.last_price() == straight.book.last_price()
    assert restored.ledger.unit_totals() == straight.ledger.unit_totals()
