"""对照实验：同一组种子，不同场景并行跑，结果带完整出处。

任务书 A19：创建对照实验（有无加息）与批量种子运行，生成带出处元数据的对比报告。
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from .market import MarketWorld


def _build(seed: int, days: int, config: dict[str, Any]) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    world = MarketWorld(
        seed,
        ruleset=rs.CN,
        calendar=calendar,
        start_date=date(2026, 3, 2),
        agent_count=6,
        extra_lev=0,
        extra_alloc=0,
        disabled_prototypes=tuple(config.get("disabled_prototypes", ())),
    )
    if "policy_rate_bps" in config:
        world.macro.state.policy_rate_bps = int(config["policy_rate_bps"])
    world.run_days(days)
    closes = [value for value in world.closes if value]
    moves = [
        abs(closes[i] - closes[i - 1]) * 10_000 // max(1, closes[i - 1])
        for i in range(1, len(closes))
    ]
    return world


def _metrics(world: MarketWorld) -> dict[str, float]:
    closes = [value for value in world.closes if value]
    moves = [
        abs(closes[i] - closes[i - 1]) * 10_000 // max(1, closes[i - 1])
        for i in range(1, len(closes))
    ]
    return {
        "final_price": float(closes[-1] if closes else 0),
        "return_bps": float((closes[-1] - closes[0]) * 10_000 // closes[0]) if len(closes) > 1 and closes[0] else 0.0,
        "volatility_bps": float(sum(moves) // len(moves)) if moves else 0.0,
        "trades": float(len(world.trades)),
    }


def run_experiment(
    scenarios: dict[str, dict[str, Any]],
    *,
    seeds: tuple[int, ...] = (1, 2, 3),
    days: int = 120,
) -> dict[str, Any]:
    runs: list[dict[str, Any]] = []
    for name, config in scenarios.items():
        for seed in seeds:
            world = _build(seed, days, config)
            runs.append({
                "scenario": name,
                "seed": seed,
                "config": config,
                **_metrics(world),
                "digest_head": world.chain.head,
            })
    summary: dict[str, dict[str, float]] = {}
    for name in scenarios:
        rows = [row for row in runs if row["scenario"] == name]
        summary[name] = {
            key: sum(row[key] for row in rows) / len(rows)
            for key in ("return_bps", "volatility_bps", "trades", "final_price")
        }
    return {
        "engine_version": "0.1.0",
        "ruleset": rs.CN.key,
        "seeds": list(seeds),
        "days": days,
        "scenarios": list(scenarios),
        "runs": runs,
        "summary": summary,
    }


def write_report(result: dict[str, Any], path: Path | str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def summarise_text(result: dict[str, Any]) -> str:
    lines = [
        "GFMS 对照实验报告",
        f"引擎 0.1.0 · 规则集 {result['ruleset']} · 种子 {result['seeds']} · {result['days']} 个交易日",
        "",
    ]
    for name, item in result["summary"].items():
        lines.append(
            f"{name}: 平均收益 {item['return_bps'] / 100:+.2f}%  "
            f"平均波动 {item['volatility_bps'] / 100:.2f}%  平均成交 {item['trades']:.0f} 笔"
        )
    lines.append("")
    lines.append("出处：每一条运行记录都带种子、配置与摘要链头，见同目录 JSON。")
    return "\n".join(lines) + "\n"
