import subprocess
import sys
from datetime import date
from pathlib import Path

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.store import Store
from gfms.lab.market import MarketWorld
from gfms.lab.snapshot import loads

ROOT = Path(__file__).resolve().parents[1]
SEED = 151


def straight_digests(days: int) -> list[str]:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    world = MarketWorld(
        SEED, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=6, extra_lev=0, extra_alloc=0,
    )
    world.run_days(days)
    return world.chain.digests()


def test_recover_after_hard_kill(tmp_path) -> None:
    db = tmp_path / "crash.db"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "crash_worker.py"), str(db), str(SEED), "6"],
        capture_output=True,
    )
    assert proc.returncode == 9  # 工作进程被强制结束

    store = Store(db)
    day, payload, _sha = store.load_snapshot(1)
    assert day == 6
    restored = loads(payload)
    for trading_day in restored.trading_dates(12)[6:]:
        restored.run_day(trading_day)
    assert restored.chain.digests() == straight_digests(12)
    store.close()
