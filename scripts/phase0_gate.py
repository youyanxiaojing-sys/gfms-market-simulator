"""阶段零门禁：把 A2、A3、A7 的最小版本跑一遍并写出证据文件。"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

# Windows 控制台默认代码页会把中文打成乱码，这里统一按 UTF-8 输出。
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from gfms.core.matching import OrderBook  # noqa: E402
from gfms.core.reference_matching import NaiveOrderBook  # noqa: E402
from gfms.lab.world import World  # noqa: E402
from streams import run_stream  # noqa: E402

EVIDENCE = ROOT / "docs" / "evidence" / "phase0-gate.txt"
SEED = 20_261_202
WORLD_DAYS = 60


def subprocess_digests(seed: int, days: int) -> list[str]:
    code = (
        "import json;"
        "from gfms.lab.world import World;"
        f"print(json.dumps(World({seed}).run({days})))"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(out.stdout)


def main() -> int:
    lines: list[str] = []
    failures: list[str] = []

    def say(text: str = "") -> None:
        print(text)
        lines.append(text)

    say("GFMS 阶段零门禁证据")
    say(f"生成时间（墙钟，不参与仿真）：{time.strftime('%Y-%m-%d %H:%M:%S')}")
    say(f"Python：{sys.version.split()[0]}  平台：{sys.platform}")
    say()

    started = time.perf_counter()
    a = subprocess_digests(SEED, WORLD_DAYS)
    b = subprocess_digests(SEED, WORLD_DAYS)
    c = subprocess_digests(SEED + 1, WORLD_DAYS)
    elapsed = time.perf_counter() - started
    same_process = a == b
    diverges = a != c
    say("[A7 确定性 / 双进程]")
    say(f"  两次独立进程、同种子 {SEED}、{WORLD_DAYS} 个模拟日")
    say(f"  摘要链逐日相同：{same_process}")
    say(f"  换种子后摘要链分歧：{diverges}")
    say(f"  首个摘要：{a[0]}")
    say(f"  末日摘要：{a[-1]}")
    say(f"  三次运行总耗时：{elapsed:.2f}s")
    if not (same_process and diverges):
        failures.append("A7")
    say()

    world = World(SEED)
    world.run(WORLD_DAYS)
    world.ledger.assert_invariants()
    totals = world.ledger.unit_totals()
    negative = [
        account.id
        for account in world.ledger.accounts()
        if world.ledger.balance(account.id) < 0 and not account.allow_negative
    ]
    say("[A3 账本守恒]")
    say(f"  连续 {WORLD_DAYS} 个模拟日，每日过账并检查不变量：通过")
    say(f"  CNY 记账单元余额总和：{totals['CNY']}（要求 0）")
    say(f"  SEC:GFX 记账单元余额总和：{totals['SEC:GFX']}（要求 0）")
    say(f"  无法解释的负余额数量：{len(negative)}（要求 0）")
    say(f"  成交笔数：{world.summary()['trades']}  成交量：{world.summary()['volume']}")
    say(f"  账本日志头哈希：{world.ledger.head_hash}")
    say(f"  摘要链头哈希：{world.chain.head}")
    if totals["CNY"] != 0 or totals["SEC:GFX"] != 0 or negative:
        failures.append("A3")
    say()

    n = 1_000_000
    started = time.perf_counter()
    fast_events = run_stream(OrderBook(), seed=42, n=n)
    fast_elapsed = time.perf_counter() - started
    started = time.perf_counter()
    naive_events = run_stream(NaiveOrderBook(), seed=42, n=n)
    naive_elapsed = time.perf_counter() - started
    trades = sum(1 for event in fast_events if event[0] == "Trade")
    identical = fast_events == naive_events
    say("[A2 撮合差分 / 一百万个随机命令]")
    say(f"  命令数：{n}  事件总数：{len(fast_events)}  成交笔数：{trades}")
    say(f"  与朴素参考实现逐事件完全一致：{identical}")
    say(f"  撮合引擎耗时：{fast_elapsed:.2f}s  参考实现耗时：{naive_elapsed:.2f}s")
    if not identical:
        failures.append("A2")
    say()

    say("[阶段零门禁结论]")
    say(f"  通过项：{sorted({'A2', 'A3', 'A7'} - set(failures)) or '无'}")
    say(f"  失败项：{failures or '无'}")

    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n证据已写入：{EVIDENCE}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
