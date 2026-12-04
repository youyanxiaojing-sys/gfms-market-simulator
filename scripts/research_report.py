"""典型事实检验：按任务书规模跑三十个种子 × 五个模拟年。

用法：
    python scripts/research_report.py                 # 三十种子 × 1250 个交易日
    python scripts/research_report.py --seeds 5 --days 200   # 快速自查
"""

from __future__ import annotations

import argparse
import multiprocessing
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gfms.core import ruleset as rs  # noqa: E402
from gfms.core.bars import daily_bars  # noqa: E402
from gfms.core.calendar import TradingCalendar  # noqa: E402
from gfms.core.stats import typical_facts  # noqa: E402
from gfms.lab.market import MarketWorld  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT = ROOT / "docs" / "evidence" / "research-report.txt"
LOG = ROOT / "docs" / "evidence" / "research-progress.log"
KEYS = ["days", "kurtosis", "return_acf1", "abs_return_acf1", "squared_acf_1_10", "leverage", "volume_vol_corr"]

# 接受带来自任务书 11.2，只是起点，不允许为了通过而放宽。
BANDS = {
    "kurtosis": ("超额峰度", ">", 1.0),
    "return_acf1": ("收益一阶自相关", "abs<", 0.1),
    "squared_acf_1_10": ("平方收益 1-10 阶自相关均值", ">", 0.05),
}


def build(seed: int) -> MarketWorld:
    calendar = TradingCalendar(
        "Asia/Shanghai",
        rs.CN.sessions,
        frozenset(),
        frozenset(range(2026, 2034)),
    )
    return MarketWorld(
        seed,
        ruleset=rs.CN,
        calendar=calendar,
        start_date=date(2026, 3, 2),
        agent_count=16,
        extra_lev=2,
        total_shares=2_000_000,
        shares_per_agent=100_000,
        cash_per_agent=1_000_000_000,
    )


def run_seed(task: tuple[int, int]) -> tuple[int, dict[str, float]]:
    seed, days = task
    world = build(seed)
    world.run_days(days)
    bars = daily_bars(world.trades, world.calendar)
    # 用收盘价序列计日：没有成交的交易日也要算进来（成交量记零），
    # 否则统计样本会被“只在有成交的日子取收益”系统性截断。
    closes = list(world.closes)
    volume_by_day = {
        world.calendar.local_date(bar.start_ms).isoformat(): bar.volume for bar in bars
    }
    volumes = [
        volume_by_day.get(day.isoformat(), 0)
        for day in world.trading_dates(len(closes))
    ]
    return seed, typical_facts(closes, volumes)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=30)
    parser.add_argument("--days", type=int, default=1250)
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()

    seeds = tuple(range(1, args.seeds + 1))
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text("", encoding="utf-8")
    started = time.perf_counter()
    rows: list[dict[str, float]] = []
    lines: list[str] = []

    with multiprocessing.Pool(processes=args.jobs) as pool:
        for seed, facts in pool.imap_unordered(run_seed, [(s, args.days) for s in seeds]):
            rows.append(facts)
            lines.append(
                f"种子 {seed:02d}: 天数 {int(facts['days'])} 峰度 {facts['kurtosis']:.2f} "
                f"收益自相关 {facts['return_acf1']:+.3f} |收益|自相关 {facts['abs_return_acf1']:+.3f} "
                f"平方收益自相关 {facts['squared_acf_1_10']:+.3f} "
                f"杠杆 {facts['leverage']:+.4f} 量价 {facts['volume_vol_corr']:+.3f}"
            )
            line = f"完成种子 {seed}（{len(rows)}/{len(seeds)}）"
            print(line, flush=True)
            with LOG.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")

    elapsed = time.perf_counter() - started
    means = {key: sum(row[key] for row in rows) / len(rows) for key in KEYS}
    lines.sort()

    verdicts = []
    for key, (label, op, threshold) in BANDS.items():
        value = means[key]
        ok = value > threshold if op == ">" else abs(value) < threshold
        verdicts.append(f"  {label}：均值 {value:+.3f}，要求 {op} {threshold}，{'通过' if ok else '未通过'}")
    passed = all("未通过" not in line for line in verdicts)

    header = (
        "GFMS 典型事实检验报告\n"
        f"样本：{len(seeds)} 个种子 × {args.days} 个模拟交易日（贴近任务书三十种子 × 五个模拟年）\n"
        f"规则集：{rs.CN.key}  代理：十六个基础代理加两个杠杆代理\n"
        f"耗时：{elapsed:.0f} 秒  CPU 进程：{args.jobs}\n"
    )
    summary = (
        "\n均值：" + "  ".join(f"{key} {means[key]:+.3f}" for key in KEYS) + "\n"
        "\n接受带判定：\n" + "\n".join(verdicts) + "\n"
        f"\n结论：{'全部通过' if passed else '存在未通过项，不得申请阶段二门禁'}\n"
    )
    text = header + "\n".join(lines) + "\n" + summary
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(summary)
    print(f"已写入 {OUT}")
    return 0 if passed else 1


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
