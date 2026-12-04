from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.matching import Accepted, Rejected, Side, Trade
from gfms.lab.market import MarketWorld

TZ = {"US": "America/New_York", "CN": "Asia/Shanghai", "JP": "Asia/Tokyo", "EU": "Europe/London"}
START = date(2026, 3, 2)


def make_world(ruleset=rs.CN, seed: int = 20_261_202, agents: int = 3) -> MarketWorld:
    calendar = TradingCalendar(
        TZ[ruleset.key],
        ruleset.sessions,
        frozenset(),
        frozenset({2026}),
    )
    return MarketWorld(
        seed,
        ruleset=ruleset,
        calendar=calendar,
        start_date=START,
        agent_count=agents,
        exclude_from_auto=("agent:000",),
    )


def test_a1_player_buys_partially_cancels_and_sells() -> None:
    world = make_world()
    day = START
    ts = world.calendar.open_ms(day) + 60_000
    player = "agent:000"
    maker = "agent:001"

    world.place_order(maker, Side.SELL, 100, price=10_000, client_order_id="maker-sell", ts=ts)
    buy_events = world.place_order(player, Side.BUY, 300, price=10_000, client_order_id="player-buy", ts=ts)
    trades = [e for e in buy_events if isinstance(e, Trade)]
    accepted = [e for e in buy_events if isinstance(e, Accepted)]
    assert len(trades) == 1 and trades[0].qty == 100
    assert accepted and accepted[0].order_id in {o.order_id for o in world.book.open_orders()}

    assert world.ledger.balance(world.agent(player).sec_pending) == 100
    remaining = next(o for o in world.book.open_orders() if o.client_order_id == "player-buy")
    world.cancel_order(remaining.order_id, ts + 1)
    assert world.ledger.balance(world.agent(player).cash_frozen) == 0

    world.place_order(maker, Side.BUY, 100, price=9_990, client_order_id="maker-buy", ts=ts + 2)
    sell_events = world.place_order(player, Side.SELL, 100, price=9_990, client_order_id="player-sell", ts=ts + 3)
    sell_trades = [e for e in sell_events if isinstance(e, Trade)]
    assert len(sell_trades) == 1 and sell_trades[0].qty == 100

    expected_fees = 0
    for trade in world.trades:
        amount = trade.price * trade.qty
        expected_fees += 2 * world.ruleset.fees.commission(amount) + world.ruleset.fees.sell_tax(amount)
    assert world.fee_balance() == expected_fees
    assert world.currency_total() == 0
    assert world.security_total() == 0
    world.ledger.assert_invariants()


def test_t_plus_one_blocks_same_day_sell() -> None:
    world = make_world(agents=2)
    player = "agent:000"
    day = START
    ts = world.calendar.open_ms(day) + 60_000

    start_available = world.ledger.balance(world.agent(player).sec_available)
    world.place_order("agent:001", Side.SELL, 100, price=10_000, client_order_id="m1", ts=ts)
    world.place_order(player, Side.BUY, 100, price=10_000, client_order_id="p1", ts=ts)
    assert world.ledger.balance(world.agent(player).sec_pending) == 100

    same_day = world.place_order(
        player, Side.SELL, start_available + 100, price=10_000, client_order_id="p2", ts=ts + 1
    )
    assert isinstance(same_day[0], Rejected)

    next_day = world.calendar.next_trading_day(day)
    world.run_day(next_day)
    assert world.ledger.balance(world.agent(player).sec_pending) == 0
    assert world.ledger.balance(world.agent(player).sec_available) == start_available + 100


def test_orders_outside_price_band_are_rejected() -> None:
    world = make_world(agents=2)
    ts = world.calendar.open_ms(START) + 60_000
    events = world.place_order("agent:000", Side.BUY, 100, price=12_000, client_order_id="oob", ts=ts)
    assert isinstance(events[0], Rejected)


def test_odd_lot_is_rejected_under_cn_rules() -> None:
    world = make_world(agents=2)
    ts = world.calendar.open_ms(START) + 60_000
    events = world.place_order("agent:000", Side.BUY, 150, price=10_000, client_order_id="odd", ts=ts)
    assert isinstance(events[0], Rejected)


def test_us_rules_allow_single_share_and_no_limit() -> None:
    world = make_world(ruleset=rs.US, agents=2)
    ts = world.calendar.open_ms(START) + 60_000
    events = world.place_order("agent:000", Side.BUY, 1, price=20_000, client_order_id="us-1", ts=ts)
    assert not isinstance(events[0], Rejected)


def test_long_run_conserves_and_charges_fees() -> None:
    world = make_world(agents=6)
    world.run_days(15)
    assert world.trades
    assert world.currency_total() == 0
    assert world.security_total() == 0
    assert world.fee_balance() > 0
    for agent in world.agents():
        assert world.ledger.balance(agent.cash_frozen) == 0
        assert world.ledger.balance(agent.sec_frozen) == 0
    world.ledger.assert_invariants()


def test_market_world_is_deterministic() -> None:
    first = make_world(seed=7).run_days(10)
    second = make_world(seed=7).run_days(10)
    third = make_world(seed=8).run_days(10)
    assert first == second
    assert first != third


def test_agent_kinds_are_assigned() -> None:
    world = make_world(agents=16, seed=7)
    kinds = {agent.kind for agent in world.agents()}
    assert kinds <= {"noise", "trend", "value", "mm", "vol", "inst", "quant", "lev", "alloc"}
    assert len(kinds) >= 2


def test_market_maker_posts_two_sided_quotes() -> None:
    world = make_world(agents=16, seed=7)
    market_maker = next(a for a in world.agents() if a.kind == "mm")
    ts = world.calendar.open_ms(START) + 60_000
    world._agent_order(market_maker.key, 0, START, ts)
    orders = [o for o in world.book.open_orders() if o.account == market_maker.key]
    assert {o.side for o in orders} == {Side.BUY, Side.SELL}
    world.ledger.assert_invariants()
