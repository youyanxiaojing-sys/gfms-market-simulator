from gfms.core.earnings import make_report


def test_surprise_is_actual_minus_consensus() -> None:
    report = make_report(1, 200, 60, 15)
    assert report.actual_bps == 260
    assert report.consensus_bps == 215
    assert report.surprise_bps == 45
    assert "超预期" in report.headline()


def test_negative_surprise_headline() -> None:
    report = make_report(2, 200, -80, 10)
    assert report.surprise_bps == -90
    assert "不及预期" in report.headline()


def test_world_publishes_quarterly_earnings() -> None:
    from datetime import date

    from gfms.core import ruleset as rs
    from gfms.core.calendar import TradingCalendar
    from gfms.lab.market import MarketWorld

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026, 2027}))
    world = MarketWorld(
        81, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=2, agent_kinds=("noise", "noise"), extra_lev=0, extra_alloc=0,
    )
    world.run_days(70)
    assert world.earnings
    assert any("季度财报" in item.text for item in world.news)
