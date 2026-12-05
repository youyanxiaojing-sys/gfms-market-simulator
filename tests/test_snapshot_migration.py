import pickle
from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab import snapshot
from gfms.lab.market import MarketWorld


def test_old_snapshot_is_migrated_with_defaults() -> None:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(31, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                        agent_count=4, extra_lev=0, extra_alloc=0)
    # 模拟旧版本：删掉后加的字段，按版本 1 打包
    for name in snapshot.V1_DEFAULTS:
        if hasattr(world, name):
            delattr(world, name)
    for name in ("gold", "sfc"):
        if hasattr(world, name):
            delattr(world, name)
    payload = {"version": 1, "ruleset": world.ruleset.key, "stock": world.stock, "world": world}
    restored = snapshot.loads(pickle.dumps(payload))
    assert restored.vol_fast_bps == 0
    assert restored.gold.is_model_price() is True
    assert restored.sfc.check() == []
    assert restored.breaker_active is False


def test_newer_snapshot_is_rejected() -> None:
    from gfms.core.errors import GFMSError
    payload = {"version": 99, "world": None}
    try:
        snapshot.loads(pickle.dumps(payload))
    except ValueError:
        return
    raise AssertionError("过新版本的快照必须拒绝加载")
