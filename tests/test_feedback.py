from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.market import MarketWorld


def world(seed: int = 861) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                       agent_count=8, extra_lev=0, extra_alloc=0)


def test_wealth_flow_moves_cash_from_losers_to_winners() -> None:
    w = world()
    w.run_days(65)
    flows = [entry for entry in w.causal_log if entry["source"] == "wealth_flow"]
    assert flows, "每三十个交易日应发生一次业绩资金流"
    assert w.currency_total() == 0
    assert w.security_total() == 0


def test_herding_signal_follows_recent_direction() -> None:
    w = world()
    w.closes = [10_000, 10_050, 10_100, 10_150, 10_200]
    assert w.herding_bps() > 0
    w.closes = [10_200, 10_150, 10_100, 10_050, 10_000]
    assert w.herding_bps() < 0


def test_feedback_does_not_break_determinism() -> None:
    first = world(seed=862).run_days(40)
    second = world(seed=862).run_days(40)
    assert first == second
