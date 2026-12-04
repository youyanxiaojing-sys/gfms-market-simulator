"""临时基准：四市场 × 每市场 8 股 × 若干代理，测每分钟模拟交易日。用完删除。"""
import time
from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.multi import MultiMarket
from gfms.lab.stockmarket import StockMarket

MARKETS = {
    "CN": (rs.CN, "Asia/Shanghai", ("AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG", "HHH")),
    "US": (rs.US, "America/New_York", ("USA", "USB", "USC", "USD", "USE", "USF", "USG")),
    "JP": (rs.JP, "Asia/Tokyo", ("JPA", "JPB", "JPC", "JPD", "JPE", "JPF", "JPG")),
    "EU": (rs.EU, "Europe/London", ("EUA", "EUB", "EUC", "EUD", "EUE", "EUF", "EUG", "EUH")),
}


def build(agent_count: int) -> MultiMarket:
    multi = MultiMarket()
    for key, (rules, tz, stocks) in MARKETS.items():
        calendar = TradingCalendar(tz, rules.sessions, frozenset(), frozenset({2026}))
        market = StockMarket(1_000 + hash(key) % 100, ruleset=rules, calendar=calendar,
                             start_date=date(2026, 3, 2), stocks=stocks, agent_count=agent_count)
        for stock, world in market.worlds.items():
            multi.add(f"{key}:{stock}", world)
    return multi


def main() -> None:
    for agent_count in (8, 60):
        multi = build(agent_count)
        days = multi.markets[multi.keys()[0]].market.trading_dates(10)
        started = time.perf_counter()
        for day in days:
            multi.run_day(day)
        elapsed = time.perf_counter() - started
        daily = 60.0 * len(days) / elapsed
        print(f"agent_count={agent_count} worlds={len(multi.keys())} "
              f"10天={elapsed:.2f}s 每分钟={daily:.1f}模拟日")


if __name__ == "__main__":
    main()
