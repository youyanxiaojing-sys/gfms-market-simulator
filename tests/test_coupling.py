"""耦合验收：对每个输入做扰动，验证输出按预期方向变化，而不是“嘴上说连了”。"""
from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.market import MarketWorld
from gfms.server.app import Terminal


def test_policy_chain_moves_bond_gold_and_stock_price() -> None:
    terminal = Terminal(seed=20_261_202, crowd_size=400)
    terminal.multi.tick(terminal.days[0], 30)
    world = terminal.cn.worlds["AAA"]
    before_price = world.book.last_price()
    before_bond = world.bond.yield_bps
    before_gold = world.gold.price_cents
    result = terminal.admin_policy({"market": "CN", "action": "raise", "bps": 100})
    assert result["ok"] is True
    assert world.bond.yield_bps > before_bond
    assert world.gold.price_cents < before_gold
    assert world.book.last_price() is not None
    assert world.book.last_price() != before_price
    assert world.currency_total() == 0


def test_event_chain_hits_energy_harder_than_tech() -> None:
    terminal = Terminal(seed=20_261_202, crowd_size=400)
    terminal.multi.tick(terminal.days[0], 30)
    energy = terminal.cn.worlds["CCC"]  # 北岭能源
    tech = terminal.cn.worlds["AAA"]     # 星河芯片
    energy_fund_before = energy.agent("agent:001").fundamental
    tech_fund_before = tech.agent("agent:001").fundamental
    terminal.admin_inject({"market": "CN", "stock": "AAA", "prototype": "energy_spike",
                           "severity": "heavy", "scope": "market", "days": 3})
    energy_drop = energy_fund_before - energy.agent("agent:001").fundamental
    tech_drop = tech_fund_before - tech.agent("agent:001").fundamental
    assert energy_drop > tech_drop > 0, "能源股应比科技股挨得更重"


def test_carry_flow_amplifies_cross_market_transmission() -> None:
    from gfms.lab.multi import MultiMarket

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))

    def build(carry: int) -> int:
        world = MarketWorld(5, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                            agent_count=4, extra_lev=0, extra_alloc=0)
        multi = MultiMarket()
        multi.add("A", world)
        multi.add("B", world, {"A": 1_000})
        multi.carry_flow["A"] = carry
        multi._last_close["A"] = 10_000
        world.book.apply_corporate_action_price(10_100)
        multi._publish("A", world)
        return multi._pending["B"]

    assert build(0) == 10
    assert build(4_000_000_000) > build(0), "跨境资金越多，传导越强"


def test_money_is_conserved_after_console_actions() -> None:
    terminal = Terminal(seed=20_261_202, crowd_size=300)
    terminal.admin_policy({"market": "CN", "action": "raise", "bps": 25})
    terminal.admin_inject({"market": "CN", "stock": "AAA", "prototype": "supply_shock",
                           "severity": "light", "scope": "market", "days": 2})
    terminal.admin_capital({"market": "CN", "amount": 10_000_000})
    health = terminal.health()
    assert health["currency_total"] == 0
    assert health["securities_total"] == 0
