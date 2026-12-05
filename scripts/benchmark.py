"""性能基准：任务书 8.3 的参考场景。

四个市场、三十只股票、约两千个代理，无界面最高速度运行，测每分钟能跑多少个模拟交易日。
结果写入 docs/evidence/benchmark.txt，供各阶段汇报引用。
"""

from __future__ import annotations

import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gfms.content.universe import MARKETS, MARKET_META  # noqa: E402
from gfms.core import ruleset as rs  # noqa: E402
from gfms.core.calendar import TradingCalendar  # noqa: E402
from gfms.lab.multi import MultiMarket  # noqa: E402
from gfms.lab.stockmarket import StockMarket  # noqa: E402

OUT = ROOT / "docs" / "evidence" / "benchmark.txt"


def build(agent_count: int) -> tuple[MultiMarket, int]:
    multi = MultiMarket()
    total_agents = 0
    for offset, (market_key, stocks) in enumerate(MARKETS.items()):
        meta = MARKET_META[market_key]
        rules = getattr(rs, market_key)
        calendar = TradingCalendar(meta["timezone"], rules.sessions, frozenset(), frozenset({2026}))
        market = StockMarket(
            90_000 + offset * 100,
            ruleset=rules, calendar=calendar, start_date=date(2026, 3, 2),
            stocks=stocks, agent_count=agent_count,
            crowd_size=2_000, crowd_activation_bps=60,
        )
        total_agents += agent_count * len(stocks)
        for stock, world in market.worlds.items():
            multi.add(f"{market_key}:{stock}", world)
    return multi, total_agents


def main() -> int:
    lines = ["GFMS 性能基准（任务书 8.3）", f"生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}", ""]
    results = []
    for agent_count, label in ((8, "终端默认人群"), (64, "接近两千代理")):
        multi, total_agents = build(agent_count)
        days = multi.markets[multi.keys()[0]].market.trading_dates(10)
        started = time.perf_counter()
        for day in days:
            multi.run_day(day)
        elapsed = time.perf_counter() - started
        per_minute = 60.0 * len(days) / elapsed
        results.append((label, len(multi.keys()), total_agents, elapsed, per_minute))
        lines.append(
            f"{label}：{len(multi.keys())} 只股票、{total_agents} 个命名代理加每只 2000 散户，"
            f"10 个模拟日耗时 {elapsed:.2f} 秒，每分钟 {per_minute:.1f} 个模拟交易日"
        )
    target = 20.0
    best = max(item[4] for item in results)
    lines.append("")
    lines.append(f"目标：每分钟不少于 {target:.0f} 个模拟交易日（四核笔记本）")
    lines.append("结论：" + ("达标" if best >= target else "未达标") + f"（最好 {best:.1f}）")
    text = "\n".join(lines) + "\n"
    print(text)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    return 0 if best >= target else 1


if __name__ == "__main__":
    raise SystemExit(main())
