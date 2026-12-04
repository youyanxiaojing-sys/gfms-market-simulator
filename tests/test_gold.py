from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.gold import GoldModel
from gfms.lab.market import MarketWorld


def make_world(seed: int = 501) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                       agent_count=4, agent_kinds=("noise",) * 4, extra_lev=0, extra_alloc=0)


def test_a12_expected_hike_with_haven_seeking_lifts_gold() -> None:
    """加息已被充分预期、同期避险需求上升：黄金仍可以上涨（任务书 4.5 / A12）。"""
    model = GoldModel(expected_rate_bps=400)
    before = model.price_cents
    model.advance(policy_rate_bps=400, inflation_bps=250, risk=150)
    assert model.price_cents > before
    explanation = model.explain()
    channels = {item["channel"] for item in explanation["factors"]}
    assert channels == {"实际利率", "预期差", "避险需求"}
    assert "避险需求" in explanation["text"]


def test_a12_unexpected_hike_without_haven_presses_gold() -> None:
    """超出预期的加息、没有避险需求：黄金下跌。两条路径方向相反，且都能被解释。"""
    model = GoldModel(expected_rate_bps=300)
    before = model.price_cents
    model.advance(policy_rate_bps=400, inflation_bps=200, risk=40)
    assert model.price_cents < before
    rates = {item["channel"]: int(item["bps"]) for item in model.explain()["factors"]}
    assert rates["预期差"] < 0
    assert rates["避险需求"] == 0


def test_gold_is_model_price_and_price_positive() -> None:
    model = GoldModel()
    assert model.is_model_price() is True
    for _ in range(200):
        model.advance(300, 200, 100)
        assert model.price_cents > 0


def test_allocator_trades_gold_and_books_stay_balanced() -> None:
    world = make_world()
    days = world.trading_dates(6)
    for day in days:
        world.run_day(day)
    gold_units = {account.unit for account in world.ledger.accounts() if account.unit.startswith("GOLD:")}
    assert gold_units
    for unit in gold_units:
        assert sum(world.ledger.balance(account.id) for account in world.ledger.accounts()
                   if account.unit == unit) == 0
    assert world.currency_total() == 0


def test_snapshot_carries_gold_price() -> None:
    world = make_world()
    day = world.trading_dates(1)[0]
    world.run_day(day)
    assert world.snapshot(day)["gold_price"] == world.gold.price_cents
    assert world.gold.price_cents > 0
