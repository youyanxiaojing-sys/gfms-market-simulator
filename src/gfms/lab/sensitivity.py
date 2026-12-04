"""参数敏感性分析：扫旋钮，看波动与成交的响应，并检查是否发散。

任务书 11.3：参数敏感性分析要给出方向与边界效应。
"""

from __future__ import annotations

from datetime import date
from itertools import product

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from .market import MarketWorld


def _run_one(seed: int, days: int, mm_spread_pct: int, event_rate_pct: int) -> dict[str, float]:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    world = MarketWorld(
        seed,
        ruleset=rs.CN,
        calendar=calendar,
        start_date=date(2026, 3, 2),
        agent_count=6,
        extra_lev=0,
        extra_alloc=0,
    )
    world.mm_spread_pct = mm_spread_pct
    world.event_rate_pct = event_rate_pct
    world.run_days(days)
    closes = [value for value in world.closes if value]
    moves = [
        abs(closes[i] - closes[i - 1]) * 10_000 // max(1, closes[i - 1])
        for i in range(1, len(closes))
    ]
    volatility = sum(moves) // len(moves) if moves else 0
    return {
        "volatility_bps": float(volatility),
        "trades": float(len(world.trades)),
        "last_price": float(closes[-1] if closes else 0),
    }


def sweep(
    *,
    mm_spreads: tuple[int, ...] = (50, 100, 200),
    event_rates: tuple[int, ...] = (0, 100, 200),
    seeds: tuple[int, ...] = (1, 2),
    days: int = 100,
) -> list[dict[str, float]]:
    results: list[dict[str, float]] = []
    for mm, event, seed in product(mm_spreads, event_rates, seeds):
        metrics = _run_one(seed, days, mm, event)
        results.append({
            "mm_spread_pct": float(mm),
            "event_rate_pct": float(event),
            "seed": float(seed),
            **metrics,
        })
    return results


def divergence_flags(results: list[dict[str, float]]) -> list[str]:
    flags: list[str] = []
    for item in results:
        label = f"价差{int(item['mm_spread_pct'])}%/事件{int(item['event_rate_pct'])}% 种子{int(item['seed'])}"
        if item["last_price"] <= 0:
            flags.append(f"{label}: 价格非正")
        if item["volatility_bps"] > 2_000:
            flags.append(f"{label}: 平均波动超过 20%")
        if item["trades"] == 0:
            flags.append(f"{label}: 完全没有成交")
    return flags


def summarise(results: list[dict[str, float]]) -> dict[str, dict[str, float]]:
    grouped: dict[str, list[dict[str, float]]] = {}
    for item in results:
        key = f"价差{int(item['mm_spread_pct'])}%/事件{int(item['event_rate_pct'])}%"
        grouped.setdefault(key, []).append(item)
    return {
        key: {
            "volatility_bps": sum(x["volatility_bps"] for x in rows) / len(rows),
            "trades": sum(x["trades"] for x in rows) / len(rows),
        }
        for key, rows in grouped.items()
    }
