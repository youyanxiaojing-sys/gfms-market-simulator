"""多股票市场：同一市场里的多只股票共用一本账、同一笔现金。

每只股票有自己的订单簿、代理信念与公司行为，但代理的资金账户是共享的，
在 A 股冻结的资金会减少 B 股的可用资金，这是真实的组合约束。
"""

from __future__ import annotations

from datetime import date

from gfms.core.calendar import TradingCalendar
from gfms.core.graph import Edge, InfluenceGraph
from gfms.core.ledger import AccountType, Ledger
from gfms.core.macro import MacroBook
from gfms.core.ruleset import Ruleset
from .market import MarketWorld


class StockMarket:
    # 默认行业网络：能源先打材料，材料打工业，工业打消费，金融收紧打工业。
    # 没有这张网，行业之间就是各涨各的，联动无从谈起。
    default_links = (
        ("能源", "材料", 60, 1), ("能源", "公用事业", 70, 0),
        ("材料", "工业", 50, 1), ("工业", "消费", 30, 2),
        ("金融", "工业", 40, 1), ("科技", "消费", 35, 1),
        ("工业", "材料", 25, 2), ("消费", "科技", 20, 2),
    )

    def __init__(
        self,
        master_seed: int,
        *,
        ruleset: Ruleset,
        calendar: TradingCalendar,
        start_date: date,
        stocks: tuple[str, ...] = ("AAA", "BBB", "CCC"),
        agent_count: int = 10,
        cash_per_agent: int = 200_000_000,
        shares_per_stock: int = 100_000,
        exclude_from_auto: tuple[str, ...] = (),
        opening_auction: bool = False,
        industries: dict[str, str] | None = None,
        float_ratios: dict[str, int] | None = None,
        crowd_size: int = 0,
        crowd_activation_bps: int = 150,
    ) -> None:
        self.ledger = Ledger()
        self.cash_accounts: dict[str, int] = {}
        for index in range(agent_count):
            key = f"agent:{index:03d}"
            self.cash_accounts[key] = self.ledger.create_account(
                key, AccountType.ASSET, ruleset.currency, "可用资金"
            )
        # 统一注资一次，避免每只股票各注一次
        self._central = self.ledger.create_account("world:central", AccountType.EQUITY, ruleset.currency, "货币发行", True)
        for key in sorted(self.cash_accounts):
            self.ledger.post(
                "genesis:cash",
                [(self._central, -cash_per_agent), (self.cash_accounts[key], cash_per_agent)],
                sim_ms=0,
                cause="创世：初始资金",
                idempotency_key=f"genesis:cash:{key}",
            )

        self.macro = MacroBook()
        self.graph = InfluenceGraph()
        if industries:
            self.industries = dict(industries)
        else:
            from gfms.content.universe import INDUSTRY_OF
            self.industries = {stock: INDUSTRY_OF.get(stock, "综合") for stock in stocks}

        # 自由流通比例（百分比）。指数按自由流通市值加权，而不是等权。
        self.float_ratios = dict(float_ratios or {stock: 100 for stock in stocks})
        self.industry_edges: list[tuple[str, str, int, int]] = []  # 源行业, 目标行业, 弹性%, 滞后天数
        self.region_exposure: dict[str, dict[str, int]] = {}  # 区域 -> 股票 -> 暴露百分比
        self._pending: dict[int, dict[str, int]] = {}
        self.worlds: dict[str, MarketWorld] = {}
        for index, stock in enumerate(stocks):
            self.worlds[stock] = MarketWorld(
                master_seed + index,
                ruleset=ruleset,
                calendar=calendar,
                start_date=start_date,
                stock=stock,
                agent_count=agent_count,
                shares_per_agent=shares_per_stock,
                cash_per_agent=cash_per_agent,
                ledger=self.ledger,
                cash_accounts=self.cash_accounts,
                genesis_cash=False,
                company_events=True,
                opening_auction=opening_auction,
                exclude_from_auto=exclude_from_auto,
                macro=self.macro,
                crowd_size=crowd_size,
                crowd_activation_bps=crowd_activation_bps,
            )

        self._link_default_industries()

    def _link_default_industries(self) -> None:
        for source, target, elasticity, lag in self.default_links:
            for source_stock in self.industry_members(source):
                for target_stock in self.industry_members(target):
                    self.graph.add(Edge(source_stock, target_stock, 1, elasticity,
                                        lag_days=lag, max_abs_bps=150))
                    self.industry_edges.append((source, target, elasticity, lag))

    def stocks(self) -> tuple[str, ...]:
        return tuple(self.worlds)

    def link(self, source: str, target: str, elasticity_pct: int, lag_days: int = 1) -> None:
        self.graph.add(Edge(source, target, 1, elasticity_pct, lag_days=lag_days))

    def industry_members(self, industry: str) -> tuple[str, ...]:
        return tuple(stock for stock in self.stocks() if self.industries.get(stock) == industry)

    def _float_cap(self, world) -> int:
        shares = world.total_shares
        ratio = max(1, min(100, self.float_ratios.get(world.stock, 100)))
        return max(1, (world.closes[0] if world.closes else 10_000) * shares * ratio // 100)

    def industry_index(self, industry: str) -> list[int]:
        stocks = [stock for stock in self.industry_members(industry) if self.worlds[stock].closes]
        if not stocks:
            return []
        worlds = [self.worlds[stock] for stock in stocks]
        length = min(len(world.closes) for world in worlds)
        caps = [self._float_cap(world) for world in worlds]
        total_cap = sum(caps) or 1
        output = []
        for day in range(length):
            weight_sum = 0
            for world, cap in zip(worlds, caps):
                anchor = world.closes[0]
                weight_sum += 1_000 * world.closes[day] * cap // max(1, anchor)
            output.append(weight_sum // total_cap)
        return output

    def set_region_exposure(self, region: str, exposure: dict[str, int]) -> None:
        self.region_exposure[region] = dict(exposure)

    def inject_region_event(self, region: str, shock_bps: int, day_index: int) -> dict[str, int]:
        """区域冲击按各股票暴露度打折，晚一天落地，并继续沿关系图外溢。"""
        exposure = self.region_exposure.get(region, {stock: 100 for stock in self.stocks()})
        applied: dict[str, int] = {}
        for stock, pct in exposure.items():
            if stock not in self.worlds:
                continue
            amount = shock_bps * pct // 100
            bucket = self._pending.setdefault(day_index + 1, {})
            bucket[stock] = bucket.get(stock, 0) + amount
            applied[stock] = amount
        return applied

    def link_industry(self, source: str, target: str, elasticity_pct: int, lag_days: int = 1) -> None:
        self.industry_edges.append((source, target, elasticity_pct, lag_days))

    def inject_industry_shock(self, industry: str, shock_bps: int, day_index: int, elasticity_pct: int = 100) -> list[str]:
        touched: list[str] = []
        for stock in self.industry_members(industry):
            bucket = self._pending.setdefault(day_index + 1, {})
            amount = shock_bps * elasticity_pct // 100
            bucket[stock] = bucket.get(stock, 0) + amount
            touched.append(stock)
        # 行业间传导：银行受冲击会经由信贷影响制造业之类，逐跳衰减
        for source, target, elasticity, lag in self.industry_edges:
            if source != industry:
                continue
            amount = shock_bps * elasticity // 100
            if not amount:
                continue
            arrival = day_index + 1 + max(0, lag)
            bucket = self._pending.setdefault(arrival, {})
            for stock in self.industry_members(target):
                bucket[stock] = bucket.get(stock, 0) + amount
                touched.append(stock)
        return touched

    def inject_region_shock(self, region: str, shock_bps: int, day_index: int, max_hops: int = 3) -> list[tuple[int, str, int]]:
        """区域级冲击沿关系图多跳传播，用于港口停运一类事件。"""
        return self.graph.propagate_multi(region, shock_bps, day_index, max_hops=max_hops)

    def run_day(self, day: date) -> dict[str, str]:
        digests: dict[str, str] = {}
        day_index = self.worlds[self.stocks()[0]]._day_index
        for stock in self.stocks():
            world = self.worlds[stock]
            world.exogenous_drift_bps = self._pending.get(day_index, {}).pop(stock, 0)
            digests[stock] = world.run_day(day)
            shock = world.events.daily_drift_bps()
            if shock:
                # 大冲击沿关系图多跳外溢，小冲击只走一跳
                if abs(shock) >= 100 and self.graph.neighbors(stock):
                    scheduled = self.graph.propagate_multi(stock, shock // 2, day_index, max_hops=3)
                    for arrival, target, amount in scheduled:
                        bucket = self._pending.setdefault(arrival, {})
                        bucket[target] = bucket.get(target, 0) + amount
                else:
                    for edge in self.graph.neighbors(stock):
                        amount = shock * edge.elasticity_pct // 100
                        amount = max(-edge.max_abs_bps, min(edge.max_abs_bps, amount))
                        arrival = day_index + max(0, edge.lag_days)
                        bucket = self._pending.setdefault(arrival, {})
                        bucket[edge.target] = bucket.get(edge.target, 0) + amount
        return digests

    def run_days(self, count: int) -> list[dict[str, str]]:
        primary = self.worlds[self.stocks()[0]]
        return [self.run_day(day) for day in primary.trading_dates(count)]

    def index(self) -> list[int]:
        """自由流通市值加权指数，首日归一为 1000。"""
        worlds = [world for world in self.worlds.values() if world.closes]
        if not worlds:
            return []
        length = min(len(world.closes) for world in worlds)
        caps = [self._float_cap(world) for world in worlds]
        total_cap = sum(caps) or 1
        output = []
        for day in range(length):
            weight_sum = 0
            for world, cap in zip(worlds, caps):
                anchor = world.closes[0]
                weight_sum += 1_000 * world.closes[day] * cap // max(1, anchor)
            output.append(weight_sum // total_cap)
        return output

    def ledger_totals(self) -> dict[str, int]:
        return self.ledger.unit_totals()
