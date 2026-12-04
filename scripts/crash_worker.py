"""A18 演练用子进程：跑若干天、存快照，然后模拟强制结束。"""

from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gfms.core import ruleset as rs  # noqa: E402
from gfms.core.calendar import TradingCalendar  # noqa: E402
from gfms.core.store import Store  # noqa: E402
from gfms.lab.market import MarketWorld  # noqa: E402
from gfms.lab.snapshot import dumps  # noqa: E402


def main() -> int:
    db = sys.argv[1]
    seed = int(sys.argv[2])
    save_days = int(sys.argv[3])
    store = Store(db)
    store.create_world(1, seed, "CN", "2026-12-02T00:00:00Z")
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    world = MarketWorld(
        seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=6, extra_lev=0, extra_alloc=0,
    )
    for day in world.trading_dates(save_days):
        world.run_day(day)
        store.save_snapshot(1, world._day_index, dumps(world), world.chain.head)
    # 强制结束，不执行任何清理
    os._exit(9)


if __name__ == "__main__":
    raise SystemExit(main())
