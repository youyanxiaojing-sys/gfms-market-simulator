from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.market import MarketWorld
from gfms.lab.multi import MultiMarket


def make_world(seed: int) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(
        seed,
        ruleset=rs.CN,
        calendar=calendar,
        start_date=date(2026, 3, 2),
        agent_count=4,
        agent_kinds=("noise", "noise", "noise", "noise"),
        extra_lev=0,
    )


class FakeBook:
    def last_price(self) -> int:
        return 9_000


class FakeMarket:
    book = FakeBook()


def test_linkage_converts_foreign_return_into_pending_drift() -> None:
    multi = MultiMarket()
    multi.add("A", FakeMarket())  # type: ignore[arg-type]
    multi.add("B", make_world(1), {"A": 5_000})
    multi._last_close["A"] = 10_000
    multi._publish("A", multi.markets["A"].market)
    # A 跌 10%，传导系数 50%，B 的待用漂移应为 -500 个基点
    assert multi._pending["B"] == -500


def test_exogenous_drift_moves_fundamentals() -> None:
    control = make_world(7)
    control.run_day(date(2026, 3, 2))

    shocked = make_world(7)
    shocked.exogenous_drift_bps = -500
    shocked.run_day(date(2026, 3, 2))

    assert shocked.agent("agent:001").fundamental < control.agent("agent:001").fundamental


def test_zero_linkage_leaves_other_market_untouched() -> None:
    multi = MultiMarket()
    multi.add("A", FakeMarket())  # type: ignore[arg-type]
    multi.add("B", make_world(2), {})
    multi._last_close["A"] = 10_000
    multi._publish("A", multi.markets["A"].market)
    assert multi._pending["B"] == 0


def test_linkage_changes_downstream_market_state() -> None:
    def run(linkage: int) -> list[str]:
        multi = MultiMarket()
        multi.add("A", make_world(11))
        multi.add("B", make_world(12), {"A": linkage})
        for day in multi.markets["A"].market.trading_dates(6):
            multi.run_day(day)
        return multi.markets["B"].market.chain.digests()

    assert run(5_000) != run(0)
    assert run(5_000) == run(5_000)


def test_markets_run_in_closing_time_order() -> None:
    from gfms.core import ruleset as rs_mod

    def build(ruleset, tz: str, seed: int) -> MarketWorld:
        calendar = TradingCalendar(tz, ruleset.sessions, frozenset(), frozenset({2026}))
        return MarketWorld(
            seed, ruleset=ruleset, calendar=calendar, start_date=date(2026, 3, 2),
            agent_count=3, agent_kinds=("noise", "noise", "noise"), extra_lev=0,
        )

    multi = MultiMarket()
    multi.add("CN", build(rs_mod.CN, "Asia/Shanghai", 1))
    multi.add("EU", build(rs_mod.EU, "Europe/London", 2))
    multi.add("US", build(rs_mod.US, "America/New_York", 3))
    assert multi.ordered_keys(date(2026, 3, 2)) == ("CN", "EU", "US")


def test_cross_market_currency_conversion_balances_both_ledgers() -> None:
    multi = MultiMarket()
    cn = make_world(1)
    us_calendar = TradingCalendar("America/New_York", rs.US.sessions, frozenset(), frozenset({2026}))
    us = MarketWorld(2, ruleset=rs.US, calendar=us_calendar, start_date=date(2026, 3, 2),
                     agent_count=4, agent_kinds=("noise",) * 4, extra_lev=0, extra_alloc=0)
    multi.add("CN", cn)
    multi.add("US", us)
    multi.fx.set_rate("CNY", "USD", 138_889)

    before_cn = cn.ledger.balance(cn.agent("agent:001").cash_available)
    before_us = us.ledger.balance(us.agent("agent:001").cash_available)
    received = multi.convert("CN", "US", "agent:001", "agent:001", 72_000, 50, 1_000, "fxw")
    assert received > 0
    assert cn.ledger.balance(cn.agent("agent:001").cash_available) == before_cn - 72_000
    assert us.ledger.balance(us.agent("agent:001").cash_available) == before_us + received
    assert cn.currency_total() == 0 and us.currency_total() == 0
    cn.ledger.assert_invariants()
    us.ledger.assert_invariants()


def test_higher_foreign_rate_strengthens_foreign_currency() -> None:
    def build(key: str, seed: int) -> MarketWorld:
        tz = "Asia/Shanghai" if key == "CN" else "America/New_York"
        ruleset = rs.CN if key == "CN" else rs.US
        calendar = TradingCalendar(tz, ruleset.sessions, frozenset(), frozenset({2026}))
        return MarketWorld(
            seed, ruleset=ruleset, calendar=calendar, start_date=date(2026, 3, 2),
            agent_count=3, agent_kinds=("noise",) * 3, extra_lev=0, extra_alloc=0,
        )

    multi = MultiMarket()
    multi.add("CN", build("CN", 1))
    multi.add("US", build("US", 2))
    multi.fx.set_rate("CNY", "USD", 138_889)
    multi.markets["CN"].market.macro.state.policy_rate_bps = 100
    multi.markets["US"].market.macro.state.policy_rate_bps = 900
    before = multi.fx.rate("CNY", "USD")
    multi._advance_fx()
    assert multi.fx.rate("CNY", "USD") < before


def test_composite_index_is_normalized_and_deterministic() -> None:
    multi = MultiMarket()
    multi.add("A", make_world(1))
    multi.add("B", make_world(2))
    for day in multi.markets["A"].market.trading_dates(5):
        multi.run_day(day)
    first = multi.composite_index()
    second = multi.composite_index()
    assert first == second
    assert first[0] == 1_000


def test_multi_market_session_advance_matches_full_day() -> None:
    def build(seed: int) -> MarketWorld:
        cal = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
        return MarketWorld(seed, ruleset=rs.CN, calendar=cal, start_date=date(2026, 3, 2),
                           agent_count=3, agent_kinds=("noise",) * 3, extra_lev=0, extra_alloc=0)

    stepped = MultiMarket(); full = MultiMarket()
    stepped.add("A", build(1))
    full.add("A", build(1))

    day = stepped.markets["A"].market.trading_dates(1)[0]
    for boundary in ("morning", "afternoon", "close"):
        stepped.advance(boundary, day)
    full.run_day(day)

    assert stepped.markets["A"].market.chain.digests() == full.markets["A"].market.chain.digests()


def test_cross_market_shock_reaches_other_market_next_day() -> None:
    from gfms.core.events import EventInstance

    def run(linkage: int) -> int:
        multi = MultiMarket()
        cn = make_world(1)
        us_calendar = TradingCalendar("America/New_York", rs.US.sessions, frozenset(), frozenset({2026}))
        us = MarketWorld(2, ruleset=rs.US, calendar=us_calendar, start_date=date(2026, 3, 2),
                         agent_count=4, agent_kinds=("noise",) * 4, extra_lev=0, extra_alloc=0)
        multi.add("CN", cn)
        multi.add("US", us, {"CN": linkage})
        days = cn.trading_dates(4)
        cn.book.apply_corporate_action_price(10_000)
        multi.run_day(days[0])
        multi.run_day(days[1])
        cn.book.apply_corporate_action_price(9_000)  # 模拟亚洲市场下跌 10%
        multi.run_day(days[2])
        before = us.agent("agent:001").fundamental
        multi.run_day(days[3])
        return us.agent("agent:001").fundamental - before

    assert run(5_000) < run(0)
