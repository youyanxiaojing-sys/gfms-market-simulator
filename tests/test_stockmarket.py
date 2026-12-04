from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.stockmarket import StockMarket


def make_market() -> StockMarket:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return StockMarket(
        91,
        ruleset=rs.CN,
        calendar=calendar,
        start_date=date(2026, 3, 2),
        stocks=("AAA", "BBB"),
        agent_count=3,
        shares_per_stock=10_000,
    )


def test_stocks_share_one_cash_pool() -> None:
    market = make_market()
    aaa = market.worlds["AAA"]
    bbb = market.worlds["BBB"]
    agent = "agent:000"
    assert aaa.agent(agent).cash_available == bbb.agent(agent).cash_available
    cash_before = market.ledger.balance(aaa.agent(agent).cash_available)
    ts = aaa.calendar.open_ms(date(2026, 3, 2)) + 1_000
    from gfms.core.matching import Side

    aaa.place_order(agent, Side.BUY, 100, price=10_000, client_order_id="a1", ts=ts)
    assert market.ledger.balance(aaa.agent(agent).cash_available) == cash_before - 1_000_000 - 500


def test_each_stock_has_its_own_book() -> None:
    market = make_market()
    market.run_days(3)
    for stock, world in market.worlds.items():
        assert world.book.last_price() is not None or not world.trades
        assert world.chain.entries
    assert market.index()[0] == 1_000


def test_shared_ledger_stays_balanced() -> None:
    market = make_market()
    market.run_days(5)
    for unit, total in market.ledger_totals().items():
        assert total == 0, unit
    market.ledger.assert_invariants()


def test_event_shock_crosses_between_stocks_with_lag() -> None:
    from gfms.core.events import EventInstance

    market = make_market()
    market.link("AAA", "BBB", 60, lag_days=1)
    aaa = market.worlds["AAA"]
    bbb = market.worlds["BBB"]

    aaa.events.active.append(
        EventInstance(1, "supply_shock", 0, duration_days=3, effect_bps=-400, remaining_days=3)
    )
    before = bbb.agent("agent:001").fundamental
    days = aaa.trading_dates(2)
    market.run_day(days[0])
    market.run_day(days[1])
    after = bbb.agent("agent:001").fundamental
    assert after < before


def test_region_shock_propagates_multi_hop_with_lag() -> None:
    market = make_market()
    market.link("port", "AAA", 100, lag_days=1)
    market.link("AAA", "BBB", 60, lag_days=1)
    scheduled = market.inject_region_shock("port", -300, day_index=0, max_hops=2)
    days = sorted({item[0] for item in scheduled})
    assert days[0] < days[-1]
    targets = {item[1] for item in scheduled}
    assert {"AAA", "BBB"} <= targets
    scheduled_direct = {item[1] for item in scheduled if item[0] == days[0]}
    assert "AAA" in scheduled_direct


def test_large_event_travels_through_supply_chain() -> None:
    from gfms.core.events import EventInstance
    from gfms.core import ruleset as rs
    from gfms.core.calendar import TradingCalendar

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    market = StockMarket(
        92, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        stocks=("AAA", "BBB", "CCC"), agent_count=3, shares_per_stock=10_000,
    )
    market.link("AAA", "BBB", 80, lag_days=1)
    market.link("BBB", "CCC", 60, lag_days=1)
    aaa = market.worlds["AAA"]
    bbb = market.worlds["BBB"]
    ccc = market.worlds["CCC"]
    aaa.events.active.append(
        EventInstance(1, "supply_shock", 0, duration_days=6, effect_bps=-500, remaining_days=6)
    )
    before = {key: market.worlds[key].agent("agent:001").fundamental for key in ("BBB", "CCC")}
    for day in aaa.trading_dates(4):
        market.run_day(day)
    assert bbb.agent("agent:001").fundamental < before["BBB"]
    assert ccc.agent("agent:001").fundamental < before["CCC"]


def test_industry_shock_only_hits_members() -> None:
    market = make_market()
    market.industries = {"AAA": "banking", "BBB": "energy"}
    touched = market.inject_industry_shock("banking", -300, day_index=0)
    assert touched == ["AAA"]
    assert market.industry_members("energy") == ("BBB",)
    market.run_day(date(2026, 3, 2))
    assert market._pending.get(0) is None


def test_industry_shock_crosses_industries_with_lag() -> None:
    market = make_market()
    market.industries = {"AAA": "banking", "BBB": "manufacturing"}
    market.link_industry("banking", "manufacturing", 50, lag_days=1)
    market.inject_industry_shock("banking", -400, day_index=0)
    # 制造业在行业冲击生效之后再晚一天收到折算后的冲击
    assert market._pending.get(1, {}).get("AAA") == -400
    assert market._pending.get(2, {}).get("BBB") == -200


def test_region_event_hits_stocks_by_exposure() -> None:
    market = make_market()
    market.set_region_exposure("port", {"AAA": 100, "BBB": 30})
    applied = market.inject_region_event("port", -400, day_index=0)
    assert applied["AAA"] == -400
    assert applied["BBB"] == -120
    assert market._pending[1]["AAA"] == -400
