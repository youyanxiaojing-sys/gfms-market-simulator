from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.market import MarketWorld


def make_world(seed: int = 271) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(
        seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=4, agent_kinds=("noise",) * 4, extra_lev=0, extra_alloc=0,
    )


def test_intraday_steps_match_full_day_digest() -> None:
    full = make_world()
    stepped = make_world()
    days = full.trading_dates(3)
    for day in days:
        full_digest = full.run_day(day)
        started = stepped._begin_day(day)
        windows = stepped.calendar.session_windows(day)
        stepped.advance_to(windows[0][1])   # 上午收盘
        stepped.advance_to(windows[-1][0])  # 下午开盘
        stepped_digest = stepped.advance_to(stepped._day_state["close_ms"])
        assert stepped_digest == full_digest
    assert stepped.chain.digests() == full.chain.digests()


def make_shared_ledger_multi() -> tuple:
    """三只 A 股共用一本账，加一个美股：复现终端结构。"""
    from gfms.lab.multi import MultiMarket
    from gfms.lab.stockmarket import StockMarket

    cn_calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    us_calendar = TradingCalendar("America/New_York", rs.US.sessions, frozenset(), frozenset({2026}))
    stock_market = StockMarket(
        20_261_202, ruleset=rs.CN, calendar=cn_calendar, start_date=date(2026, 3, 2),
        stocks=("AAA", "BBB", "CCC"), agent_count=6, opening_auction=True,
    )
    us = MarketWorld(
        20_261_212, ruleset=rs.US, calendar=us_calendar, start_date=date(2026, 3, 2),
        stock="USX", agent_count=6, opening_auction=True,
    )
    multi = MultiMarket()
    for stock, world in stock_market.worlds.items():
        multi.add(f"CN:{stock}", world)
    multi.add("US:USX", us)
    for key in multi.keys():
        multi.markets[key].linkages = {other: 2_000 for other in multi.keys() if other != key}
    return multi, multi.keys()


def test_shared_ledger_multi_market_session_advance_matches_full_day() -> None:
    """共享账本的多股票市场：分段推进的逐日摘要必须与整日推进一致。

    过账在共享账本里的交错顺序属于容器实现细节，不能进入单世界的摘要。
    """
    full, keys = make_shared_ledger_multi()
    stepped, _ = make_shared_ledger_multi()
    days = full.markets[keys[0]].market.trading_dates(4)
    for day in days:
        full.run_day(day)
        for boundary in ("morning", "afternoon", "close"):
            stepped.advance(boundary, day)
        for key in keys:
            assert stepped.markets[key].market.chain.digests() == full.markets[key].market.chain.digests(), key
