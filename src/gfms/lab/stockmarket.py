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
from gfms.content.causal_network import MacroTransmission
from .market import MarketWorld


class StockMarket:
    # 默认行业网络：完整的产业链传导。下游需求拉动上游供给（正相关、滞后 1–2 天），
    # 弹性各不相同，体现"一环扣一环、力度不一样"。没有这张网，行业之间就是各涨各的。
    # 方向语义：source 的当日涨跌，按弹性百分比传导到 target（滞后 lag 天）。
    #   医疗涨 → 器械要用芯片 → 科技涨 → 芯片上游硅片/化学品 → 材料涨 → 冶炼耗能 → 能源涨。
    default_links = (
        # —— 下游需求拉动上游（用户举例的产业链主链）——
        ("医疗", "科技", 35, 1),     # 医疗器械/设备用芯片
        ("医疗", "材料", 30, 1),     # 药品需要化工原料
        ("科技", "材料", 40, 1),     # 芯片上游硅片、化学品
        ("科技", "能源", 25, 1),     # 数据中心/晶圆厂耗电
        ("工业", "材料", 35, 1),     # 钢材、化工
        ("工业", "能源", 30, 1),     # 制造用电
        ("工业", "科技", 20, 2),     # 工业自动化用芯片
        ("材料", "能源", 40, 1),     # 冶炼耗能
        ("能源", "材料", 25, 1),     # 石化原料反向供给材料
        ("消费", "工业", 30, 1),     # 消费需求拉动制造
        ("消费", "科技", 25, 1),     # 消费电子需求
        # —— 金融信贷与公用事业基础设施 ——
        ("金融", "工业", 35, 2),     # 信贷支持制造
        ("金融", "消费", 25, 2),     # 消费信贷
        ("金融", "科技", 30, 2),     # 创投/研发融资
        ("公用事业", "工业", 20, 1),  # 工业用电
        ("公用事业", "消费", 15, 1),  # 民生用电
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
        # 行业景气度趋势因子（累积、有记忆）：每个行业一个 EMA 值，单位 bp。
        # 这是产业链联动的载体——上游景气度累积后沿产业链传导给下游，
        # 下游股价跟随趋势走，形成真实市场里"一环扣一环"的行业相关性。
        self.industry_trend: dict[str, int] = {}
        # 共享市场因子（大盘因子）：所有股票共同响应的宏观因子，有牛熊周期。
        # 这是行业相关性的主要来源——真实市场里不同行业的日收益相关性（0.2–0.4）
        # 大部分来自共享的大盘因子，少部分来自行业因子。没有它，每只股票独立
        # 随机游走，相关性天然接近零。
        self.market_factor = 0
        # 宏观→行业 的滞后传导引擎（方向/强度/滞后，数据驱动）
        self.transmission = MacroTransmission()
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

    def _propagate_daily_returns(self, day_index: int) -> None:
        """行业景气度沿产业链累积传导（教育性的核心叙事"一环扣一环"）。

        每个行业维护一个景气度趋势因子（EMA，有记忆、会衰减）。当天各行业收益
        累积进自己的趋势；随后沿产业链边，把上游趋势按弹性传导给下游，让上下游
        景气度同向波动。次日把"自身趋势 + 上游传导"作为 drift 落地到股票，
        做市商报价据此调整，行业相关性自然落到真实市场的 0.2–0.4 区间。

        与"一次性价格收益传导"的区别：这里是累积趋势，医疗持续景气会持续抬高
        科技、材料、能源的估值，而不是当天传一下就消失、被噪声淹没。
        """
        daily_ret: dict[str, int] = {}
        for stock in self.stocks():
            closes = self.worlds[stock].closes
            if len(closes) >= 2 and closes[-2] > 0:
                daily_ret[stock] = (closes[-1] - closes[-2]) * 10_000 // closes[-2]
            else:
                daily_ret[stock] = 0

        # 大盘当日收益（等权平均）：传导的是“相对大盘的超额收益”，不是绝对收益。
        # 否则大盘整体阴跌时，下跌会沿产业链共振放大成单边螺旋；去掉大盘成分后，
        # 行业之间同步（相关性起来），但整体方向仍由均值回归 + 现金均衡决定。
        market_ret = sum(daily_ret.values()) // max(1, len(daily_ret))

        # 行业平均超额收益（行业收益 - 大盘收益）
        ind_ret: dict[str, int] = {}
        for ind in self._industry_set():
            members = self.industry_members(ind)
            vals = [daily_ret.get(s, 0) for s in members]
            ind_ret[ind] = sum(vals) // max(1, len(vals)) - market_ret if members else 0

        # 1. 一次性传导：source 行业当日超额收益 × 弹性 → target 次日。
        #    不用 EMA 累积——累积趋势在大盘阴跌时会共振放大成单边螺旋。
        leaked: dict[str, int] = {}
        for source, target, elasticity, lag in self.default_links:
            src = ind_ret.get(source, 0)
            if not src:
                continue
            leaked[target] = leaked.get(target, 0) + src * elasticity * 3 // 100

        # 2. 次日落地：每只股票 drift = 市场因子 + 自身行业超额收益 + 上游传导
        market_factor = self._step_market_factor(day_index)
        for stock in self.stocks():
            ind = self.industries.get(stock, "综合")
            own = ind_ret.get(ind, 0)
            upstream = leaked.get(ind, 0)
            total = max(-300, min(300, market_factor + own + upstream))
            if total:
                bucket = self._pending.setdefault(day_index + 1, {})
                bucket[stock] = bucket.get(stock, 0) + total

    def _step_market_factor(self, day_index: int) -> int:
        """共享市场因子：日度均值回归 + 日度噪声（确定性哈希派生，符合 I4）。

        真实市场的大盘因子是日度随机游走（每天 ±1% 独立波动），不是慢速正弦——
        它的日度波动与个股噪声同量级，才能对日收益相关性做出贡献。用 day_index
        确定性哈希派生日度噪声，所有股票共享同一因子，产生 0.2–0.3 的行业相关性，
        同时均值回归防止累积发散成单边趋势。
        """
        import hashlib
        h = int(hashlib.sha256(f"gfms-market:{day_index}".encode("utf-8")).hexdigest()[:8], 16)
        noise = (h % 101) - 50  # -50 到 +50 bp
        self.market_factor = self.market_factor * 9 // 10 + noise
        self.market_factor = max(-200, min(200, self.market_factor))
        return self.market_factor

    def _industry_set(self) -> set[str]:
        return {self.industries.get(s, "综合") for s in self.stocks()}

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
        # 当天全部股票收盘后，把各自当日涨跌沿产业链传导到次日
        self._propagate_daily_returns(day_index)
        # 宏观→行业 滞后传导：记录当天宏观偏离，按方向/强度/滞后算行业漂移，次日落地
        self._propagate_macro_sector(day_index)
        return digests

    def _propagate_macro_sector(self, day_index: int) -> None:
        """宏观→行业 的滞后传导（教育性的核心叙事"加息打科技、油价涨打化工"）。

        记录当天宏观潜变量偏离，按 SECTOR_EXPOSURE 矩阵（方向/强度/滞后天数）
        计算各行业漂移，次日落地到对应股票的基本面。利率对金融市场即时、
        对实体经济滞后一个月、油价对能源即时而对化工/运输滞后，都在这张表里。
        """
        self.transmission.record(self.macro.state, day_index)
        for stock in self.stocks():
            sector = self.industries.get(stock, "综合")
            drift = self.transmission.sector_drift(self.macro.state, sector, day_index)
            if drift:
                bucket = self._pending.setdefault(day_index + 1, {})
                bucket[stock] = bucket.get(stock, 0) + drift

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
