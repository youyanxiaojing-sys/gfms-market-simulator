"""最小管理员命令行：查看状态、推进时间、检查不变量。"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gfms.core import ruleset as rs  # noqa: E402
from gfms.core.calendar import TradingCalendar  # noqa: E402
from gfms.lab.market import MarketWorld  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def build(seed: int) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2), agent_count=8)


def main() -> int:
    parser = argparse.ArgumentParser(description="GFMS 管理员命令行")
    parser.add_argument("--seed", type=int, default=20_261_202)
    parser.add_argument("--days", type=int, default=5, help="推进的交易日数量")
    args = parser.parse_args()

    world = build(args.seed)
    print(f"规则集 {world.ruleset.key} / {world.ruleset.name}  种子 {world.seed}")
    for day in world.trading_dates(args.days):
        world.run_day(day)
        last = world.book.last_price() or 0
        print(f"{day.isoformat()} 收盘 {last / 100:.2f} 元  累计成交 {len(world.trades)} 笔")

    world.ledger.assert_invariants()
    print("账本自检：通过")
    print(f"人民币总额 {world.currency_total()}  证券总额 {world.security_total()}")
    print(f"费用与税累计 {world.fee_balance() / 100:.2f} 元")
    print(f"摘要链头 {world.chain.head[:24]}…")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
