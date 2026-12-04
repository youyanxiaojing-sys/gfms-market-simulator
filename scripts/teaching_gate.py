"""教学层门禁（A20 相关）：蝴蝶实验、蒙特卡洛、运气技能、反事实、情景复盘。"""

from __future__ import annotations

import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gfms.core import ruleset as rs  # noqa: E402
from gfms.core.calendar import TradingCalendar  # noqa: E402
from gfms.lab.butterfly import run as butterfly_run  # noqa: E402
from gfms.lab.counterfactual import compare  # noqa: E402
from gfms.lab.scenario_run import run_scenario  # noqa: E402
from gfms.lab.teaching import luck_and_skill, monte_carlo  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT = ROOT / "docs" / "evidence" / "teaching-gate.txt"


def main() -> int:
    lines: list[str] = []
    failures: list[str] = []

    def say(text: str = "") -> None:
        print(text)
        lines.append(text)

    started = time.perf_counter()
    say("GFMS 教学层门禁证据")
    say(f"生成时间（墙钟，不参与仿真）：{time.strftime('%Y-%m-%d %H:%M:%S')}")
    say()

    zero = butterfly_run(161, 30, perturb_bps=0)
    perturbed = butterfly_run(161, 60)
    say("[蝴蝶实验]")
    say(f"  零扰动同线：{zero['same_line']}（要求 True）")
    say(f"  五十基点扰动后两条线分叉：{not perturbed['same_line']}（价格末差 {perturbed['final_divergence_bps']} 个基点）")
    if not zero["same_line"] or perturbed["same_line"]:
        failures.append("butterfly")
    say()

    mc = monte_carlo(10, 120)
    say("[蒙特卡洛集合]")
    say(f"  10 个种子 × 120 日：均值 {mc['mean'] * 100:+.2f}%，区间 {mc['min'] * 100:+.2f}% ~ {mc['max'] * 100:+.2f}%")
    if not mc["min"] <= mc["mean"] <= mc["max"]:
        failures.append("monte-carlo")
    say()

    luck = luck_and_skill(0.02, seed_count=10, days=120)
    say("[运气与技能]")
    say(f"  收益 +2% 在同一世界分布中的百分位：{luck['percentile']:.0f}%")
    if not 0 <= luck["percentile"] <= 100:
        failures.append("luck")
    say()

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    result = compare(
        11,
        ruleset=rs.CN,
        calendar=calendar,
        start_date=date(2026, 3, 2),
        days=150,
        disabled_prototypes=("supply_shock", "demand_boom", "policy_tightening"),
        agent_count=6,
        extra_lev=0,
        extra_alloc=0,
    )
    say("[反事实归因（近似）]")
    say(f"  去掉核心事件后末日价格差：{result['diff_bps']} 个基点；两条线分叉：{not result['same_line']}")
    if result["same_line"] and result["base_events"]:
        failures.append("counterfactual")
    say()

    first = run_scenario("rate_hike", seed=1, days=30)
    second = run_scenario("rate_hike", seed=1, days=30)
    say("[情景复盘]")
    say(f"  rate_hike 可复现：{first['digest_head'] == second['digest_head']}；"
        f"收益 {first['return_bps'] / 100:+.2f}%，成交 {first['trades']} 笔")
    if first["digest_head"] != second["digest_head"]:
        failures.append("scenario")
    say()

    say(f"[结论] 通过：{sorted({'butterfly', 'monte-carlo', 'luck', 'counterfactual', 'scenario'} - set(failures)) or '无'}")
    say(f"        失败：{failures or '无'}")
    say(f"耗时：{time.perf_counter() - started:.1f} 秒")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n证据已写入 {OUT}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
