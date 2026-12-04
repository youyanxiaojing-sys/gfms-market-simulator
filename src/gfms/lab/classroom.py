"""课堂模式：教师开场景，学生从同一起点各自运行，评分按风险调整并显示运气成分。

任务书 10.1：首期所有玩家共享一条世界线模板；每个学生拿到同种子同配置的世界副本，
各自决策，评分以风险调整后的表现为主，并显示运气占多少。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from statistics import mean, stdev
from typing import Callable

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.matching import Side
from .market import MarketWorld

PLAYER = "agent:000"
Strategy = Callable[[MarketWorld, date, int], list[tuple[Side, int, int | None]]]


@dataclass
class StudentResult:
    name: str
    total_return: float
    volatility: float
    risk_adjusted: float
    trades: int


def buy_and_hold(world: MarketWorld, day: date, ts: int) -> list[tuple[Side, int, int | None]]:
    if world._day_index != 0:
        return []
    return [(Side.BUY, 5_000, 20_000)]


def momentum(world: MarketWorld, day: date, ts: int) -> list[tuple[Side, int, int | None]]:
    closes = world.closes[-5:]
    if len(closes) < 5:
        return []
    price = world.book.last_price() or 10_000
    if closes[-1] > closes[0]:
        return [(Side.BUY, 100, price + 20)]
    return [(Side.SELL, 100, max(1, price - 20))]


def _world(seed: int) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    return MarketWorld(
        seed,
        ruleset=rs.CN,
        calendar=calendar,
        start_date=date(2026, 3, 2),
        agent_count=8,
        exclude_from_auto=(PLAYER,),
        extra_lev=0,
        extra_alloc=0,
    )


def _equity(world: MarketWorld) -> int:
    agent = world.agent(PLAYER)
    price = world.book.last_price() or 0
    return (
        world.ledger.balance(agent.cash_available)
        + world.ledger.balance(agent.sec_available) * price
        + world.ledger.balance(agent.sec_pending) * price
    )


def run_student(seed: int, days: int, strategy: Strategy, name: str = "student") -> StudentResult:
    world = _world(seed)
    equity_curve: list[int] = []
    for day in world.trading_dates(days):
        ts = world.calendar.open_ms(day) + 60_000
        for side, qty, price in strategy(world, day, ts):
            if price is None:
                world.place_order(PLAYER, side, qty, price=None, protection_price=10_000,
                                  client_order_id=f"{name}:{day.isoformat()}", ts=ts)
            else:
                world.place_order(PLAYER, side, qty, price=int(price),
                                  client_order_id=f"{name}:{day.isoformat()}", ts=ts)
        world.run_day(day)
        equity_curve.append(_equity(world))

    if len(equity_curve) < 3 or equity_curve[0] <= 0:
        return StudentResult(name, 0.0, 0.0, 0.0, 0)
    returns = [
        equity_curve[i] / equity_curve[i - 1] - 1.0
        for i in range(1, len(equity_curve))
        if equity_curve[i - 1] > 0
    ]
    total = equity_curve[-1] / equity_curve[0] - 1.0
    volatility = stdev(returns) if len(returns) > 1 else 0.0
    risk_adjusted = total / volatility if volatility > 0 else 0.0
    return StudentResult(name, total, volatility, risk_adjusted, len(world.trades))


def run_class(seed: int, days: int, strategies: dict[str, Strategy]) -> dict[str, StudentResult]:
    return {name: run_student(seed, days, strategy, name) for name, strategy in strategies.items()}


def luck_percentile(seed: int, days: int, result: StudentResult, samples: int = 10) -> float:
    benchmarks = []
    for index in range(1, samples + 1):
        benchmark = run_student(seed + index, days, buy_and_hold, f"bench{index}")
        benchmarks.append(benchmark.total_return)
    if not benchmarks:
        return 0.0
    return sum(1 for value in benchmarks if value < result.total_return) * 100.0 / len(benchmarks)
