from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.matching import Side
from gfms.lab.market import MarketWorld


def make_world() -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(
        31,
        ruleset=rs.CN,
        calendar=calendar,
        start_date=date(2026, 3, 2),
        agent_count=5,
        agent_kinds=("noise", "noise", "noise", "noise", "noise"),
        exclude_from_auto=("agent:000",),
        extra_lev=0,
    )


def run_buy(qty: int) -> int | None:
    world = make_world()
    ts = world.calendar.open_ms(date(2026, 3, 2)) + 1_000
    world.place_order("agent:001", Side.SELL, 100, price=10_000, client_order_id="a1", ts=ts)
    world.place_order("agent:002", Side.SELL, 1_000, price=10_100, client_order_id="a2", ts=ts)
    world.place_order("agent:000", Side.BUY, qty, price=10_100, client_order_id=f"buy{qty}", ts=ts)
    return world.book.last_price()


def test_large_order_walks_the_book() -> None:
    small = run_buy(100)
    large = run_buy(500)
    assert small == 10_000
    assert large == 10_100
