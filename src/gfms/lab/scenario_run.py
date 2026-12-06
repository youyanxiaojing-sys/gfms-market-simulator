"""情景运行器：把情景库里的条目变成一次可复现的教学演示。

任务书 10.5：每个情景声明演示的机制、学习目标、观察指标与引导问题；
这里负责按情景配置初始化世界、注入起手扰动并跑出可观察结果。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from gfms.content.presets import PRESETS, apply as apply_preset
from gfms.content.scenarios import SCENARIOS
from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from .market import COMPANY_PROTOTYPES, EVENT_PROTOTYPES, EXTRA_PROTOTYPES, INDUSTRY_PROTOTYPES, REGION_PROTOTYPES, MarketWorld

SCENARIO_SETUP: dict[str, dict[str, Any]] = {
    "rate_hike": {"preset": "turbulent", "policy_rate_bps": 800},
    "energy_shock": {"preset": "turbulent", "event": ("energy_spike", -180, 6)},
    "port_closure": {"preset": "standard", "event": ("supply_shock", -220, 8)},
    "bank_run": {"preset": "stress", "event": ("policy_tightening", -260, 6)},
    "margin_call": {"preset": "stress", "policy_rate_bps": 500},
    "bubble": {"preset": "turbulent"},
    "fx_shock": {"preset": "standard", "policy_rate_bps": 700},
    "trade_friction": {"preset": "turbulent", "event": ("demand_slump", -200, 8)},
    "weather": {"preset": "standard", "event": ("regional_flood", -250, 6)},
    "pandemic": {"preset": "stress", "event": ("demand_slump", -300, 10)},
    "rumor": {"preset": "standard", "rumor": -150},
    "flash_crash": {"preset": "stress", "event": ("supply_shock", -350, 3)},
    "financial_crisis": {"preset": "stress",
                         "events": [("policy_tightening", -300, 14), ("demand_slump", -260, 18)]},
    "chip_boom": {"preset": "standard",
                  "events": [("tech_breakthrough", 180, 12), ("demand_boom", 120, 10)]},
    "election": {"preset": "turbulent",
                 "events": [("regulatory_probe", -160, 12), ("policy_tightening", -90, 8)]},
}


def run_scenario(key: str, seed: int = 1, days: int = 60) -> dict[str, Any]:
    scenario = next((item for item in SCENARIOS if item.key == key), None)
    if scenario is None:
        raise KeyError(f"没有情景 {key}")
    setup = SCENARIO_SETUP.get(key, {})

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    world = MarketWorld(
        seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=6, extra_lev=0, extra_alloc=0,
    )
    preset_key = setup.get("preset")
    if preset_key:
        apply_preset(world, preset_key)
    if "policy_rate_bps" in setup:
        world.macro.state.policy_rate_bps = int(setup["policy_rate_bps"])
    if "rumor" in setup:
        world.inject_rumor(int(setup["rumor"]))

    trading_days = world.trading_dates(days)
    event_list = []
    if "event" in setup:
        event_list.append(setup["event"])
    event_list.extend(setup.get("events", []))
    for event_index, (prototype, effect, duration) in enumerate(event_list):
        if not trading_days:
            break
        from gfms.core.events import EventInstance

        known = EVENT_PROTOTYPES + EXTRA_PROTOTYPES + REGION_PROTOTYPES + INDUSTRY_PROTOTYPES + COMPANY_PROTOTYPES
        if prototype not in world.events.prototypes:
            for item in known:
                if item.key == prototype:
                    world.events.register(item)
                    break
        world.events.active.append(
            EventInstance(event_index + 1, prototype, 0, duration_days=int(duration),
                          effect_bps=int(effect), remaining_days=int(duration))
        )
    if event_list and trading_days:
        world.run_day(trading_days[0])
        trading_days = trading_days[1:]

    for day in trading_days:
        world.run_day(day)

    closes = [value for value in world.closes if value]
    first, last = (closes[0], closes[-1]) if closes else (0, 0)
    return {
        "scenario": scenario.key,
        "name": scenario.name,
        "mechanism": scenario.mechanism,
        "learning_goal": scenario.learning_goal,
        "indicators": list(scenario.indicators),
        "questions": list(scenario.questions),
        "preset": preset_key,
        "return_bps": (last - first) * 10_000 // first if first else 0,
        "trades": len(world.trades),
        "news": len(world.news),
        "last_price": last,
        "digest_head": world.chain.head,
        "note": "同一情景、同一种子必须复现同样的路径；换个种子结论可能完全不同。",
    }


def catalog() -> list[str]:
    return [item.key for item in SCENARIOS]
