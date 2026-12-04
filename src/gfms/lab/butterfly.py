"""蝴蝶实验：同一快照、只差一个极小扰动，看两条世界线何时分道扬镳。

任务书 10.3：扰动可以是“一笔最小订单”或“某个初值的微小改动”。
这里用基本面一个基点的改动，保证扰动一定发生且可复现。
"""

from __future__ import annotations

from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from .market import MarketWorld


def _build(seed: int) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    return MarketWorld(
        seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=8, extra_lev=0, extra_alloc=0,
    )


def run(seed: int, days: int, *, perturb_agent: str = "agent:001", perturb_bps: int = 50) -> dict[str, object]:
    base = _build(seed)
    perturbed = _build(seed)
    agent = perturbed.agent(perturb_agent)
    agent.fundamental = agent.fundamental + agent.fundamental * perturb_bps // 10_000

    divergence: list[int] = []
    for day in base.trading_dates(days):
        base.run_day(day)
        perturbed.run_day(day)
        a = base.book.last_price()
        b = perturbed.book.last_price()
        if a and b:
            divergence.append(abs(a - b) * 10_000 // b)
        else:
            divergence.append(0)

    return {
        "seed": seed,
        "days": days,
        "perturbation": f"{perturb_agent} 基本面 +{perturb_bps} 个基点",
        "divergence_bps": divergence,
        "final_divergence_bps": divergence[-1] if divergence else 0,
        "same_line": base.chain.digests() == perturbed.chain.digests(),
        "note": "同输入永远逐位相同；差一个基点就会慢慢走成两条路。",
    }
