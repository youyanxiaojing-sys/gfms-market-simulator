from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.matching import Side
from gfms.lab.market import MarketWorld


def make_world() -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(
        41,
        ruleset=rs.CN,
        calendar=calendar,
        start_date=date(2026, 3, 2),
        agent_count=4,
        agent_kinds=("alloc", "noise", "noise", "noise"),
        extra_lev=0,
    )


def rebalance_order(risk: int):
    world = make_world()
    world.risk = risk
    ts = world.calendar.open_ms(date(2026, 3, 2)) + 60_000
    world._agent_order("agent:000", 0, date(2026, 3, 2), ts)
    orders = [o for o in world.book.open_orders() if o.account == "agent:000"]
    return orders[0] if orders else None


def test_allocator_sells_more_when_risk_is_high() -> None:
    calm = rebalance_order(30)
    stressed = rebalance_order(150)
    assert calm is not None and stressed is not None
    assert calm.side is Side.BUY
    assert stressed.side is Side.SELL


def test_allocator_can_buy_when_underweight_at_low_risk() -> None:
    world = make_world()
    agent = world.agent("agent:000")
    # 把配置者持仓压到 20%，低风险时目标 80%，应当买入
    world.ledger.transfer(
        agent.sec_available,
        world._treasury,
        15_000,
        kind="setup",
        sim_ms=0,
        cause="测试准备",
        idempotency_key="setup:alloc",
    )
    world.risk = 20
    ts = world.calendar.open_ms(date(2026, 3, 2)) + 60_000
    world._agent_order("agent:000", 0, date(2026, 3, 2), ts)
    orders = [o for o in world.book.open_orders() if o.account == "agent:000"]
    assert orders and orders[0].side is Side.BUY


def test_allocator_buys_bonds_when_risk_high() -> None:
    world = make_world()
    world.risk = 150
    ts = world.calendar.open_ms(date(2026, 3, 2)) + 60_000
    world._agent_order("agent:000", 0, date(2026, 3, 2), ts)
    assert world.ledger.balance(world.agent("agent:000").bond) > 0
    world.ledger.assert_invariants()
