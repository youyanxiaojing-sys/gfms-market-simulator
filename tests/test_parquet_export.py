from datetime import date
from pathlib import Path

import pytest

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.export import export_trades_parquet
from gfms.lab.market import MarketWorld


def test_trades_export_to_parquet(tmp_path: Path) -> None:
    pytest.importorskip("pyarrow")
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(55, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                        agent_count=6, extra_lev=0, extra_alloc=0)
    world.run_days(5)
    target = tmp_path / "trades.parquet"
    rows = export_trades_parquet(world, target)
    assert rows == len(world.trades) > 0
    import pyarrow.parquet as pq
    table = pq.read_table(target)
    assert table.num_rows == rows
    assert set(table.column_names) == {"trade_id", "sim_ms", "price", "qty", "buyer", "seller"}
