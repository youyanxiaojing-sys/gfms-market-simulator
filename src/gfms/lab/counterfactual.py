"""反事实归因：同一主种子下重跑一条世界线，去掉指定事件或因素，比较两边差异。

任务书 10.2 第二层：精确归因要靠分叉重跑，成本高、按需触发。
阶段内先实现“从头重跑”的近似版本，快照分叉留到持久化之后。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from gfms.core.calendar import TradingCalendar
from gfms.core.ruleset import Ruleset
from .market import MarketWorld


def _build(seed: int, ruleset: Ruleset, calendar: TradingCalendar, start_date: date, disabled: tuple[str, ...], **kwargs: Any) -> MarketWorld:
    return MarketWorld(
        seed,
        ruleset=ruleset,
        calendar=calendar,
        start_date=start_date,
        disabled_prototypes=disabled,
        **kwargs,
    )


def compare(
    seed: int,
    *,
    ruleset: Ruleset,
    calendar: TradingCalendar,
    start_date: date,
    days: int,
    disabled_prototypes: tuple[str, ...] = (),
    **world_kwargs: Any,
) -> dict[str, Any]:
    base = _build(seed, ruleset, calendar, start_date, (), **world_kwargs)
    base.run_days(days)
    alternative = _build(seed, ruleset, calendar, start_date, disabled_prototypes, **world_kwargs)
    alternative.run_days(days)

    base_price = base.book.last_price()
    alt_price = alternative.book.last_price()
    diff_bps = 0
    if base_price and alt_price:
        diff_bps = (base_price - alt_price) * 10_000 // alt_price
    return {
        "base_last": base_price,
        "alt_last": alt_price,
        "diff_bps": diff_bps,
        "base_trades": len(base.trades),
        "alt_trades": len(alternative.trades),
        "base_events": len(base.news),
        "alt_events": len(alternative.news),
        "same_line": base.chain.digests() == alternative.chain.digests(),
        "note": "从头重跑的近似归因；快照分叉要等持久化落地。",
    }
