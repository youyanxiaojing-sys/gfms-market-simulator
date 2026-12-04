"""教学与研究工具：蒙特卡洛集合、运气与技能比较、情景库。"""

from __future__ import annotations

from datetime import date
from statistics import mean

from gfms.content.scenarios import SCENARIOS
from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from .market import MarketWorld


def _world(seed: int, days: int) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    world = MarketWorld(
        seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=8, extra_lev=0, extra_alloc=0,
    )
    world.run_days(days)
    return world


def buy_and_hold_return(world: MarketWorld) -> float:
    closes = [value for value in world.closes if value]
    if len(closes) < 2 or not closes[0]:
        return 0.0
    return closes[-1] / closes[0] - 1.0


def monte_carlo(seed_count: int, days: int) -> dict[str, object]:
    results = []
    for seed in range(1, seed_count + 1):
        world = _world(seed, days)
        results.append({"seed": seed, "return": buy_and_hold_return(world),
                        "trades": len(world.trades), "digest": world.chain.head})
    returns = sorted(item["return"] for item in results)
    return {
        "runs": results,
        "mean": mean(returns),
        "min": returns[0],
        "max": returns[-1],
        "median": returns[len(returns) // 2],
    }


def buy_hold_benchmark(days: int, samples: int = 5) -> list[float]:
    return [buy_and_hold_return(_world(seed, days)) for seed in range(1, samples + 1)]


def percentile_of(value: float, distribution: list[float]) -> float:
    if not distribution:
        return 0.0
    below = sum(1 for item in distribution if item < value)
    return below * 100.0 / len(distribution)


def luck_and_skill(player_return: float, strategy: str = "buy_and_hold", seed_count: int = 20, days: int = 120) -> dict[str, object]:
    result = monte_carlo(seed_count, days)
    distribution = sorted(item["return"] for item in result["runs"])
    percentile = percentile_of(player_return, distribution)
    return {
        "strategy": strategy,
        "player_return": player_return,
        "percentile": percentile,
        "mean": result["mean"],
        "min": result["min"],
        "max": result["max"],
        "samples": seed_count,
        "note": "百分位越高，说明结果越不可能只靠运气；样本越多结论越稳。",
    }


def scenario_catalog() -> list[dict[str, object]]:
    return [
        {
            "key": item.key,
            "name": item.name,
            "mechanism": item.mechanism,
            "learning_goal": item.learning_goal,
            "indicators": list(item.indicators),
            "questions": list(item.questions),
        }
        for item in SCENARIOS
    ]
