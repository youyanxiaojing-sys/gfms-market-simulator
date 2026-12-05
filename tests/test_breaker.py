from dataclasses import replace
from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.matching import OrderRequest, Side
from gfms.lab.market import MarketWorld


def make_world(seed: int = 995, threshold: int = 50) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    rules = replace(rs.CN, circuit_breaker_bps=threshold)
    return MarketWorld(seed, ruleset=rules, calendar=calendar, start_date=date(2026, 3, 2),
                       agent_count=6, extra_lev=0, extra_alloc=0)


def test_breaker_trips_on_large_intraday_move_and_blocks_orders() -> None:
    from gfms.core.matching import RejectReason

    world = make_world(threshold=100)
    day = world.trading_dates(1)[0]
    world._begin_day(day)
    ts = world.calendar.open_ms(day) + 1_000
    # 直接造一笔跳价成交，把最新价从一万推到一万零五百（五个百分点）
    world.book.submit(OrderRequest("m1", "maker", Side.SELL, 100, 10_500, None), ts=ts)
    world.book.submit(OrderRequest("t1", "taker", Side.BUY, 100, 10_500, None), ts=ts + 1)
    world._check_breaker(day, ts + 2)
    assert world.breaker_count == 1 and world.breaker_active is True
    rejected = world.place_order("agent:001", Side.BUY, 100, price=10_000,
                                 client_order_id="after-breaker", ts=ts + 3)
    assert rejected and rejected[0].reason is RejectReason.CIRCUIT_BREAKER


def test_breaker_resets_next_day() -> None:
    world = make_world(threshold=100)
    days = world.trading_dates(2)
    world._begin_day(days[0])
    ts = world.calendar.open_ms(days[0]) + 1_000
    world.book.submit(OrderRequest("m2", "maker", Side.SELL, 100, 10_500, None), ts=ts)
    world.book.submit(OrderRequest("t2", "taker", Side.BUY, 100, 10_500, None), ts=ts + 1)
    world._check_breaker(days[0], ts + 2)
    assert world.breaker_active
    world._finalize_day()
    world._begin_day(days[1])
    assert world.breaker_active is False


def test_disabled_breaker_never_trips() -> None:
    world = make_world(threshold=0)
    world.run_days(5)
    assert world.breaker_count == 0
