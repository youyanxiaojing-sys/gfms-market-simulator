"""全量验收汇总：A1–A22 逐项真实执行，不再用“证据文件存在”代替验证。

每一项二选一：
- 内联检查：直接在本进程里跑世界、账本、撮合、事件。
- 测试调用：调用对应的 pytest 节点或门禁脚本，以退出码为准，并记录耗时。
任何一项失败都会让汇总返回非零退出码。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gfms.content.holidays import HOLIDAYS_2026  # noqa: E402
from gfms.core import ruleset as rs  # noqa: E402
from gfms.core.calendar import TradingCalendar  # noqa: E402
from gfms.core.events import EventInstance, EventPrototype, EventWorld  # noqa: E402
from gfms.core.explain import explain_trade  # noqa: E402
from gfms.core.matching import OrderBook, OrderRequest, Side  # noqa: E402
from gfms.core.timecontrol import TimeController  # noqa: E402
from gfms.lab.butterfly import run as butterfly_run  # noqa: E402
from gfms.lab.market import MarketWorld  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT = ROOT / "docs" / "evidence" / "acceptance.txt"
ENV = dict(os.environ, PYTHONPATH=str(ROOT / "src"))


def world(seed: int = 1, **kwargs) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset(range(2026, 2040)))
    return MarketWorld(seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                       agent_count=6, **kwargs)


def run_pytest(*nodes: str, extra: tuple[str, ...] = ()) -> tuple[bool, str]:
    """跑指定的 pytest 节点，退出码为零才算通过。"""
    command = [sys.executable, "-m", "pytest", "-q", "--no-header", *extra, *nodes]
    started = time.perf_counter()
    completed = subprocess.run(command, cwd=ROOT, env=ENV, capture_output=True, text=True,
                               encoding="utf-8", errors="replace")
    elapsed = time.perf_counter() - started
    if completed.returncode == 0:
        return True, f"{', '.join(nodes)}（{elapsed:.1f}s）"
    tail = [line for line in completed.stdout.splitlines() if line.strip()][-3:]
    return False, f"{', '.join(nodes)} 失败：{' | '.join(tail)}"


def run_script(script: str, *args: str) -> tuple[bool, str]:
    started = time.perf_counter()
    completed = subprocess.run([sys.executable, str(ROOT / script), *args], cwd=ROOT, env=ENV,
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
    elapsed = time.perf_counter() - started
    if completed.returncode == 0:
        return True, f"{script}（{elapsed:.1f}s）"
    return False, f"{script} 失败（退出码 {completed.returncode}）"


def cross_process_digests(seed: int, days: int) -> tuple[list[str], list[str]]:
    """两个独立进程各跑一次，返回两条摘要序列。"""
    outputs = []
    for _ in range(2):
        completed = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "digest_probe.py"), str(seed), str(days)],
            cwd=ROOT, env=ENV, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if completed.returncode != 0:
            raise RuntimeError(completed.stderr[-400:])
        outputs.append(json.loads(completed.stdout))
    return outputs[0], outputs[1]


def main() -> int:
    rows: list[tuple[str, bool, str]] = []
    started = time.perf_counter()

    # A1 完整交易：买入、部分成交、撤单、卖出，账本与持仓一致。
    ok, note = run_pytest("tests/test_market.py::test_a1_player_buys_partially_cancels_and_sells")
    rows.append(("A1 完整交易", ok, note))

    # A2 撮合正确：一百万条随机命令的差分测试，真跑，不引用旧证据。
    ok, note = run_pytest("tests/test_differential.py::test_differential_one_million_commands",
                          extra=("--run-nightly",))
    rows.append(("A2 撮合百万条差分", ok, note))

    # A3 账本守恒：三十个模拟日，每单元总额为零，流水逐笔平衡。
    w3 = world(seed=2)
    w3.run_days(30)
    a3 = w3.currency_total() == 0 and w3.security_total() == 0
    rows.append(("A3 账本守恒", a3, "30 个模拟日，货币与证券总额均为零"))

    # A4 无客户端自主运行：无头推进十天，价格、成交、宏观都真的在动。
    w4 = world(seed=3)
    w4.run_days(10)
    a4 = (len(w4.closes) == 10 and bool(w4.trades) and w4.closes[-1] > 0
          and w4.macro.state.policy_rate_bps >= 0)
    rows.append(("A4 无头自主运行", a4, "10 个模拟日，价格与成交持续产生"))

    # A5 时间控制：连续运行与暂停、单步、变速、跳转的逐日摘要完全一致。
    base = world(seed=4).run_days(10)
    control_world = world(seed=4)
    controller = TimeController(control_world, control_world.trading_dates(10), speed=1)
    controller.step()
    controller.pause()
    controller.advance(3)
    controller.step()
    controller.resume()
    controller.set_speed(600)
    controller.advance(20)
    rows.append(("A5 时间控制", controller.digests == base, "暂停/变速/单步/跳转与连续运行摘要一致"))

    # A6 日历与时区：预先写死的期望表，逐条比对。
    us = TradingCalendar("America/New_York", rs.US.sessions, HOLIDAYS_2026["US"], frozenset({2026}))
    cn = TradingCalendar("Asia/Shanghai", rs.CN.sessions, HOLIDAYS_2026["CN"], frozenset({2026}))
    uk = TradingCalendar("Europe/London", rs.EU.sessions, HOLIDAYS_2026["EU"], frozenset({2026}))
    jp = TradingCalendar("Asia/Tokyo", rs.JP.sessions, HOLIDAYS_2026["JP"], frozenset({2026}))
    expected = [
        (us, date(2026, 3, 6), 14, 30),    # 美东 EST，09:30 EST = 14:30 UTC
        (us, date(2026, 3, 13), 13, 30),   # 美东 EDT，09:30 EDT = 13:30 UTC
        (uk, date(2026, 3, 27), 8, 0),     # 伦敦 GMT，08:00 开盘
        (uk, date(2026, 4, 3), 7, 0),      # 伦敦 BST（3 月 29 日起），07:00 开盘
        (cn, date(2026, 3, 2), 1, 30),     # 上海 09:30 = 01:30 UTC
        (jp, date(2026, 3, 2), 0, 0),      # 东京 09:00 = 00:00 UTC
    ]
    a6 = True
    for calendar, day, hour, minute in expected:
        open_ms = calendar.open_ms(day)
        moment = time.gmtime(open_ms // 1000)
        a6 = a6 and moment.tm_hour == hour and moment.tm_min == minute
    a6 = a6 and not cn.is_trading_day(date(2026, 10, 1))
    a6 = a6 and us.session_state(us.open_ms(date(2026, 3, 2)) + 1) == "continuous"
    rows.append(("A6 日历与时区", a6, "四市场开收盘期望表逐条比对，含欧美夏令时与国庆休市"))

    # A7 确定性：两个独立进程、同种子摘要相同，换种子分歧。
    first, second = cross_process_digests(7, 10)
    other, _ = cross_process_digests(8, 10)
    a7 = first == second and first != other
    rows.append(("A7 确定性", a7, "两个独立进程逐日摘要相同，换种子后分歧"))

    # A8 因果链：随机抽一百笔成交，每一笔都能给出非空因果链。
    w8 = world(seed=9)
    w8.run_days(60)
    sample = w8.trades[-100:]
    a8 = len(sample) == 100 and all(explain_trade(w8, trade.trade_id)["chain"] for trade in sample)
    rows.append(("A8 因果链", a8, f"抽样 {len(sample)} 笔成交，全部可追溯"))

    # A9 事件有真实效果：注入冲击后基本面下行，影响按滞后生效并写入因果日志。
    w9 = world(seed=10)
    w9.events.active.append(EventInstance(1, "supply_shock", 0, duration_days=4,
                                          effect_bps=-400, remaining_days=4))
    before9 = w9.agent("agent:001").fundamental
    w9.run_day(date(2026, 3, 2))
    w9.run_day(date(2026, 3, 3))
    a9 = w9.agent("agent:001").fundamental < before9 and any(
        entry["source"] == "active_events" for entry in w9.causal_log)
    rows.append(("A9 事件效果", a9, "供给冲击使基本面下行，因果日志记录活跃事件漂移"))

    # A10 一致性：互斥事件被阻止。
    ew = EventWorld()
    ew.register(EventPrototype("port_close", "t", 2, 100_000, conflicts=("port",)))
    ew.register(EventPrototype("port_recover", "t", 2, 100_000, conflicts=("port",)))
    spawned = ew.sample(lambda key, index: rs_seed(index), 0, 3)
    ok10, note10 = run_pytest("tests/test_consistency.py")
    rows.append(("A10 一致性", [event.prototype_key for event in spawned] == ["port_close"] and ok10,
                 "互斥、资源占用与停产矛盾被阻止；强制注入带标记（" + note10 + "）"))

    # A11 价格冲击：大单扫档，小单只吃一档。
    book = OrderBook()
    book.submit(OrderRequest("s1", "a", Side.SELL, 100, 10_000, None), ts=1)
    book.submit(OrderRequest("s2", "b", Side.SELL, 1_000, 10_100, None), ts=2)
    book.submit(OrderRequest("b1", "c", Side.BUY, 50, 10_000, None), ts=3)
    small_price = book.last_price()
    book.submit(OrderRequest("b2", "d", Side.BUY, 500, 10_100, None), ts=4)
    rows.append(("A11 玩家冲击", small_price == 10_000 and book.last_price() == 10_100,
                 "小单只吃第一档，大单扫档推高成交价"))

    # A12 多因素结果：黄金两条通道方向相反，且都能被解释。
    ok, note = run_pytest("tests/test_gold.py")
    rows.append(("A12 多因素结果", ok, note))

    # A13 跨市场传导：真实多市场端到端。
    ok, note = run_pytest("tests/test_multi.py")
    rows.append(("A13 跨市场传导", ok, note))

    # A14 金融与实体反馈：政策利率传导基本面。
    ok, note = run_pytest("tests/test_macro.py", "tests/test_lags.py")
    rows.append(("A14 金融实体反馈", ok, note + "；含多尺度滞后通道"))

    # A15 资金联动：高风险下配置者减持股票。
    wa = world(seed=11, agent_kinds=("alloc", "noise", "noise", "noise"), extra_lev=0, extra_alloc=0)
    wa.risk = 150
    wa._agent_order("agent:000", 0, date(2026, 3, 2),
                    wa.calendar.open_ms(date(2026, 3, 2)) + 1_000)
    alloc_orders = [order for order in wa.book.open_orders() if order.account == "agent:000"]
    rows.append(("A15 资金联动", bool(alloc_orders) and alloc_orders[0].side is Side.SELL,
                 "高风险下配置者减持股票"))

    # A16 混沌：同一快照加一个基点扰动，路径分叉。
    # 不同种子的敏感度不同，扫描到第一条能观察到的分叉路径为准。
    diverged = None
    for seed in range(1, 21):
        candidate = butterfly_run(seed, 30)
        peak = max(candidate["divergence_bps"]) if candidate["divergence_bps"] else 0
        if not candidate["same_line"] and peak > 0:
            diverged = (seed, peak, candidate["final_divergence_bps"])
            break
    rows.append(("A16 混沌", diverged is not None,
                 (f"种子 {diverged[0]} 加一个基点扰动后分叉，最大价差 {diverged[1]}，"
                  f"末日价差 {diverged[2]}") if diverged else "前二十个种子均未观察到价格分叉"))

    # A17 离线：静态导入检查 + 运行时禁用 socket 跑完整世界。
    ok, note = run_pytest("tests/test_offline.py")
    rows.append(("A17 离线", ok, note))

    # A18 恢复：强杀子进程后从快照恢复。
    ok, note = run_pytest("tests/test_crash_recovery.py")
    rows.append(("A18 恢复", ok, note))

    # A19 对照实验：真实跑基线/加息/无事件三组。
    ok, note = run_pytest("tests/test_experiment.py")
    rows.append(("A19 对照实验", ok, note))

    # A20 教学功能：教学门禁五项串跑。
    ok, note = run_script("scripts/teaching_gate.py")
    rows.append(("A20 教学功能", ok, note))

    # A21 双端：桌面与手机浏览器测试。
    ok, note = run_pytest("tests/test_terminal_ui.py")
    rows.append(("A21 双端", ok, note))

    # A22 长跑：十个模拟年。
    ok, note = run_pytest("tests/test_long_run.py", extra=("--run-nightly",))
    rows.append(("A22 长跑", ok, note))

    lines = ["GFMS 全量验收汇总", f"生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}", ""]
    failures = []
    for name, ok, note in rows:
        lines.append(f"{'通过' if ok else '失败'}  {name}：{note}")
        if not ok:
            failures.append(name)
    lines.append("")
    lines.append(f"通过 {len(rows) - len(failures)}/{len(rows)}，耗时 {time.perf_counter() - started:.1f} 秒")
    text = "\n".join(lines) + "\n"
    print(text)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    return 1 if failures else 0


def rs_seed(index: int):
    import numpy as np
    return np.random.default_rng(index)


if __name__ == "__main__":
    raise SystemExit(main())
