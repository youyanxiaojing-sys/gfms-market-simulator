from dataclasses import replace
from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.market import MarketWorld


def test_closing_auction_runs_and_can_produce_trades() -> None:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(77, ruleset=replace(rs.CN, closing_auction=True), calendar=calendar,
                        start_date=date(2026, 3, 2),
                        agent_count=6, extra_lev=0, extra_alloc=0)
    assert world.ruleset.closing_auction is True
    world.run_days(10)
    assert world.currency_total() == 0
    assert world.security_total() == 0
    # 十个交易日里至少出现一次收盘竞价成交
    assert world.closing_auction_trades > 0
