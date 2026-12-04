"""阶段一门禁：A1、A2、A3、A5、A6、A7 的证据采集。"""

from __future__ import annotations

import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from gfms.core import ruleset as rs  # noqa: E402
from gfms.core.calendar import TradingCalendar, to_epoch_ms  # noqa: E402
from gfms.core.matching import Accepted, Side, Trade  # noqa: E402
from gfms.core.timecontrol import TimeController  # noqa: E402
from gfms.lab.market import MarketWorld  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

TZ = {"US": "America/New_York", "CN": "Asia/Shanghai", "JP": "Asia/Tokyo", "EU": "Europe/London"}
EVIDENCE = ROOT / "docs" / "evidence" / "phase1-gate.txt"
START = date(2026, 3, 2)


def calendar_for(ruleset) -> TradingCalendar:
    return TradingCalendar(TZ[ruleset.key], ruleset.sessions, frozenset(), frozenset({2026}))


def world_for(ruleset, seed: int, agents: int = 4, exclude=("agent:000",)) -> MarketWorld:
    return MarketWorld(
        seed,
        ruleset=ruleset,
        calendar=calendar_for(ruleset),
        start_date=START,
        agent_count=agents,
        exclude_from_auto=exclude,
    )


def main() -> int:
    lines: list[str] = []
    failures: list[str] = []

    def say(text: str = "") -> None:
        print(text)
        lines.append(text)

    say("GFMS 阶段一门禁证据")
    say(f"生成时间（墙钟，不参与仿真）：{time.strftime('%Y-%m-%d %H:%M:%S')}")
    say(f"Python：{sys.version.split()[0]}  平台：{sys.platform}")
    say()

    # ---------------- A1 完整交易 ----------------
    world = world_for(rs.CN, seed=42)
    ts = world.calendar.open_ms(START) + 60_000
    world.place_order("agent:001", Side.SELL, 100, price=10_000, client_order_id="maker-sell", ts=ts)
    events = world.place_order("agent:000", Side.BUY, 300, price=10_000, client_order_id="player-buy", ts=ts)
    trades = [e for e in events if isinstance(e, Trade)]
    accepted = [e for e in events if isinstance(e, Accepted)]
    resting = next(o for o in world.book.open_orders() if o.client_order_id == "player-buy")
    world.cancel_order(resting.order_id, ts + 1)
    world.place_order("agent:001", Side.BUY, 100, price=9_990, client_order_id="maker-buy", ts=ts + 2)
    world.place_order("agent:000", Side.SELL, 100, price=9_990, client_order_id="player-sell", ts=ts + 3)
    world.ledger.assert_invariants()

    a1_ok = (
        len(trades) == 1
        and trades[0].qty == 100
        and bool(accepted)
        and world.ledger.balance(world.agent("agent:000").cash_frozen) == 0
        and world.fee_balance() > 0
        and world.currency_total() == 0
        and world.security_total() == 0
    )
    say("[A1 完整交易 / 玩家账户]")
    say(f"  买入 300 股，部分成交 {trades[0].qty if trades else 0} 股，剩余挂单撤单成功：{a1_ok}")
    say(f"  随后卖出 100 股，成交笔数合计：{len(world.trades)}")
    say(f"  冻结资金清零：{world.ledger.balance(world.agent('agent:000').cash_frozen) == 0}")
    say(f"  费用与税累计（分）：{world.fee_balance()}")
    say(f"  CNY 总额：{world.currency_total()}  证券总额：{world.security_total()}")
    if not a1_ok:
        failures.append("A1")
    say()

    # ---------------- A5 时间控制 ----------------
    baseline = world_for(rs.CN, seed=99).run_days(20)
    controlled_world = world_for(rs.CN, seed=99)
    controller = TimeController(controlled_world, controlled_world.trading_dates(20), speed=1)
    controller.step()
    controller.pause()
    controller.advance(5)
    controller.step()
    controller.resume()
    controller.set_speed(600)
    controller.advance(6)
    controller.jump_to(19)
    a5_ok = controller.digests == baseline
    say("[A5 时间控制]")
    say(f"  连续运行与“单步/暂停/变速/向前跳转”的逐日摘要完全一致：{a5_ok}")
    say(f"  比较天数：{len(baseline)}  末日摘要：{baseline[-1][:16]}…")
    if not a5_ok:
        failures.append("A5")
    say()

    # ---------------- A6 日历与时区 ----------------
    checks = [
        ("美国 2026-03-06 09:30（EST）", "US", date(2026, 3, 6), 14, 30),
        ("美国 2026-03-13 09:30（EDT）", "US", date(2026, 3, 13), 13, 30),
        ("英国 2026-03-27 08:00（GMT）", "EU", date(2026, 3, 27), 8, 0),
        ("英国 2026-04-03 08:00（BST）", "EU", date(2026, 4, 3), 7, 0),
        ("中国 2026-03-06 09:30（CST）", "CN", date(2026, 3, 6), 1, 30),
        ("日本 2026-03-06 09:00（JST）", "JP", date(2026, 3, 6), 0, 0),
    ]
    a6_ok = True
    say("[A6 日历与时区]")
    for label, key, day, hour, minute in checks:
        expected = to_epoch_ms(datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc))
        actual = calendar_for(rs.RULESETS[key]).open_ms(day)
        ok = expected == actual
        a6_ok = a6_ok and ok
        say(f"  {label} -> UTC {hour:02d}:{minute:02d}  匹配：{ok}")
    if not a6_ok:
        failures.append("A6")
    say()

    # ---------------- A3 / A7 长跑 ----------------
    run_world = world_for(rs.CN, seed=20261202, agents=6, exclude=())
    first = run_world.run_days(30)
    second = world_for(rs.CN, seed=20261202, agents=6, exclude=()).run_days(30)
    third = world_for(rs.CN, seed=20261203, agents=6, exclude=()).run_days(30)
    a3_ok = run_world.currency_total() == 0 and run_world.security_total() == 0
    negative = [a for a in run_world.agents() if run_world.ledger.balance(a.cash_available) < 0]
    say("[A3 账本守恒 / 30 个模拟日]")
    say(f"  CNY 总额：{run_world.currency_total()}  证券总额：{run_world.security_total()}")
    say(f"  越界负余额账户：{len(negative)}  费用与税累计（分）：{run_world.fee_balance()}")
    if not a3_ok or negative:
        failures.append("A3")
    say()

    say("[A7 确定性 / 阶段一世界]")
    say(f"  同种子两次运行逐日一致：{first == second}")
    say(f"  换种子后摘要链分歧：{first != third}")
    say(f"  末日摘要：{first[-1][:16]}…  摘要链头：{run_world.chain.head[:16]}…")
    if not (first == second and first != third):
        failures.append("A7")
    say()

    say("[阶段一门禁结论]")
    passed = sorted({"A1", "A3", "A5", "A6", "A7"} - set(failures))
    say(f"  通过项：{passed or '无'}")
    say(f"  失败项：{failures or '无'}")
    say("  说明：A2 的百万条撮合差分沿用阶段零证据（docs/evidence/phase0-gate.txt），撮合引擎本阶段未改动。")

    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n证据已写入：{EVIDENCE}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
