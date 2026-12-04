from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.events import EventInstance
from gfms.lab.market import MarketWorld


def make_world() -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(
        21,
        ruleset=rs.CN,
        calendar=calendar,
        start_date=date(2026, 3, 2),
        agent_count=3,
        agent_kinds=("noise", "noise", "noise"),
    )


def total_currency(world: MarketWorld) -> int:
    return world.currency_total()


def test_dividend_moves_cash_from_company_to_holders() -> None:
    world = make_world()
    company_before = world.ledger.balance(world._company_cash)
    cash_before = sum(world.ledger.balance(a.cash_available) for a in world.agents())
    world._pay_dividend(date(2026, 3, 2), 10)
    company_after = world.ledger.balance(world._company_cash)
    cash_after = sum(world.ledger.balance(a.cash_available) for a in world.agents())
    paid = company_before - company_after
    assert paid > 0
    assert cash_after - cash_before == paid
    assert total_currency(world) == 0
    world.ledger.assert_invariants()


def test_severe_event_halts_trading_for_the_day() -> None:
    world = make_world()
    world.events.active.append(
        EventInstance(1, "supply_shock", 0, duration_days=2, effect_bps=-400, remaining_days=2)
    )
    before = len(world.trades)
    world.run_day(date(2026, 3, 2))
    assert world.halted
    assert len(world.trades) == before
    world.ledger.assert_invariants()


def test_split_doubles_holdings_and_halves_reference_price() -> None:
    world = make_world()
    agent = world.agent("agent:001")
    before = world.ledger.balance(agent.sec_available)
    world._maybe_corporate_actions(date(2026, 3, 2), 60_000)
    assert world.ledger.balance(agent.sec_available) == before * 2
    assert world.book.last_price() == 30_000
    assert world.security_total() == 0
    world.ledger.assert_invariants()


def test_delisting_after_twenty_days_below_five_yuan() -> None:
    world = make_world()
    for index in range(20):
        world._maybe_corporate_actions(date(2026, 3, 2), 400)
    assert world.delisted
    before = len(world.trades)
    digest = world.run_day(date(2026, 3, 2))
    assert digest and len(world.trades) == before
