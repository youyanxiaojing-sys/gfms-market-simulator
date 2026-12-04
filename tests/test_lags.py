from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.events import EventInstance
from gfms.lab.market import MarketWorld


def world(seed: int = 801) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                       agent_count=4, extra_lev=0, extra_alloc=0)


def test_queued_channel_lands_on_lagged_day_only() -> None:
    w = world()
    w._day_index = 10
    w.queue_feedback("consumption", -20, 20)
    assert w._lagged == [(30, "consumption", -20)]


def test_deep_drawdown_schedules_quarterly_financing_channel() -> None:
    w = world()
    w.closes = [10_000] * 60 + [8_800]   # 六十日累计约 -12%
    w._day_index = 60
    w._schedule_feedback()
    channels = {channel for _day, channel, _amount in w._lagged}
    assert "financing" in channels
    day, _channel, amount = w._lagged[0]
    assert day == 120 and amount < 0


def test_energy_event_schedules_cost_channel_within_a_week() -> None:
    w = world()
    w.events.active.append(EventInstance(1, "energy_spike", 0, duration_days=6,
                                         effect_bps=-200, remaining_days=6))
    w._day_index = 3
    w._schedule_feedback()
    assert any(channel == "cost" and day == 8 for day, channel, _amount in w._lagged)


def test_lagged_effect_applies_and_is_logged_next_time() -> None:
    w = world()
    w._lagged = [(1, "financing", -15)]
    days = w.trading_dates(2)
    w.run_day(days[0])
    assert any(entry["source"] == "lagged:financing" for entry in w.causal_log) is False
    w.run_day(days[1])
    assert any(entry["source"] == "lagged:financing" for entry in w.causal_log)
