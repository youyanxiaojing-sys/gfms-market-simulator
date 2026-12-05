from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.market import MarketWorld
from gfms.lab.multi import MultiMarket


def build(seed_source: int, source_rate: int, target_rate: int) -> MultiMarket:
    cn = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    us = TradingCalendar("America/New_York", rs.US.sessions, frozenset(), frozenset({2026}))
    source = MarketWorld(seed_source, ruleset=rs.CN, calendar=cn, start_date=date(2026, 3, 2),
                         agent_count=10, extra_lev=0, extra_alloc=1,
                         exclude_from_auto=("agent:010",))
    target = MarketWorld(seed_source + 10, ruleset=rs.US, calendar=us, start_date=date(2026, 3, 2),
                         agent_count=10, extra_lev=0, extra_alloc=1,
                         exclude_from_auto=("agent:010",))
    source.macro.state.policy_rate_bps = source_rate
    target.macro.state.policy_rate_bps = target_rate
    multi = MultiMarket()
    multi.add("CN", source)
    multi.add("US", target)
    multi.fx.set_rate("CNY", "USD", 138_889)
    return multi


def test_agent_moves_cash_to_higher_yield_currency() -> None:
    multi = build(1, source_rate=100, target_rate=800)
    source_world = multi.markets["CN"].market
    target_world = multi.markets["US"].market
    agent_key = "agent:010"
    before_foreign = target_world.ledger.balance(target_world.agent(agent_key).cash_available)
    multi.run_day(source_world.trading_dates(1)[0])
    after_foreign = target_world.ledger.balance(target_world.agent(agent_key).cash_available)
    assert after_foreign > before_foreign
    assert source_world.currency_total() == 0
    assert target_world.currency_total() == 0


def test_no_conversion_when_rates_equal() -> None:
    multi = build(2, source_rate=300, target_rate=300)
    target_world = multi.markets["US"].market
    before = target_world.ledger.balance(target_world.agent("agent:010").cash_available)
    multi.run_day(multi.markets["CN"].market.trading_dates(1)[0])
    assert target_world.ledger.balance(target_world.agent("agent:010").cash_available) == before
