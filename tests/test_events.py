import numpy as np

from gfms.core.rng import derive_seed

from gfms.core.events import EventInstance, EventPrototype, EventWorld, Lifecycle
from gfms.core.news import SourceType, disclose, visible


def rng_for_factory(seed: int):
    cache: dict[str, np.random.Generator] = {}

    def rng_for(key: str, day_index: int):
        name = f"{key}:{day_index}"
        if name not in cache:
            cache[name] = np.random.default_rng(derive_seed(seed, name))
        return cache[name]

    return rng_for


def always_prototype(key: str, tag: str = "") -> EventPrototype:
    return EventPrototype(key, "test", 2, 100_000, duration_days=(2, 3), effect_bps=(-80, -40), conflicts=(tag,) if tag else ())


def test_sampling_is_deterministic() -> None:
    world_a = EventWorld()
    world_b = EventWorld()
    world_a.register(always_prototype("x"))
    world_b.register(always_prototype("x"))
    first = world_a.sample(rng_for_factory(7), 0, 3)
    second = world_b.sample(rng_for_factory(7), 0, 3)
    assert [(e.event_id, e.duration_days, e.effect_bps) for e in first] == [
        (e.event_id, e.duration_days, e.effect_bps) for e in second
    ]


def test_conflicting_event_is_blocked_while_active() -> None:
    world = EventWorld()
    world.register(always_prototype("close", "port"))
    world.register(always_prototype("recover", "port"))
    spawned = world.sample(rng_for_factory(1), 0, 3)
    assert [e.prototype_key for e in spawned] == ["close"]
    spawned_again = world.sample(rng_for_factory(1), 1, 3)
    assert spawned_again == []


def test_lifecycle_ends_after_duration() -> None:
    instance = EventInstance(1, "x", 0, duration_days=2, effect_bps=-50, remaining_days=2)
    instance.advance()
    assert instance.lifecycle is Lifecycle.ONGOING and instance.remaining_days == 1
    instance.advance()
    assert instance.lifecycle is Lifecycle.RESOLVING
    for _ in range(5):
        instance.advance()
    assert instance.lifecycle is Lifecycle.ENDED


def test_disclosure_respects_publish_day() -> None:
    prototype = EventPrototype("policy_tightening", "policy", 3, 100, text_key="policy_tightening")
    instance = EventInstance(1, prototype.key, 3, duration_days=3, effect_bps=-100)
    item = disclose(prototype, instance, SourceType.OFFICIAL, publish_day=4)
    assert item.credibility_bps == 9_500
    assert visible([item], 3) == []
    assert visible([item], 4) == [item]
    assert item.true_effect_bps == -100


def test_world_generates_news_over_time() -> None:
    from datetime import date

    from gfms.core import ruleset as rs
    from gfms.core.calendar import TradingCalendar
    from gfms.lab.market import MarketWorld

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    world = MarketWorld(3, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2), agent_count=6)
    world.run_days(250)
    assert world.news
    assert all(item.text for item in world.news)
    assert all(0 <= item.publish_day <= world._day_index for item in world.news)


def test_active_event_drifts_fundamentals() -> None:
    from datetime import date

    from gfms.core import ruleset as rs
    from gfms.core.calendar import TradingCalendar
    from gfms.core.events import EventInstance
    from gfms.lab.market import MarketWorld

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(11, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2), agent_count=3)
    world.events.active.append(
        EventInstance(999, "supply_shock", 0, duration_days=5, effect_bps=-500, remaining_days=5)
    )
    before = world.agent("agent:001").fundamental
    world.run_day(date(2026, 3, 2))
    after = world.agent("agent:001").fundamental
    assert after < before


def test_event_pool_has_variety() -> None:
    from datetime import date

    from gfms.core import ruleset as rs
    from gfms.core.calendar import TradingCalendar
    from gfms.lab.market import MarketWorld

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027, 2028}))
    world = MarketWorld(
        211, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=4, extra_lev=0, extra_alloc=0,
    )
    world.run_days(700)
    prototypes = {event.prototype_key for event in world.events.active}
    seen = prototypes | {item.text for item in world.news}
    assert len(world.news) > 10
    assert len({item.text for item in world.news}) >= 3


def test_event_effect_fades_during_recovery() -> None:
    instance = EventInstance(1, "x", 0, duration_days=1, effect_bps=-100, remaining_days=1)
    assert instance.current_effect_bps() == -100
    instance.advance()
    assert instance.lifecycle is Lifecycle.RESOLVING
    assert instance.current_effect_bps() < -25


def test_escalation_increases_severity() -> None:
    instance = EventInstance(2, "x", 0, duration_days=3, effect_bps=-100, remaining_days=3)
    instance.escalate()
    assert instance.severity_pct == 150
    assert instance.current_effect_bps() == -150


def test_attention_limits_which_agents_see_an_event() -> None:
    from datetime import date

    from gfms.core import ruleset as rs
    from gfms.core.calendar import TradingCalendar
    from gfms.lab.market import MarketWorld

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(
        221, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=4, extra_lev=0, extra_alloc=0,
    )
    low = world.agent("agent:001")
    world.events.active.append(
        EventInstance(1, "policy_tightening", 0, duration_days=3, effect_bps=-400, remaining_days=3)
    )  # 三级事件
    low.attention = 2
    before = low.fundamental
    world.run_day(date(2026, 3, 2))
    unseen = low.fundamental
    assert unseen >= before, "注意力不足的代理不应看到三级事件（基本面不得因该事件下降）"


def test_rumor_moves_low_attention_agents_then_clarification_stops_it() -> None:
    from datetime import date

    from gfms.core import ruleset as rs
    from gfms.core.calendar import TradingCalendar
    from gfms.lab.market import MarketWorld

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(
        231, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=3, extra_lev=0, extra_alloc=0,
    )
    agent = world.agent("agent:001")
    agent.attention = 2
    world.inject_rumor(-150)
    before = agent.fundamental
    world.run_day(date(2026, 3, 2))
    assert agent.fundamental < before

    world.clarify_rumor()
    mid = agent.fundamental
    world.run_day(date(2026, 3, 3))
    assert world.rumor_sentiment_bps == 0


def test_news_text_variants_are_deterministic() -> None:
    from gfms.core.events import EventInstance
    from gfms.core.news import SourceType, disclose

    prototype = EventPrototype("supply_shock", "supply", 2, 100, text_key="supply_shock")
    first = disclose(prototype, EventInstance(1, "supply_shock", 0, 2, -80), SourceType.WIRE, 0)
    again = disclose(prototype, EventInstance(1, "supply_shock", 0, 2, -80), SourceType.WIRE, 0)
    other = disclose(prototype, EventInstance(2, "supply_shock", 0, 2, -80), SourceType.WIRE, 0)
    assert first.text == again.text
    assert first.text != other.text
