from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.matching import OrderRequest, Side
from gfms.lab.market import MarketWorld


def make_world() -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(
        241, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=3, agent_kinds=("noise",) * 3, extra_lev=0, extra_alloc=0,
    )


def test_stop_order_in_world_does_not_leak_frozen_cash() -> None:
    world = make_world()
    ts = world.calendar.open_ms(date(2026, 3, 2)) + 1_000
    world.place_order("agent:002", Side.BUY, 100, price=9_800, client_order_id="bid", ts=ts)
    world.place_order("agent:001", Side.SELL, 100, price=9_800, client_order_id="stop",
                      ts=ts, order_type="stop")
    assert world.book.stop_count() == 1
    world.place_order("agent:000", Side.SELL, 100, price=9_800, client_order_id="hit", ts=ts)
    assert world.book.stop_count() == 0, "成交价打到止损价，应当触发"
    world._close_session(ts + 1)
    assert world._frozen == {}
    world.ledger.assert_invariants()


def test_buy_stop_triggers_and_settles_cleanly() -> None:
    world = make_world()
    ts = world.calendar.open_ms(date(2026, 3, 2)) + 1_000
    world.place_order("agent:001", Side.BUY, 100, price=10_500, client_order_id="bystop",
                      ts=ts, order_type="stop")
    assert world.book.stop_count() == 1
    world.place_order("agent:002", Side.SELL, 100, price=10_500, client_order_id="ask", ts=ts)
    world.place_order("agent:000", Side.BUY, 100, price=10_500, client_order_id="hit", ts=ts)
    assert world.book.stop_count() == 0
    world._close_session(ts + 1)
    assert world._frozen == {}
    world.ledger.assert_invariants()
