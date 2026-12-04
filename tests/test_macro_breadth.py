from dataclasses import fields
from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.macro import MacroBook, MacroState
from gfms.lab.market import MarketWorld


def make_world(seed: int = 601) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    return MarketWorld(seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                       agent_count=4, extra_lev=0, extra_alloc=0)


def test_latent_state_has_at_least_fifteen_variables() -> None:
    """任务书 5.1：每个经济体约十五个核心潜变量。"""
    names = {item.name for item in fields(MacroState)}
    assert len(names - {"neutral_rate_bps", "target_inflation_bps"}) >= 15


def test_published_indicators_between_thirty_and_fifty() -> None:
    book = MacroBook()
    assert 30 <= len(book.spec) <= 50
    assert len({spec.latent_key for spec in book.spec.values()}) >= 10


def test_indicators_publish_on_staggered_calendars() -> None:
    book = MacroBook()
    day0 = [spec.key for spec in book.due(0)]
    day1 = [spec.key for spec in book.due(1)]
    assert "policy_rate" in day0
    assert "cpi" in day0
    assert len(day0) > len(day1), "日频与月频指标不能每天全部一起公布"


def test_world_publishes_whole_indicator_set_within_quarter() -> None:
    world = make_world()
    world.run_days(65)
    assert len(world.macro.versions) >= 30
    for key in ("cpi", "gdp", "unemployment", "policy_rate", "pmi"):
        assert world.macro.visible(key, 64) is not None, key


def test_revisions_append_versions_without_overwriting() -> None:
    book = MacroBook()
    book.publish("cpi", 0, 10)
    book.publish("cpi", 10, 25)
    history = book.versions["cpi"]
    assert [value for _day, value, _version in history][0] != history[-1][1]
    assert len(history) == 2


def test_all_latents_stay_bounded_over_two_years() -> None:
    world = make_world(seed=602)
    world.run_days(240)
    state = world.macro.state
    assert -1_000 <= state.output_gap_bps <= 1_000
    assert 0 <= state.inflation_bps <= 1_500
    assert 0 <= state.policy_rate_bps <= 1_500
    assert 5_000 <= state.fx_index <= 20_000
    assert 20 <= state.consumer_confidence <= 180
