from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.matching import Accepted, Side, Trade
from gfms.lab.market import MarketWorld


def make_world(kinds=("lev", "noise", "noise", "noise")) -> MarketWorld:
    calendar = TradingCalendar("America/New_York", rs.US.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(
        5,
        ruleset=rs.US,
        calendar=calendar,
        start_date=date(2026, 3, 2),
        agent_count=len(kinds),
        agent_kinds=kinds,
        shares_per_agent=100_000,
        exclude_from_auto=("agent:000",),
    )


def test_leveraged_agent_borrows_to_buy() -> None:
    world = make_world()
    agent = world.agent("agent:000")
    assert agent.loan
    cash_before = world.ledger.balance(agent.cash_available)
    ts = world.calendar.open_ms(date(2026, 3, 2)) + 1_000
    events = world.place_order(
        "agent:000", Side.BUY, 60_000, price=10_000, client_order_id="big-buy", ts=ts
    )
    assert isinstance(events[0], Accepted)
    assert world.ledger.balance(agent.loan) < 0
    assert world.ledger.balance(agent.cash_available) <= cash_before
    world.ledger.assert_invariants()


def test_margin_call_liquidates_on_price_drop() -> None:
    world = make_world()
    ts = world.calendar.open_ms(date(2026, 3, 2)) + 1_000
    world.place_order("agent:001", Side.SELL, 60_000, price=10_000, client_order_id="seller", ts=ts)
    events = world.place_order("agent:000", Side.BUY, 60_000, price=10_000, client_order_id="buyer", ts=ts)
    assert any(isinstance(e, Trade) for e in events)

    before = len(world.trades)
    world._enforce_margins(date(2026, 3, 2), 3_000)
    orders = [o for o in world.book.open_orders() if o.account == "agent:000"]
    assert orders, "保证金不足时必须挂出强平卖单"
    assert all(o.side is Side.SELL for o in orders)
    world.ledger.assert_invariants()


def test_dynamic_maintenance_triggers_earlier_when_risk_high() -> None:
    low = make_world()
    ts = low.calendar.open_ms(date(2026, 3, 2)) + 1_000
    low.place_order("agent:001", Side.SELL, 60_000, price=10_000, client_order_id="s", ts=ts)
    low.place_order("agent:000", Side.BUY, 60_000, price=10_000, client_order_id="b", ts=ts)
    low.risk = 5
    low._enforce_margins(date(2026, 3, 2), 5_000)
    assert not [o for o in low.book.open_orders() if o.account == "agent:000" and o.side is Side.SELL]

    high = make_world()
    ts = high.calendar.open_ms(date(2026, 3, 2)) + 1_000
    high.place_order("agent:001", Side.SELL, 60_000, price=10_000, client_order_id="s", ts=ts)
    high.place_order("agent:000", Side.BUY, 60_000, price=10_000, client_order_id="b", ts=ts)
    high.risk = 200
    high._enforce_margins(date(2026, 3, 2), 5_000)
    assert [o for o in high.book.open_orders() if o.account == "agent:000" and o.side is Side.SELL]


def test_short_selling_is_capped_by_initial_holdings() -> None:
    world = make_world()
    ts = world.calendar.open_ms(date(2026, 3, 2)) + 1_000
    world.place_order("agent:000", Side.SELL, 150_000, price=10_000, client_order_id="short", ts=ts)
    agent = world.agent("agent:000")
    assert world.ledger.balance(agent.short) == -50_000
    assert world.ledger.balance(agent.sec_available) == 0
    world.ledger.assert_invariants()
    rejected = world.place_order(
        "agent:000", Side.SELL, 200_000, price=10_000, client_order_id="too-short", ts=ts
    )
    assert not isinstance(rejected[0], Accepted)
