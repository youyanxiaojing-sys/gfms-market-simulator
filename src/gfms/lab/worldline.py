"""世界线分叉：从历史快照开出新线，原线原封不动。

任务书 3.3：向后回溯等于选择一个历史快照并分叉出新的世界线。
"""

from __future__ import annotations

import time
from typing import Any

from gfms.core.store import Store
from .snapshot import dumps, loads


def fork_line(
    store: Store,
    parent_id: int,
    fork_day: int,
    child_id: int,
    *,
    preset: str | None = None,
) -> Any:
    day, payload, _sha = store.load_snapshot(parent_id, fork_day)
    world = loads(payload)
    if preset:
        from gfms.content.presets import apply

        apply(world, preset)
    store.create_world(child_id, world.seed, world.ruleset.key, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    store.save_snapshot(child_id, day, dumps(world), world.chain.head)
    store.register_fork(child_id, parent_id, day, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    return world


def compare_lines(parent: Any, child: Any, days: int) -> dict[str, Any]:
    """两条线各自从当前状态继续推进，比较末日价格与摘要。"""
    for day in parent.trading_dates(days):
        parent.run_day(day)
        child.run_day(day)
    a, b = parent.book.last_price(), child.book.last_price()
    diff = (a - b) * 10_000 // b if a and b else 0
    return {
        "parent_last": a,
        "child_last": b,
        "diff_bps": diff,
        "same_digests": parent.chain.digests() == child.chain.digests(),
    }
