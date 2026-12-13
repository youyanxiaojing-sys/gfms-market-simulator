from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.market import MarketWorld


def make(seed: int, size: int = 800) -> MarketWorld:
    cal = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(seed, ruleset=rs.CN, calendar=cal, start_date=date(2026, 3, 2),
                       agent_count=4, extra_lev=0, extra_alloc=0,
                       crowd_size=size, crowd_activation_bps=300)


def test_crowd_orders_appear_and_books_stay_balanced() -> None:
    world = make(11)
    for day in world.trading_dates(5):
        world.run_day(day)
    assert world.trades, "散户群体应该产生成交"
    assert world.currency_total() == 0
    assert world.security_total() == 0


def test_crowd_is_deterministic() -> None:
    first = make(12).run_days(4)
    second = make(12).run_days(4)
    assert first == second


def test_zero_crowd_means_no_crowd_accounts() -> None:
    world = make(13, size=0)
    assert world._crowd_keys == ()
    assert not any(key.startswith("crowd:") for key in world.agent_keys())


def test_crowd_accounts_are_created_per_individual_lazily() -> None:
    world = make(31, size=800)
    world.run_days(120)
    crowd_accounts = [key for key in world.agent_keys() if key.startswith("crowd:")]
    assert len(crowd_accounts) > 40, "被激活的个体应有自己的账户"
    # 账户上限跟随散户总数（800 人 → 最多 800 个独立账户），不再是固定 200。
    assert len(crowd_accounts) <= 800
    assert world.currency_total() == 0
