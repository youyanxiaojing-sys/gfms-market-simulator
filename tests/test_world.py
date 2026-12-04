from gfms.core.ledger import Ledger
from gfms.lab.world import World


def test_world_conserves_every_unit() -> None:
    world = World(20261202)
    world.run(10)
    totals = world.ledger.unit_totals()
    assert totals["CNY"] == 0
    assert totals["SEC:GFX"] == 0
    world.ledger.assert_invariants()


def test_no_frozen_balances_survive_close() -> None:
    world = World(20261202)
    world.run(10)
    for agent in world.agents():
        assert world.ledger.balance(agent.cash_frozen) == 0
        assert world.ledger.balance(agent.sec_frozen) == 0


def test_all_trades_have_positive_integer_economics() -> None:
    world = World(20261202)
    world.run(5)
    assert world.trades
    for trade in world.trades:
        assert isinstance(trade.price, int) and trade.price > 0
        assert isinstance(trade.qty, int) and trade.qty > 0
        assert trade.buyer != trade.seller


def test_last_price_only_comes_from_trades() -> None:
    world = World(20261202)
    world.run(5)
    assert world.book.last_price() == world.trades[-1].price


def test_share_count_matches_issuance() -> None:
    world = World(20261202)
    world.run(5)
    total_positive = sum(
        world.ledger.balance(account.id)
        for account in world.ledger.accounts()
        if account.unit == "SEC:GFX" and world.ledger.balance(account.id) > 0
    )
    assert total_positive == 1_000_000


def test_ledger_rejects_direct_balance_rewrite() -> None:
    ledger = Ledger()
    # 账本没有公开的 set_balance 之类接口，余额只能通过过账改变。
    assert not hasattr(ledger, "set_balance")
    assert not hasattr(ledger, "balances")


def test_opening_auction_produces_trades_and_balances() -> None:
    from gfms.core import ruleset as rs
    from gfms.core.calendar import TradingCalendar
    from gfms.lab.market import MarketWorld
    from datetime import date

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(
        251, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=6, extra_lev=0, extra_alloc=0, opening_auction=True,
    )
    world.run_days(5)
    assert world.trades
    world.ledger.assert_invariants()
    assert world.currency_total() == 0


def test_limit_state_detects_sealed_band_edge() -> None:
    from gfms.core import ruleset as rs
    from gfms.core.calendar import TradingCalendar
    from gfms.lab.market import MarketWorld
    from datetime import date

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(
        261, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=2, agent_kinds=("noise", "noise"), extra_lev=0, extra_alloc=0,
    )
    low, high = rs.CN.price_band(10_000)
    world.book.apply_corporate_action_price(high)
    assert world.limit_state() == "limit_up"
    world.book.apply_corporate_action_price(low)
    assert world.limit_state() == "limit_down"
