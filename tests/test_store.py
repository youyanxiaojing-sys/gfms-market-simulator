from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.store import Store
from gfms.lab.market import MarketWorld
from gfms.lab.snapshot import dumps, loads


def make_world() -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    return MarketWorld(
        131, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=4, extra_lev=0, extra_alloc=0,
    )


def test_snapshot_roundtrip_through_sqlite(tmp_path) -> None:
    store = Store(tmp_path / "gfms.db")
    store.create_world(1, 131, "CN", "2026-12-02T00:00:00Z")
    world = make_world()
    world.run_days(5)
    sha = store.save_snapshot(1, world._day_index, dumps(world), world.chain.head)
    day, payload, stored = store.load_snapshot(1)
    assert day == 5 and stored == sha
    restored = loads(payload)
    assert restored.chain.head == world.chain.head
    assert restored.book.last_price() == world.book.last_price()
    store.close()


def test_input_log_is_append_only_and_ordered(tmp_path) -> None:
    store = Store(tmp_path / "gfms.db")
    store.create_world(2, 1, "CN", "now")
    assert store.append_command(2, 0, "step", "{}") == 1
    assert store.append_command(2, 10, "order", '{"qty":100}') == 2
    rows = store.commands(2)
    assert [row[0] for row in rows] == [1, 2]
    assert rows[1][3] == '{"qty":100}'
    store.close()


def test_resume_from_database_snapshot(tmp_path) -> None:
    store = Store(tmp_path / "gfms.db")
    store.create_world(3, 141, "CN", "now")
    world = make_world()
    world.run_days(8)
    store.save_snapshot(3, world._day_index, dumps(world), world.chain.head)

    straight = make_world()
    straight.run_days(16)

    _, payload, _ = store.load_snapshot(3)
    resumed = loads(payload)
    for day in resumed.trading_dates(16)[8:]:
        resumed.run_day(day)
    assert resumed.chain.digests() == straight.chain.digests()
    store.close()
