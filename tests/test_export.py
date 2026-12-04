import csv
import json
from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.export import export_trades, reproducible_package, write_package
from gfms.lab.market import MarketWorld


def make_world() -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(
        181, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=4, extra_lev=0, extra_alloc=0,
    )


def test_export_trades_writes_one_row_per_trade(tmp_path) -> None:
    world = make_world()
    world.run_days(20)
    path = tmp_path / "trades.csv"
    count = export_trades(world, path)
    rows = list(csv.reader(path.open(encoding="utf-8")))
    assert count == len(world.trades)
    assert rows[0][0] == "trade_id"
    assert len(rows) == count + 1


def test_package_contains_seed_and_digest_chain(tmp_path) -> None:
    world = make_world()
    world.run_days(10)
    package = reproducible_package(world)
    assert package["seed"] == 181
    assert len(package["daily_digests"]) == 10
    path = write_package(world, tmp_path / "package.json")
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert loaded == package
