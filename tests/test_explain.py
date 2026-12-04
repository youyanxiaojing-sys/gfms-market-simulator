from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.explain import explain_trade
from gfms.lab.market import MarketWorld


def make_world() -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(
        101, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=4, agent_kinds=("noise",) * 4, extra_lev=0, extra_alloc=0,
    )


def test_explains_a_trade_with_causal_chain() -> None:
    world = make_world()
    world.run_days(20)
    assert world.trades
    result = explain_trade(world, 1)
    assert result["trade_id"] == 1
    assert result["chain"]
    text = " ".join(result["chain"])
    assert "撮合" in text and "结算过账" in text
    assert "政策利率" in text
    assert "反事实" in result["note"]


def test_unknown_trade_raises() -> None:
    world = make_world()
    try:
        explain_trade(world, 1)
    except ValueError:
        return
    raise AssertionError("没有成交时应报错")


def test_explanation_includes_propagation_records() -> None:
    from gfms.core.events import EventInstance

    world = make_world()
    world.events.active.append(
        EventInstance(1, "supply_shock", 0, duration_days=4, effect_bps=-300, remaining_days=4)
    )
    world.run_days(20)
    assert world.causal_log
    result = explain_trade(world, 1)
    text = " ".join(result["chain"])
    assert "传导记录" in text or "活跃事件" in text
