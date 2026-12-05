from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.matching import Side
from gfms.lab.market import MarketWorld


def make_world(seed: int = 991) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                       agent_count=4, agent_kinds=("noise",) * 4, extra_lev=0, extra_alloc=0)


def test_iceberg_shows_only_display_size_and_refills() -> None:
    world = make_world()
    ts = world.calendar.open_ms(date(2026, 3, 2)) + 1_000
    world.place_iceberg("agent:001", Side.SELL, 1_000, 200, 10_000,
                        client_order_id="ice-1", ts=ts)
    book_orders = [order for order in world.book.open_orders() if "ice-1" in order.client_order_id]
    assert book_orders and all(order.qty == 200 for order in book_orders)
    # 吃掉一份，自动补出下一份
    world.place_order("agent:002", Side.BUY, 200, price=10_000,
                      client_order_id="take-1", ts=ts + 1)
    refilled = [order for order in world.book.open_orders() if "ice-1" in order.client_order_id]
    assert refilled
    assert world._icebergs["ice-1"]["remaining"] == 600
    assert world.currency_total() == 0


def test_iceberg_finishes_after_total_filled() -> None:
    world = make_world(seed=992)
    ts = world.calendar.open_ms(date(2026, 3, 2)) + 1_000
    world.place_iceberg("agent:001", Side.SELL, 400, 200, 10_000,
                        client_order_id="ice-2", ts=ts)
    for index, price in enumerate((10_000, 10_000), start=1):
        world.place_order("agent:002", Side.BUY, 200, price=price,
                          client_order_id=f"take-2-{index}", ts=ts + index)
    assert world._icebergs["ice-2"]["remaining"] == 0
    assert not [order for order in world.book.open_orders()
                if "ice-2" in order.client_order_id]
