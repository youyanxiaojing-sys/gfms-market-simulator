from datetime import date

from gfms.content.prototypes import SUPPLEMENTARY_PROTOTYPES
from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.events import EventInstance, EventPrototype, EventWorld
from gfms.lab.market import MarketWorld


def world(seed: int = 701) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                       agent_count=4, extra_lev=0, extra_alloc=0)


def test_halted_factory_cannot_announce_expansion() -> None:
    """A10：工厂停产后不能出现满产/扩产这类矛盾事件。"""
    events = EventWorld()
    expansion = EventPrototype("plant_expansion", "company", 2, 100,
                               duration_days=(5, 10), effect_bps=(50, 150), scope="company")
    assert events.validate(expansion, {"halted": True}), "停产状态应拦住正向扩产事件"
    assert events.validate(expansion, {"halted": False}) == []


def test_same_resource_cannot_be_occupied_twice() -> None:
    events = EventWorld()
    failure = next(p for p in SUPPLEMENTARY_PROTOTYPES if p.key == "equipment_failure")
    events.register(failure)
    events._active_resources.add("production_line")
    reasons = events.validate(failure, {})
    assert any("资源占用冲突" in reason for reason in reasons)


def test_port_recovery_blocked_while_port_closed() -> None:
    events = EventWorld()
    close = EventPrototype("port_closure", "region", 3, 100,
                           duration_days=(3, 10), effect_bps=(-300, -100), conflicts=("port",))
    recover = EventPrototype("port_recover", "region", 2, 100,
                             duration_days=(2, 5), effect_bps=(80, 200), conflicts=("port",))
    events.register(close)
    events.register(recover)
    events._active_tags.add("port")
    assert events.validate(recover, {})


def test_forced_injection_is_marked_as_intervention() -> None:
    from gfms.server.app import Terminal

    terminal = Terminal(seed=20_261_202)
    world = terminal.multi.markets["CN:AAA"].market
    world.halted = True
    blocked = terminal.admin_inject({"market": "CN", "stock": "AAA",
                                     "prototype": "plant_expansion", "effect_bps": 120})
    assert blocked["ok"] is False and blocked["reasons"]
    forced = terminal.admin_inject({"market": "CN", "stock": "AAA",
                                    "prototype": "plant_expansion", "effect_bps": 120, "force": True})
    assert forced["ok"] is True
    assert world.intervention_count == 1
    assert world.events.active[-1].intervention is True
    assert any(item["kind"] == "inject" for item in terminal.audit)


def test_active_event_can_suppress_another_category() -> None:
    events = EventWorld()
    crisis = EventPrototype("crisis", "finance", 4, 100, duration_days=(2, 4),
                            effect_bps=(-300, -100), suppresses=("boom",))
    boom = EventPrototype("boom", "demand", 2, 100, duration_days=(2, 4),
                          effect_bps=(50, 150), conflicts=("boom",))
    events.register(crisis)
    events.register(boom)
    events._suppressed = {"boom"}
    reasons = events.validate(boom, {})
    assert any("抑制" in reason for reason in reasons)
