from gfms.core.bonds import BondModel


def test_price_falls_when_yield_rises() -> None:
    bond = BondModel(300, 5)
    low = bond.price()
    bond.advance(200)
    assert bond.price() < low


def test_yield_is_bounded() -> None:
    bond = BondModel(300, 5)
    bond.advance(100_000)
    assert bond.yield_bps == bond.max_yield_bps
    bond.advance(-100_000)
    assert bond.yield_bps == bond.min_yield_bps


def test_price_is_deterministic_integer() -> None:
    first = BondModel(450, 7).price()
    second = BondModel(450, 7).price()
    assert first == second and isinstance(first, int)
    assert BondModel(300, 5).is_model_price()


def test_agent_can_hold_bonds_at_model_price() -> None:
    from datetime import date

    from gfms.core import ruleset as rs
    from gfms.core.calendar import TradingCalendar
    from gfms.lab.market import MarketWorld

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(
        51, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=2, agent_kinds=("noise", "noise"), extra_lev=0, extra_alloc=0,
    )
    agent = world.agent("agent:000")
    cash_before = world.ledger.balance(agent.cash_available)
    assert world.trade_bond(agent, 10, 1_000, "b1")
    assert world.ledger.balance(agent.bond) == 10
    assert world.ledger.balance(agent.cash_available) < cash_before
    assert world.ledger.unit_totals()[world._bond_unit] == 0
    world.ledger.assert_invariants()
    assert world.trade_bond(agent, -4, 2_000, "b2")
    assert world.ledger.balance(agent.bond) == 6
