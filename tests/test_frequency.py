from collections import Counter
from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.market import MarketWorld


def test_daily_event_frequency_matches_taskbook_order_of_magnitude() -> None:
    """任务书 4.4：一级事件每天数十条，一二级合计占绝大多数。"""
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(41, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                        agent_count=8, extra_lev=0, extra_alloc=0)
    world.run_days(100)
    levels = Counter(world.events.prototypes[item["prototype"]].level for item in world.event_history)
    total = sum(levels.values())
    per_day = total / 100
    assert 10 <= per_day <= 300, per_day
    low_level_share = (levels[1] + levels[2]) / total
    assert low_level_share >= 0.85, low_level_share
