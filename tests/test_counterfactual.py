from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.counterfactual import compare


def build_kwargs():
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    return dict(
        ruleset=rs.CN,
        calendar=calendar,
        start_date=date(2026, 3, 2),
        days=200,
        agent_count=6,
        extra_lev=0,
        extra_alloc=0,
    )


def test_compare_without_events_matches_itself() -> None:
    kwargs = build_kwargs()
    first = compare(11, disabled_prototypes=("supply_shock", "demand_boom", "policy_tightening"), **kwargs)
    second = compare(11, disabled_prototypes=("supply_shock", "demand_boom", "policy_tightening"), **kwargs)
    assert first == second


def test_removing_events_changes_the_world_line() -> None:
    kwargs = build_kwargs()
    result = compare(11, disabled_prototypes=("supply_shock", "demand_boom", "policy_tightening"), **kwargs)
    # 一级微事件是泊松计数，两个世界的事件总数不具可比性；
    # 真正要验的是“去掉核心事件后世界线不同”。
    assert result["same_line"] is False
    assert result["alt_events"] > 0
