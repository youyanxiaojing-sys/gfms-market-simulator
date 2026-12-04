import pytest
from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.market import MarketWorld


@pytest.mark.nightly
def test_ten_simulated_years_without_violations() -> None:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset(range(2026, 2040)))
    world = MarketWorld(
        201, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=8, extra_lev=0, extra_alloc=0,
    )
    digests = world.run_days(2500)
    assert len(digests) == 2500
    assert len(set(digests)) > 2400, "摘要链不应大量重复"
    world.ledger.assert_invariants()
    assert world.currency_total() == 0
    assert world.security_total() == 0
    price = world.book.last_price()
    assert price is None or price > 0
    for agent in world.agents():
        assert world.ledger.balance(agent.cash_available) >= 0
