"""打印指定种子的逐日摘要，供跨进程确定性检查使用。"""

from __future__ import annotations

import json
import sys
from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.market import MarketWorld


def main() -> None:
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    days = int(sys.argv[2]) if len(sys.argv) > 2 else 10
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                        agent_count=6, extra_lev=0, extra_alloc=0)
    print(json.dumps(world.run_days(days)))


if __name__ == "__main__":
    main()
