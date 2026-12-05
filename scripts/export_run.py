"""跑一段世界并导出 CSV 与可复现包。"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gfms.core import ruleset as rs  # noqa: E402
from gfms.core.calendar import TradingCalendar  # noqa: E402
from gfms.lab.export import export_trades, export_trades_parquet, write_package  # noqa: E402
from gfms.lab.market import MarketWorld  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=20_261_202)
    parser.add_argument("--days", type=int, default=250)
    parser.add_argument("--out", type=str, default="out")
    parser.add_argument("--format", choices=("csv", "parquet"), default="csv")
    args = parser.parse_args()

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    world = MarketWorld(args.seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2))
    world.run_days(args.days)

    out = Path(args.out)
    if args.format == "parquet":
        rows = export_trades_parquet(world, out / "trades.parquet")
    else:
        rows = export_trades(world, out / "trades.csv")
    package = write_package(world, out / "package.json")
    print(f"导出完成：{rows} 笔成交 -> {out / 'trades.csv'}")
    print(f"可复现包：{package}")
    print(f"末日价格：{(world.book.last_price() or 0) / 100:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
