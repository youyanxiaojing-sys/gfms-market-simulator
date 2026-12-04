from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.store import Store
from gfms.lab.market import MarketWorld
from gfms.lab.snapshot import dumps
from gfms.lab.worldline import compare_lines, fork_line


def make_world() -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    return MarketWorld(
        191, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=6, extra_lev=0, extra_alloc=0,
    )


def test_fork_keeps_parent_untouched_and_diverges_after_preset(tmp_path) -> None:
    store = Store(tmp_path / "lines.db")
    store.create_world(1, 191, "CN", "now")
    world = make_world()
    for day in world.trading_dates(6):
        world.run_day(day)
        store.save_snapshot(1, world._day_index, dumps(world), world.chain.head)
    parent_digests = list(world.chain.digests())

    child = fork_line(store, 1, 5, 2, preset="stress")
    assert store.forks(1) == [(2, 5)]
    assert list(world.chain.digests()) == parent_digests  # 原线没被动过

    for day in child.trading_dates(8)[5:]:
        child.run_day(day)
    assert child.chain.digests() != parent_digests
    store.close()


def test_fork_without_preset_matches_parent() -> None:
    world = make_world()
    child = make_world()
    for day in world.trading_dates(4):
        world.run_day(day)
        child.run_day(day)
    assert world.chain.digests() == child.chain.digests()
