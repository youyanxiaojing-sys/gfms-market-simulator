from datetime import date

from gfms.content.prototypes import SUPPLEMENTARY_PROTOTYPES
from gfms.content.validate import trial_run, validate_pack
from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.market import (
    COMPANY_PROTOTYPES,
    EVENT_PROTOTYPES,
    EXTRA_PROTOTYPES,
    INDUSTRY_PROTOTYPES,
    MICRO_PROTOTYPES,
    REGION_PROTOTYPES,
    MarketWorld,
)


def all_prototypes():
    return (
        EVENT_PROTOTYPES + MICRO_PROTOTYPES + EXTRA_PROTOTYPES
        + REGION_PROTOTYPES + INDUSTRY_PROTOTYPES + COMPANY_PROTOTYPES
        + SUPPLEMENTARY_PROTOTYPES
    )


def test_pack_has_at_least_eighty_prototypes() -> None:
    """阶段三门禁：首批不少于八十个原型。"""
    assert len(all_prototypes()) >= 80


def test_pack_covers_all_levels_and_scopes() -> None:
    prototypes = all_prototypes()
    assert {prototype.level for prototype in prototypes} == {1, 2, 3, 4, 5}
    scopes = {prototype.scope for prototype in prototypes}
    assert {"market", "industry", "region", "company", "facility",
            "city", "country", "economy_zone", "global"} <= scopes


def test_pack_validates_and_every_prototype_trial_runs() -> None:
    prototypes = all_prototypes()
    assert validate_pack(prototypes) == []
    for prototype in prototypes:
        result = trial_run(prototype, days=6)
        assert result["ok"] is True, (prototype.key, result)


def test_world_registers_the_full_pack() -> None:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(31, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                        agent_count=4, extra_lev=0, extra_alloc=0)
    assert len(world.events.prototypes) >= 80
