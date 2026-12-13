from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.events import EventInstance
from gfms.core.news import Disclosure, SourceType
from gfms.lab.market import MarketWorld
from gfms.lab.stockmarket import StockMarket


def build(cls=StockMarket, seed: int = 7) -> StockMarket:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return cls(seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
               stocks=("AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG", "HHH"),
               agent_count=4)


class NoLinkMarket(StockMarket):
    default_links = ()


def test_industry_network_propagates_energy_shock_to_materials() -> None:
    linked = build()
    plain = build(NoLinkMarket)
    assert linked.graph.neighbors("CCC"), "能源股应有出边"
    assert not plain.graph.neighbors("CCC"), "对照市场不应有边"
    for market in (linked, plain):
        market.worlds["CCC"].events.active.append(
            EventInstance(1, "supply_shock", 0, duration_days=5, effect_bps=-400, remaining_days=5))

    # 看整段走势里传导最强的时刻，而不是只看最后一天：
    # 冲击沿行业网络传过去要一天，之后又慢慢被均值回归吃掉，
    # 第五天末残差只剩 1 个基点，会被随机噪声盖住。
    worst = 0
    for day in linked.worlds["CCC"].trading_dates(5):
        linked.run_day(day)
        plain.run_day(day)
        linked_material = linked.worlds["GGG"].agent("agent:001").fundamental
        plain_material = plain.worlds["GGG"].agent("agent:001").fundamental
        worst = min(worst, linked_material - plain_material)
    assert worst < -20, f"能源冲击只把材料股拉低了 {worst} 个基点，行业网络没起作用"


def test_industry_shock_arrives_with_lag_not_same_day() -> None:
    market = build()
    market.worlds["CCC"].events.active.append(
        EventInstance(1, "supply_shock", 0, duration_days=5, effect_bps=-400, remaining_days=5))
    day = market.worlds["CCC"].trading_dates(3)[0]
    market.run_day(day)
    # 第一天冲击只进入延迟队列，材料股当天不直接受外部漂移
    assert market.worlds["GGG"].exogenous_drift_bps == 0
    assert 1 in market._pending, "应排入次日到达"


def test_news_tone_shifts_crowd_side_bias() -> None:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(31, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                        agent_count=4, extra_lev=0, extra_alloc=0, crowd_size=50)
    world.news.append(Disclosure(1, 0, SourceType.WIRE, 8_000, "利好", 200))
    assert world.news_tone() > 0
    world.news.append(Disclosure(2, 0, SourceType.WIRE, 8_000, "利空", -400))
    assert world.news_tone() < 0 or world.news_tone() == 0
