"""批量跑 AI 交易员环境（Mesa 式批量实验的最小版本）。

用法：python scripts/ai_trader_sweep.py --seeds 10 --steps 80
输出：控制台汇总 + docs/evidence/ai-trader-sweep.csv
"""
from __future__ import annotations

import argparse
import csv
import random
from pathlib import Path

from gfms.lab.trader_env import TraderEnv


def run(seed: int, steps: int) -> dict[str, float | int]:
    env = TraderEnv(seed=seed, crowd_size=800, max_steps=steps)
    env.reset()
    start = env._equity()
    peak = start
    worst = 0
    rng = random.Random(seed)
    for _ in range(steps):
        _, _, done, info = env.step(rng.randrange(5))
        peak = max(peak, info["equity"])
        worst = min(worst, (info["equity"] - peak) * 10_000 // max(1, peak))
        if done:
            break
    end = env._equity()
    return {
        "seed": seed,
        "return_bps": (end - start) * 10_000 // max(1, start),
        "max_drawdown_bps": worst,
        "trades": env._shares() // env._world().ruleset.lot_size,
        "equity": end,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--steps", type=int, default=80)
    args = parser.parse_args()

    rows = [run(seed, args.steps) for seed in range(1, args.seeds + 1)]
    average = sum(row["return_bps"] for row in rows) / len(rows)
    worst = min(row["max_drawdown_bps"] for row in rows)
    print(f"随机策略 {len(rows)} 个种子，平均收益 {average:.0f} 个基点，最差回撤 {worst} 个基点")

    output = Path("docs/evidence/ai-trader-sweep.csv")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print("已写入", output)


if __name__ == "__main__":
    main()
