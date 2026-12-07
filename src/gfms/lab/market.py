"""阶段一市场世界：规则集 + 交易日历 + 费用税 + T+1。

它是阶段零 `World` 的升级路线：同一条链路（信念 -> 冻结 -> 订单 -> 撮合 -> 结算 -> 摘要），
但价格要过规则集校验，成交要过费用与税，买入的证券按制度进入 T+1 待交收账户。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date

from gfms.core.bonds import BondModel
from gfms.content.prototypes import SUPPLEMENTARY_PROTOTYPES
from gfms.core.gold import GoldModel
from gfms.core.macro import MacroBook, clamp
from gfms.core.calendar import SessionSpec, TradingCalendar
from gfms.core.clock import Clock
from gfms.core.digest import DigestChain, encode_canonical, state_digest
from gfms.core.earnings import make_report
from gfms.core.errors import GFMSError
from gfms.core.events import EventPrototype, EventWorld
from gfms.core.graph import Edge, InfluenceGraph
from gfms.core.news import Disclosure, SourceType, default_source, disclose
from gfms.core.ledger import AccountType, Ledger
from gfms.core.matching import (
    Accepted,
    Cancelled,
    OrderBook,
    OrderRequest,
    RejectReason,
    Rejected,
    Side,
    Trade,
)
from gfms.core.rng import StreamRegistry
from gfms.core.ruleset import Ruleset
from gfms.core.sfc import SfcEconomy
from gfms.core.scheduler import Phase, Scheduler

FUNDAMENTAL_INITIAL = 10_000
PLAYER = "agent:000"

EVENT_PROTOTYPES = (
    EventPrototype("supply_shock", "supply", 2, 400,
                   duration_days=(2, 5), effect_bps=(-120, -30), conflicts=("supply",),
                   text_key="supply_shock"),
    EventPrototype("demand_boom", "demand", 2, 300,
                   duration_days=(2, 4), effect_bps=(30, 100), conflicts=("demand",),
                   text_key="demand_boom"),
    EventPrototype("policy_tightening", "policy", 3, 150,
                   duration_days=(3, 7), effect_bps=(-200, -60), conflicts=("policy",),
                   text_key="policy_tightening"),
    EventPrototype("energy_spike", "supply", 2, 260,
                   seasonal=(140, 130, 110, 100, 90, 80, 80, 90, 100, 110, 130, 140),
                   duration_days=(2, 6), effect_bps=(-150, -40), conflicts=("energy",),
                   text_key="energy_spike"),
    EventPrototype("demand_slump", "demand", 2, 220,
                   duration_days=(3, 8), effect_bps=(-180, -50), conflicts=("demand",),
                   text_key="demand_slump"),
    EventPrototype("tech_breakthrough", "supply", 2, 120,
                   duration_days=(5, 12), effect_bps=(40, 140), conflicts=("tech",),
                   text_key="tech_breakthrough"),
    EventPrototype("regulatory_probe", "policy", 3, 90,
                   duration_days=(4, 10), effect_bps=(-160, -40), conflicts=("policy",),
                   text_key="regulatory_probe"),
    EventPrototype("labor_strike", "supply", 2, 140,
                   duration_days=(1, 4), effect_bps=(-120, -30), conflicts=("labor",),
                   text_key="labor_strike"),
    EventPrototype("export_boom", "demand", 2, 150,
                   duration_days=(4, 10), effect_bps=(50, 160), conflicts=("demand",),
                   text_key="export_boom"),
    EventPrototype("commodity_crash", "supply", 2, 180,
                   duration_days=(2, 6), effect_bps=(30, 120), conflicts=("energy",),
                   text_key="commodity_crash"),
)

MICRO_PROTOTYPES = (
    EventPrototype("supply_noise", "supply", 1, 1_500,
                   duration_days=(1, 2), effect_bps=(-12, -4), conflicts=(),
                   text_key="supply_noise"),
    EventPrototype("demand_blip", "demand", 1, 1_200,
                   duration_days=(1, 2), effect_bps=(4, 12), conflicts=(),
                   text_key="demand_blip"),
)

EXTRA_PROTOTYPES = (
    EventPrototype("grid_outage", "supply", 2, 60,
                   duration_days=(1, 3), effect_bps=(-90, -20), conflicts=("energy",),
                   text_key="grid_outage"),
    EventPrototype("subsidy_program", "policy", 3, 45,
                   duration_days=(10, 25), effect_bps=(40, 120), conflicts=("policy",),
                   text_key="subsidy_program"),
    EventPrototype("currency_stress", "policy", 3, 40,
                   duration_days=(3, 9), effect_bps=(-180, -60), conflicts=("currency",),
                   text_key="currency_stress"),
    EventPrototype("lawsuit", "company", 2, 50,
                   duration_days=(6, 18), effect_bps=(-160, -40), conflicts=("legal",),
                   text_key="lawsuit", scope="company"),
    EventPrototype("merger_talks", "company", 2, 35,
                   duration_days=(5, 15), effect_bps=(50, 150), conflicts=("deal",),
                   text_key="merger_talks", scope="company"),
)

REGION_PROTOTYPES = (
    EventPrototype("port_closure", "region", 3, 100,
                   duration_days=(3, 10), effect_bps=(-300, -100), conflicts=("port",),
                   text_key="port_closure", scope="region"),
    EventPrototype("regional_flood", "region", 3, 60,
                   seasonal=(30, 30, 60, 100, 140, 180, 200, 180, 120, 60, 40, 30),
                   duration_days=(3, 8), effect_bps=(-250, -80), conflicts=("weather",),
                   text_key="regional_flood", scope="region"),
)

INDUSTRY_PROTOTYPES = (
    EventPrototype("sector_boom", "industry", 2, 90,
                   duration_days=(5, 12), effect_bps=(60, 180), conflicts=("sector",),
                   text_key="sector_boom", scope="industry"),
    EventPrototype("sector_crackdown", "industry", 3, 70,
                   duration_days=(4, 12), effect_bps=(-220, -70), conflicts=("sector",),
                   text_key="sector_crackdown", scope="industry"),
)

STYLES = ("momentum", "contrarian", "value", "herd", "noise", "panic", "confident")

COMPANY_PROTOTYPES = (
    EventPrototype("factory_fire", "company", 2, 120,
                   duration_days=(5, 15), effect_bps=(-250, -80), conflicts=("plant",),
                   text_key="factory_fire", scope="company"),
    EventPrototype("product_recall", "company", 2, 90,
                   duration_days=(4, 10), effect_bps=(-200, -60), conflicts=("recall",),
                   text_key="product_recall", scope="company"),
    EventPrototype("plant_expansion", "company", 2, 70,
                   duration_days=(8, 20), effect_bps=(60, 180), conflicts=("plant",),
                   text_key="plant_expansion", scope="company"),
)


@dataclass(slots=True)
class MarketAgent:
    key: str
    kind: str
    cash_available: int
    cash_frozen: int
    sec_available: int
    sec_frozen: int
    sec_pending: int
    fundamental: int
    initial_shares: int = 0
    loan: int = 0
    short: int = 0
    bond: int = 0
    gold: int = 0
    attention: int = 3
    style: str = "noise"


@dataclass(slots=True)
class FrozenOrder:
    order_id: int
    agent: str
    side: Side
    remaining_qty: int
    cash_frozen: int
    filled_amount: int = 0
    fee_paid: int = 0


class MarketWorld:
    """一个市场、一只股票，按给定规则集与日历运行。"""

    def __init__(
        self,
        master_seed: int,
        *,
        ruleset: Ruleset,
        calendar: TradingCalendar,
        start_date: date,
        stock: str = "GFX",
        agent_count: int = 12,
        shares_per_agent: int = 20_000,
        cash_per_agent: int = 200_000_000,
        total_shares: int = 1_000_000,
        exclude_from_auto: tuple[str, ...] = (),
        agent_kinds: tuple[str, ...] | None = None,
        kinds_pool: tuple[str, ...] | None = None,
        extra_lev: int = 2,
        extra_alloc: int = 1,
        ledger=None,
        cash_accounts: dict[str, int] | None = None,
        genesis_cash: bool = True,
        disabled_prototypes: tuple[str, ...] = (),
        company_events: bool = False,
        opening_auction: bool = False,
        macro=None,
        crowd_size: int = 0,
        crowd_activation_bps: int = 150,
    ) -> None:
        self.seed = int(master_seed)
        self.ruleset = ruleset
        self.calendar = calendar
        self.start_date = start_date
        self.stock = stock
        self.total_shares = int(total_shares)
        self.clock = Clock(0)
        self.rng = StreamRegistry(self.seed)
        self.ledger = ledger if ledger is not None else Ledger()
        # 本世界的过账链：共享账本里各世界交错过账，全局哈希链的顺序属于容器细节，
        # 不能进入单世界摘要，否则分段推进与整日推进的摘要会假分叉。
        self._posting_head = "0" * 64
        self._last_posting_txn_id = 0
        # 本世界自己的过账累计。共享现金账户的实时余额里混着别的世界当天尚未走完的过账，
        # 分段推进时取证时刻不同会得到不同余额，因此摘要只认本世界的过账净额。
        self._own_balances: dict[int, int] = {}
        self.book = OrderBook()
        self.scheduler = Scheduler()
        self.chain = DigestChain()
        self.disabled_prototypes = frozenset(disabled_prototypes)
        self.opening_auction = opening_auction
        self._day_state: dict | None = None
        # 管理端可调旋钮：风险偏移、维持保证金加成、事件频率、做市商价差
        self.risk_bias = 0
        self.maintenance_bonus = 0
        self.event_rate_pct = 100
        self.mm_spread_pct = 100
        self.events = EventWorld()
        self.graph = InfluenceGraph()
        self.graph.add(Edge("event", "market", 1, 100, lag_days=1, max_abs_bps=200))
        prototypes = (
            EVENT_PROTOTYPES
            + MICRO_PROTOTYPES
            + EXTRA_PROTOTYPES
            + REGION_PROTOTYPES
            + INDUSTRY_PROTOTYPES
            + (COMPANY_PROTOTYPES if company_events else ())
            + SUPPLEMENTARY_PROTOTYPES
        )
        for prototype in prototypes:
            self.events.register(prototype)
        self.news: list[Disclosure] = []
        self._disclosed_today: set[str] = set()
        self.causal_log: list[dict] = []
        self.event_history: list[dict] = []
        self.rumor_sentiment_bps = 0
        self._hawkes = 0.0
        self.player_dividends = 0
        self.trades: list[Trade] = []
        self.closes: list[int] = []
        self._secular_bps = int(self.rng.ephemeral('genesis', 'secular', stock).integers(-40, 41))
        self._secular_level = 10_000
        self.risk = 30  # 潜在风险偏好，整数，按日自回归进化
        self._frozen: dict[int, FrozenOrder] = {}
        self._frozen_by_client: dict[str, int] = {}
        self._agents: dict[str, MarketAgent] = {}
        self.crowd_size = int(crowd_size)
        self.crowd_account_cap = 200  # 独立账户上限，超过后复用，兼顾真实感与性能
        self.crowd_activation_bps = int(crowd_activation_bps)
        self._crowd_keys: tuple[str, ...] = tuple(
            f"crowd:{index:03d}" for index in range(min(40, self.crowd_size))
        )
        self._exclude_from_auto = frozenset(exclude_from_auto)
        self._day_index = 0
        self.halted = False
        self._last_return_bps = 0
        self.exogenous_drift_bps = 0
        self.bond = BondModel()
        self.gold = GoldModel()
        self.sfc = SfcEconomy()
        self.sfc.initialise()
        self.macro = macro if macro is not None else MacroBook()
        self.earnings: list = []
        self._last_actual_bps = 300
        self._earnings_drift_bps = 0
        self.delisted = False
        self._sub_price_days = 0
        self.intervention_count = 0  # 管理员强制注入的次数，进入实验元数据
        self.vol_memory_bps = 0  # 波动记忆，慢衰减，形成波动聚集
        self.vol_fast_bps = 0    # 近期波动（快）
        self.vol_slow_bps = 0    # 长期波动（慢），用来算相对波动倍数
        # 复权事件：(日序号, 拆股倍数)。后复权乘历史，前复权除未来。
        self.adjust_events: list[tuple[int, int]] = []
        # 多尺度反馈：金融冲击经过不同滞后才进入实体经济（任务书 5.5 / A14）。
        self._lagged: list[tuple[int, str, int]] = []
        # 冰山单父单状态：父键 -> 剩余总量、每份露出量、方向、价格、已发份数
        self._icebergs: dict[str, dict] = {}
        self._rate_shock_seq = 0
        self._frozen_client: dict[int, str] = {}
        self.breaker_active = False
        self.breaker_count = 0
        self.closing_auction_trades = 0

        sec_unit = f"SEC:{stock}"
        self._issuer = self.ledger.create_account("issuer", AccountType.EQUITY, sec_unit, "发行在外股份", True)
        self._treasury = self.ledger.create_account("treasury", AccountType.ASSET, sec_unit, "未发行库存股", True)
        self._central = self.ledger.create_account("world:central", AccountType.EQUITY, ruleset.currency, "货币发行", True)
        self._fees = self.ledger.create_account("exchange:fees", AccountType.ASSET, ruleset.currency, "费用与税")
        self._fx_clear = self.ledger.create_account(
            "world:fx_clearing", AccountType.CLEARING, ruleset.currency, "跨市场换汇清算", True
        )
        self._bond_unit = f"BOND:{stock}"
        self._bond_issuer = self.ledger.create_account(
            "issuer:bond", AccountType.LIABILITY, self._bond_unit, "债券发行", True
        )
        self._gold_unit = f"GOLD:{stock}"
        self._gold_issuer = self.ledger.create_account(
            "issuer:gold", AccountType.LIABILITY, self._gold_unit, "黄金存量", True
        )
        self._company_cash = self.ledger.create_account("company:cash", AccountType.ASSET, ruleset.currency, "公司现金")

        self._post(
            "issuance",
            [(self._issuer, -int(total_shares)), (self._treasury, int(total_shares))],
            sim_ms=0,
            cause="创世：股份发行",
            idempotency_key=f"genesis:issuance:{stock}",
        )
        kinds = agent_kinds or kinds_pool or ("noise", "trend", "value", "mm", "vol", "inst", "quant")
        self._post(
            f"genesis:company:{stock}",
            [(self._central, -500_000_000), (self._company_cash, 500_000_000)],
            sim_ms=0,
            cause="创世：公司现金",
            idempotency_key=f"genesis:company:{stock}",
        )
        for index in range(int(agent_count) + int(extra_lev) + int(extra_alloc)):
            key = f"agent:{index:03d}"
            if index >= int(agent_count) + int(extra_lev):
                kind = "alloc"  # 额外加入的资产配置者，不挤占原有七形态的配比
            elif index >= int(agent_count):
                kind = "lev"  # 额外加入的杠杆代理，不挤占原有七形态的配比
            elif agent_kinds:
                kind = kinds[index % len(kinds)]
            else:
                # 按打乱后的配额轮转，保证每个世界都有人群多样性，
                # 避免某个种子恰好抽到四个趋势、一个价值，整条价格序列被动量主导。
                if not hasattr(self, "_kind_roster"):
                    essentials = [kind for kind in ("noise", "mm") if kind in kinds]
                    rest = [kind for kind in kinds if kind not in essentials]
                    self.rng.ephemeral("genesis", "kind_order").shuffle(rest)
                    self._kind_roster = tuple(essentials + rest)
                kind = self._kind_roster[index % len(self._kind_roster)]
            agent = MarketAgent(
                key=key,
                kind=kind,
                cash_available=(
                    cash_accounts[key]
                    if cash_accounts and key in cash_accounts
                    else self.ledger.create_account(key, AccountType.ASSET, ruleset.currency, "可用资金")
                ),
                cash_frozen=self.ledger.create_account(key, AccountType.ASSET, ruleset.currency, "冻结资金"),
                sec_available=self.ledger.create_account(key, AccountType.ASSET, sec_unit, "可用证券"),
                sec_frozen=self.ledger.create_account(key, AccountType.ASSET, sec_unit, "冻结证券"),
                sec_pending=self.ledger.create_account(key, AccountType.ASSET, sec_unit, "T+1 待交收"),
                fundamental=FUNDAMENTAL_INITIAL,
                initial_shares=int(shares_per_agent),
                bond=self.ledger.create_account(key, AccountType.ASSET, self._bond_unit, "债券持有"),
                gold=self.ledger.create_account(key, AccountType.ASSET, self._gold_unit, "黄金持有"),
                attention=2 + int(self.rng.ephemeral("genesis", "attention", key).integers(0, 4)),
                style=STYLES[int(self.rng.ephemeral("genesis", "style", key).integers(0, len(STYLES)))],
                loan=self.ledger.create_account(key, AccountType.LIABILITY, ruleset.currency, "保证金贷款", True)
                if kind == "lev"
                else 0,
                short=self.ledger.create_account(key, AccountType.LIABILITY, sec_unit, "融券负债", True)
                if kind == "lev"
                else 0,
            )
            self._agents[key] = agent
            if genesis_cash:
                self._post(
                    "genesis:cash",
                    [(self._central, -int(cash_per_agent)), (agent.cash_available, int(cash_per_agent))],
                    sim_ms=0,
                    cause="创世：初始资金",
                    idempotency_key=f"genesis:cash:{stock}:{key}",
                )
            self._post(
                "genesis:securities",
                [(self._treasury, -int(shares_per_agent)), (agent.sec_available, int(shares_per_agent))],
                sim_ms=0,
                cause="创世：初始持股",
                idempotency_key=f"genesis:sec:{stock}:{key}",
            )
        self.ledger.assert_invariants()

    # ---------- 查询 ----------

        self._create_crowd_agents()

    def agent_keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._agents))

    def agents(self) -> tuple[MarketAgent, ...]:
        return tuple(self._agents[key] for key in sorted(self._agents))

    def agent(self, key: str) -> MarketAgent:
        return self._agents[key]

    def currency_total(self) -> int:
        return self.ledger.unit_totals()[self.ruleset.currency]

    def security_total(self) -> int:
        return self.ledger.unit_totals()[f"SEC:{self.stock}"]

    def fee_balance(self) -> int:
        return self.ledger.balance(self._fees)

    def summary(self) -> dict[str, object]:
        prices = [t.price for t in self.trades]
        return {
            "seed": self.seed,
            "ruleset": self.ruleset.key,
            "trades": len(self.trades),
            "volume": sum(t.qty for t in self.trades),
            "last_price": prices[-1] if prices else None,
            "digest_head": self.chain.head,
            "fees": self.fee_balance(),
        }

    # ---------- 运行 ----------

    def trading_dates(self, count: int) -> list[date]:
        return self.calendar.trading_days(self.start_date, count)

    def run_days(self, count: int) -> list[str]:
        digests: list[str] = []
        for day in self.trading_dates(count):
            digests.append(self.run_day(day))
        return digests

    def _begin_day(self, day: date):
        self._disclosed_today.clear()
        for agent in self.agents():
            if agent.kind == "mm":
                continue
            shift = self.rng.ephemeral("style-shift", agent.key, str(self._day_index // 15))
            agent.style = STYLES[int(shift.integers(0, len(STYLES)))]
        self._unlock_pending(day)
        risk_gen = self.rng.ephemeral("world", "risk", day.isoformat())
        # 方向性恐慌只保留很小的分量，否则会在上涨日抵消波动反馈，
        # 让“大波动后继续大波动”的通道失效。
        fear = max(-10, min(10, -self._last_return_bps // 40))
        # 已实现波动会抬高恐惧，这是波动聚集的结构性来源，不是外加噪声。
        # Hawkes 自激：昨天的大波动会点燃今天更多的到达，随后逐日衰减。
        self._hawkes = min(2.0, self._hawkes * 0.7 + abs(self._last_return_bps) / 80.0)
        self.vol_memory_bps = (self.vol_memory_bps * 47 + abs(self._last_return_bps) * 3) // 50
        self.vol_fast_bps = (self.vol_fast_bps * 6 + abs(self._last_return_bps) * 4) // 10
        self.vol_slow_bps = (self.vol_slow_bps * 19 + abs(self._last_return_bps)) // 20
        # 已实现波动只按“相对常态的偏离”影响风险偏好，否则风险会一路顶到上限，
        # 变成一个常数，波动反馈也就失效了。
        # 直接看昨天的绝对涨跌，大波动立刻抬高风险偏好，随后几天慢慢回落，
        # 这是波动聚集的反馈通道。
        realized = max(-20, min(35, (abs(self._last_return_bps) - 40) // 6))
        self.risk = max(5, min(200, self.risk + self.risk_bias + (50 - self.risk) // 10
                               + fear + realized + int(risk_gen.integers(-10, 11))))
        self.risk = max(5, min(200, self.risk))

        macro_shock = clamp((self.risk - 50) // 2 - self._last_return_bps // 10, -200, 200)
        self.macro.step_once(self._day_index, macro_shock)
        if self._day_index and self._day_index % 60 == 0:
            gen = self.rng.ephemeral("earnings", day.isoformat())
            noise = int(gen.integers(-150, 151))
            report = make_report(len(self.earnings) + 1, self._last_actual_bps, noise, 10)
            self.earnings.append(report)
            self._last_actual_bps = report.actual_bps
            self._earnings_drift_bps = max(-80, min(80, report.surprise_bps // 4))
            self.news.append(
                Disclosure(
                    event_id=-(len(self.news) + 1),
                    publish_day=self._day_index,
                    source=SourceType.INDUSTRY,
                    credibility_bps=7_000,
                    text="季度财报：" + report.headline(),
                    true_effect_bps=report.surprise_bps,
                )
            )
        # 三十项公布指标按各自日历发布；只有主指标进入新闻，其余进公布库。
        for spec in self.macro.due(self._day_index):
            gate = self.rng.ephemeral("macro", "publish", spec.key, day.isoformat())
            noise = int(gate.integers(-spec.noise_bps, spec.noise_bps + 1))
            publish_day, value, _version = self.macro.publish(spec.key, self._day_index, noise)
            if spec.key not in self.macro.MAJOR:
                continue
            self.news.append(
                Disclosure(
                    event_id=-(len(self.news) + 1),
                    publish_day=publish_day,
                    source=SourceType.OFFICIAL,
                    credibility_bps=9_500,
                    text=f"{spec.label}公布 {value / 100:.2f}%",
                    true_effect_bps=self.macro.latent(spec.key),
                )
            )
        self.bond.yield_bps = clamp(50 + self.macro.state.policy_rate_bps + self.risk // 10, 10, 2_000)
        self.gold.advance(
            self.macro.state.policy_rate_bps,
            self.macro.state.inflation_bps,
            self.risk,
        )
        self.events.advance_day()
        if self.events.active:
            escalate_gen = self.rng.ephemeral("event", "escalate", day.isoformat())
            for event in self.events.active:
                if self.risk > 110 and int(escalate_gen.integers(0, 100)) < 60:
                    event.escalate(25)
        spawned = [
            event
            for event in self.events.sample(
                lambda key, idx: self.rng.ephemeral("event", key, str(idx)),
                self._day_index,
                day.month,
                (100 + self.risk // 4) * self.event_rate_pct // 100,
                facts={"halted": bool(getattr(self, "halted", False)), "delisted": self.delisted},
            )
            if event.prototype_key not in self.disabled_prototypes
        ]
        for instance in spawned:
            self.causal_log.append({
                "day": self._day_index,
                "source": instance.prototype_key,
                "target": "market",
                "amount": instance.effect_bps,
            })
            self.event_history.append({
                "day": self._day_index,
                "prototype": instance.prototype_key,
                "level": self.events.prototypes[instance.prototype_key].level,
                "effect_bps": instance.effect_bps,
            })
            self.graph.propagate("event", instance.effect_bps, self._day_index)
            prototype = self.events.prototypes[instance.prototype_key]
            lag = 1 if prototype.level >= 3 else 0
            # 同一原型一天只披露一次，避免同类微事件刷屏成复读机。
            if instance.prototype_key not in self._disclosed_today:
                self._disclosed_today.add(instance.prototype_key)
                self.news.append(disclose(prototype, instance, default_source(prototype),
                                          self._day_index + lag))
        drift_bps = self.events.daily_drift_bps()
        if drift_bps:
            self.causal_log.append({
                "day": self._day_index,
                "source": "active_events",
                "target": "market",
                "amount": drift_bps,
            })
        for node, amount in self.graph.pop_due(self._day_index):
            drift_bps += amount
            self.causal_log.append({"day": self._day_index, "source": "relation", "target": node, "amount": amount})
        # 金融条件与劳动力市场向实体经济的传导：利率高、失业高，需求走弱。
        macro_drift = clamp(
            -(self.macro.state.policy_rate_bps - 300) // 20
            - (self.macro.state.unemployment_bps - 500) // 40,
            -30,
            30,
        )
        drift_bps += macro_drift
        due = [item for item in self._lagged if item[0] <= self._day_index]
        self._lagged = [item for item in self._lagged if item[0] > self._day_index]
        for _due_day, channel, amount in due:
            drift_bps += amount
            self.causal_log.append({
                "day": self._day_index, "source": f"lagged:{channel}", "target": "market",
                "amount": amount,
            })
        drift_bps += self._earnings_drift_bps
        self._earnings_drift_bps = self._earnings_drift_bps * 3 // 4
        self.rumor_sentiment_bps = self.rumor_sentiment_bps * 1 // 2

        if self.delisted:
            self.clock.advance_to(self.calendar.close_ms(day))
            digest = state_digest(self.snapshot(day))
            self.chain.append(self._day_index, digest)
            self._day_index += 1
            return ("done", digest)
        previous_close = self.book.last_price() or FUNDAMENTAL_INITIAL
        self._maybe_corporate_actions(day, previous_close)
        previous_close = self.book.last_price() or FUNDAMENTAL_INITIAL
        self._enforce_margins(day, previous_close)
        halted = any(event.effect_bps <= -150 for event in self.events.active)
        if self._day_index and self._day_index % 60 == 0:
            self._pay_dividend(day, 10)
        self.halted = halted
        if self.opening_auction and not halted:
            self._run_opening_auction(day, previous_close)
        band = self.ruleset.price_band(previous_close)
        windows = self._session_windows(day)
        open_ms = min(start for start, _ in windows)

        for key in self.agent_keys():
            if key in self._exclude_from_auto:
                continue
            agent = self._agents[key]
            gate = self.rng.ephemeral("agent", key, "fundamental", day.isoformat())
            shock_bps = int(gate.integers(-25, 26))
            # 事件影响在存续期内持续计入（带恢复曲线），这是波动聚集的来源之一；
            # 单日封顶避免极端原型把整日漂移拉到几百个基点。
            visible_events = [
                event for event in self.events.active
                if self.events.prototypes[event.prototype_key].level <= agent.attention
            ]
            admin_drift = sum(event.current_effect_bps() * 3 for event in visible_events
                              if event.intervention)
            admin_drift = max(-320, min(320, admin_drift))
            noise_drift = sum(event.current_effect_bps() for event in visible_events
                              if not event.intervention)
            visible_event_drift = max(-250, min(250, noise_drift))
            network_drift = drift_bps - self.events.daily_drift_bps()
            # 传闻：注意力越低越容易信，澄清后情绪清零
            sentiment = self.rumor_sentiment_bps * max(0, 6 - agent.attention) // 3
            # 单日总漂移封顶：事件簿再乱，基本面一天最多动 1.2%，避免堆事件把公司砸穿。
            total_drift = (shock_bps + visible_event_drift + network_drift + self.exogenous_drift_bps)
            base_cap = 80 if admin_drift else 250
            total_drift = max(-base_cap, min(base_cap, total_drift + sentiment)) + admin_drift
            agent.fundamental = max(
                1,
                agent.fundamental + agent.fundamental * total_drift // 10_000,
            )
            # 基本面围绕长期锚慢速回归：没有这条，随机游走会让大量公司跌到退市线，
            # 长跑样本被截断，典型事实统计也就失真了。
            agent.fundamental += (FUNDAMENTAL_INITIAL - agent.fundamental) // 1_500
            # 价值区间硬边界：防止长期单边漂移把公司砸到零或吹到天上。
            agent.fundamental = max(6_500, min(15_000, agent.fundamental))
            if halted:
                continue
            # 注意力随波动上升：高波动时代理更频繁地看盘下单，形成波动聚集的结构性反馈。
            extra = 2 if self.risk > 90 else (1 if self.risk > 50 else 0)
            extra += min(2, max(0, self.risk - 100) // 40)
            vol_ratio = self.vol_fast_bps * 100 // max(20, self.vol_slow_bps)
            if vol_ratio > 130:
                extra += 1
            for index in range(int(gate.integers(1, 3)) + extra):
                start, end = windows[int(gate.integers(0, len(windows)))]
                when = start + int(gate.integers(0, max(1, end - start)))
                self.scheduler.schedule(
                    when,
                    Phase.ORDER,
                    f"{key}#{index}",
                    "agent_order",
                    {"agent": key, "index": index, "band": band, "day": day.isoformat()},
                )

        self._secular_level = max(4_000, min(20_000, self._secular_level + self._secular_bps))
        self.breaker_active = False
        if self.ruleset.closing_auction:
            self.scheduler.schedule(
                max(open_ms, max(end for _, end in windows) - 300_000),
                Phase.ORDER, f"cau#{day.isoformat()}", "close_auction",
                {"day": day.isoformat()},
            )
        self.evolve_wealth()
        self._sfc_step()
        self._schedule_crowd(day, windows)
        self._schedule_feedback()
        close_ms = max(end for _, end in windows)
        self._day_state = {
            "day": day,
            "close_ms": close_ms,
            "previous_close": previous_close,
        }
        return close_ms


    def queue_feedback(self, channel: str, amount_bps: int, lag_days: int) -> None:
        """把一次金融冲击排进实体经济通道，按各自时间尺度延迟生效。"""
        self._lagged.append((self._day_index + max(1, int(lag_days)), channel, int(amount_bps)))


    def _sfc_step(self) -> None:
        """六部门流量：信贷、工资、消费、税收与进出口，每一步都两面记账。"""
        state = self.macro.state
        scale = 1_000_000
        # 信贷：利率低于中性时扩张，高于中性时收缩
        gap = state.neutral_rate_bps - state.policy_rate_bps
        # 正常经营总有周转性信贷需求；利率越松扩张越快，越紧则收缩甚至净偿还
        growth_pct = 4 + min(200, max(0, gap)) // 20
        if gap < -100:
            growth_pct = 2
        self.sfc.lend("banks", "firms", scale * growth_pct // 100)
        if gap < -150:
            self.sfc.repay("banks", "firms", scale * min(120, -gap) // 200)
        # 工资与消费：企业付薪，家庭消费，货币只是转移
        self.sfc.pay("firms", "households", scale * (100 + max(-40, min(40, state.output_gap_bps // 10))) // 100)
        self.sfc.pay("households", "firms", scale * (90 + max(-30, min(30, (state.consumer_confidence - 100) // 2))) // 100)
        # 税收与财政支出
        self.sfc.pay("firms", "government", scale * 20 // 100)
        self.sfc.pay("government", "firms", scale * (22 if state.output_gap_bps < 0 else 16) // 100)
        # 进出口：外需随产出缺口变化
        self.sfc.pay("foreign", "firms", scale * (12 + max(-6, min(6, state.output_gap_bps // 100))) // 100)
        self.sfc.pay("firms", "foreign", scale * 10 // 100)
        problems = self.sfc.check()
        if problems:
            raise GFMSError("SFC 部门账不平衡：" + "；".join(problems))


    def apply_rate_shock(self, delta_bps: int) -> dict[str, int]:
        """政策利率变动后的即时重估：代理按久期敏感度调整基本面，并立即重新报价撮合。"""
        if delta_bps == 0:
            return {"price_before": self.book.last_price() or 0, "price_after": self.book.last_price() or 0}
        before = self.book.last_price()
        # 加息抬高贴现率，压估值：每 25bp 约压 1.2% 基本面；降息反之。
        factor = max(-600, min(600, -delta_bps * 48 // 100))
        for agent in self.agents():
            agent.fundamental = max(1, agent.fundamental * (10_000 + factor) // 10_000)
        day = (self._day_state or {}).get("day")
        if day is not None:
            ts = max(self.clock.now_ms, self.calendar.open_ms(day))
            self._rate_shock_seq += 1
            for key in self.agent_keys():
                if key in self._exclude_from_auto:
                    continue
                self._agent_order(key, 900 + self._rate_shock_seq, day, ts, prefix="rate:")
            self._check_breaker(day, ts)
        self.causal_log.append({"day": self._day_index, "source": "policy_rate",
                                "target": "market", "amount": factor})
        return {"price_before": before or 0, "price_after": self.book.last_price() or 0}



    def apply_event_now(self, effect_bps: int, tag: str = "news") -> dict[str, int]:
        """事件注入时立即重估基本面并重新撮合，避免“消息发了价格不动”。"""
        before = self.book.last_price()
        for agent in self.agents():
            agent.fundamental = max(1, agent.fundamental * (10_000 + effect_bps) // 10_000)
        day = (self._day_state or {}).get("day")
        if day is not None:
            ts = max(self.clock.now_ms, self.calendar.open_ms(day))
            self._rate_shock_seq += 1
            for key in self.agent_keys():
                if key in self._exclude_from_auto:
                    continue
                self._agent_order(key, 950 + self._rate_shock_seq, day, ts, prefix=f"{tag}:")
        self.causal_log.append({"day": self._day_index, "source": tag,
                                "target": "market", "amount": effect_bps})
        return {"price_before": before or 0, "price_after": self.book.last_price() or 0}

    def herding_bps(self) -> int:
        """羊群信号：最近五日的涨跌方向占比，正数偏多、负数偏空。"""
        recent = self.closes[-5:]
        if len(recent) < 2:
            return 0
        ups = sum(1 for i in range(1, len(recent)) if recent[i] > recent[i - 1])
        downs = sum(1 for i in range(1, len(recent)) if recent[i] < recent[i - 1])
        return (ups - downs) * 100 // max(1, len(recent) - 1)

    def evolve_wealth(self, fraction_bps: int = 50) -> int:
        """业绩—资金流反馈：赚钱的代理吸走亏损代理的一小部分现金，形成财富演化。"""
        if self._day_index % 30 != 0 or self._day_index == 0:
            return 0
        price = self.book.last_price() or FUNDAMENTAL_INITIAL
        ranked = []
        for agent in self.agents():
            if agent.key in self._exclude_from_auto:
                continue
            shares = (self.ledger.balance(agent.sec_available)
                      + self.ledger.balance(agent.sec_pending)
                      + self.ledger.balance(agent.sec_frozen))
            cash = self.ledger.balance(agent.cash_available)
            ranked.append((cash + shares * price, agent, cash))
        if len(ranked) < 4:
            return 0
        ranked.sort(key=lambda item: item[0])
        losers = ranked[:len(ranked)//2]
        winners = ranked[len(ranked)//2:]
        moved = 0
        for (_loser_equity, loser, loser_cash), (_winner_equity, winner, _winner_cash) in zip(losers, winners):
            amount = loser_cash * fraction_bps // 10_000
            if amount <= 0 or self.ledger.balance(loser.cash_available) < amount:
                continue
            self._post(
                "wealth_flow",
                [(loser.cash_available, -amount), (winner.cash_available, amount)],
                sim_ms=max(1, self.clock.now_ms),
                cause=f"业绩资金流：{loser.key} → {winner.key}",
                idempotency_key=f"wealth:{self.stock}:{self._day_index}:{loser.key}:{winner.key}",
            )
            moved += amount
        if moved:
            self.causal_log.append({"day": self._day_index, "source": "wealth_flow",
                                    "target": "market", "amount": moved})
        return moved

    def _schedule_feedback(self) -> None:
        channels = {channel for _day, channel, _amount in self._lagged}
        if len(self.closes) >= 61:
            ret60 = (self.closes[-1] - self.closes[-61]) * 10_000 // max(1, self.closes[-61])
            if ret60 <= -800 and "financing" not in channels:
                # 股价深跌传导到融资与投资，季度尺度。
                self.queue_feedback("financing", max(-40, max(-120, ret60 // 40)), 60)
        if len(self.closes) >= 21:
            ret20 = (self.closes[-1] - self.closes[-21]) * 10_000 // max(1, self.closes[-21])
            if ret20 <= -400 and "consumption" not in channels:
                # 财富效应传导到消费，月度尺度。
                self.queue_feedback("consumption", max(-25, max(-60, ret20 // 60)), 20)
        if self.events.active and "cost" not in channels:
            energy = sum(e.current_effect_bps() for e in self.events.active
                         if e.prototype_key in ("energy_spike", "oil_supply_cut", "energy_crisis"))
            if energy:
                self.queue_feedback("cost", energy // 10, 5)


    def _create_crowd_agents(self) -> None:
        """预建一小批散户账户；其余个体在被激活时惰性开户，避免一次建几千个账户。"""
        if not self.crowd_size or not self._crowd_keys:
            return
        self._exclude_from_auto = frozenset(set(self._exclude_from_auto) | set(self._crowd_keys))
        for key in self._crowd_keys:
            self._ensure_crowd_agent(key)

    def _ensure_crowd_agent(self, key: str) -> "MarketAgent":
        existing = self._agents.get(key)
        if existing is not None:
            return existing
        lot = self.ruleset.lot_size
        shares_each = max(lot, self.total_shares // (self.crowd_size * 4) // lot * lot)
        cash_each = max(10_000, self.total_shares * 10_000 // max(1, self.crowd_size) // 4)
        agent = MarketAgent(
            key=key, kind="retail",
            cash_available=self.ledger.create_account(key, AccountType.ASSET, self.ruleset.currency, "散户现金"),
            cash_frozen=self.ledger.create_account(key, AccountType.ASSET, self.ruleset.currency, "散户冻结"),
            sec_available=self.ledger.create_account(key, AccountType.ASSET, f"SEC:{self.stock}", "散户持股"),
            sec_frozen=self.ledger.create_account(key, AccountType.ASSET, f"SEC:{self.stock}", "散户冻结股"),
            sec_pending=self.ledger.create_account(key, AccountType.ASSET, f"SEC:{self.stock}", "散户待交收"),
            fundamental=FUNDAMENTAL_INITIAL, initial_shares=shares_each,
            bond=self.ledger.create_account(key, AccountType.ASSET, self._bond_unit, "散户债券"),
            gold=self.ledger.create_account(key, AccountType.ASSET, self._gold_unit, "散户黄金"),
            style=STYLES[int(self.rng.ephemeral("genesis", "style", key).integers(0, len(STYLES)))],
        )
        self._agents[key] = agent
        self._post("genesis:crowd:cash",
                   [(self._central, -cash_each), (agent.cash_available, cash_each)],
                   sim_ms=0, cause="创世：散户初始资金",
                   idempotency_key=f"genesis:crowd:cash:{key}")
        self._post("genesis:crowd:sec",
                   [(self._issuer, -shares_each), (agent.sec_available, shares_each)],
                   sim_ms=0, cause="创世：散户初始持股",
                   idempotency_key=f"genesis:crowd:sec:{key}")
        return agent


    def news_tone(self) -> int:
        """最近几条披露的平均倾向（基点）：正数偏利好，负数偏利空。散户据此加仓或减仓。"""
        recent = [item.true_effect_bps for item in self.news[-5:]]
        if not recent:
            return 0
        average = sum(recent) // len(recent)
        return max(-15, min(15, average // 20))


    def _crowd_decision(self, agent: MarketAgent, gen, mid: int):
        """单个散户的决策：风格 + 持仓 + 现金 + 新闻，给不出合理单子就不下单。"""
        lot = self.ruleset.lot_size
        cash = self.ledger.balance(agent.cash_available)
        held = (self.ledger.balance(agent.sec_available)
                + self.ledger.balance(agent.sec_pending))
        price = max(1, mid)
        style = agent.style
        ret = self._last_return_bps
        news = self.news_tone()
        herd = self.herding_bps()
        score = 0
        if style == "momentum":
            score = ret // 20
        elif style == "contrarian":
            score = -ret // 20
        elif style == "value":
            score = (agent.fundamental - price) * 10_000 // price // 12
        elif style == "herd":
            score = herd // 12
        elif style == "panic":
            score = -60 if ret < -40 or self.risk > 120 else 10
        elif style == "confident":
            score = 30 if ret < 0 else 10
        else:
            score = int(gen.integers(-20, 21))
        score += news * 2 + herd // 15
        if abs(score) < 8 and int(gen.integers(0, 100)) < 60:
            return None
        side = "buy" if score >= 0 else "sell"
        wealth = cash + held * price
        lots = 1 + min(4, abs(score) // 25)
        if side == "buy":
            budget = max(0, cash * 25 // 100)
            affordable = budget // price // lot
            lots = min(lots, affordable)
            if held * price * 2 > wealth:  # 仓位已经很重，减少追买
                lots = max(0, lots // 2)
            if lots < 1:
                side = "sell" if held >= lot else None
                if side is None:
                    return None
        if side == "sell":
            if held < lot:
                side = "buy" if cash >= price * lot else None
                if side is None:
                    return None
            else:
                lots = min(lots, held // lot)
                if lots < 1:
                    return None
        return side, lot * max(1, lots)

    def _schedule_crowd(self, day: date, windows: list[tuple[int, int]]) -> None:
        """按泊松到达抽取当天被激活的散户，未激活的个体完全不计算。"""
        if not self.crowd_size or not self._crowd_keys:
            return
        gen = self.rng.ephemeral("crowd", "activation", day.isoformat())
        vol_ratio = self.vol_fast_bps * 100 // max(20, self.vol_slow_bps)
        excitation = 1.0 + min(1.5, self._hawkes)
        mean = (self.crowd_size * self.crowd_activation_bps * (50 + self.risk)
                * min(300, max(60, vol_ratio)) // 10_000_000 * excitation)
        activated = int(gen.poisson(max(0.0, float(mean))))
        activated = min(activated, self.crowd_size)
        mid = self.book.last_price() or FUNDAMENTAL_INITIAL
        for index in range(activated):
            individual = int(gen.integers(0, min(self.crowd_account_cap, self.crowd_size)))
            key = f"crowd:{individual:03d}"
            if key not in self._agents:
                if len(self._crowd_keys) >= self.crowd_account_cap:
                    # 账户数封顶，超出后复用已有账户
                    key = self._crowd_keys[int(gen.integers(0, len(self._crowd_keys)))]
                else:
                    self._ensure_crowd_agent(key)
                    self._crowd_keys = tuple(self._crowd_keys) + (key,)
                    self._exclude_from_auto = frozenset(set(self._exclude_from_auto) | {key})
            start, end = windows[int(gen.integers(0, len(windows)))]
            when = start + int(gen.integers(0, max(1, end - start)))
            # 每个散户按自己的性格、持仓、现金和新闻做决定，不是全体一个随机方向。
            decision = self._crowd_decision(self._agents[key], gen, mid)
            if decision is None:
                continue
            side, qty = decision

            offset = int(gen.integers(-6, 7)) * self.ruleset.tick_size
            self.scheduler.schedule(
                when, Phase.ORDER, f"crowd#{day.isoformat()}#{index}", "crowd_order",
                {"key": key, "side": side, "qty": qty, "offset": offset, "index": index,
                 "day": day.isoformat()},
            )

    def _crowd_order(self, payload: dict, ts: int) -> None:
        key = str(payload["key"])
        agent = self._agents.get(key)
        if agent is None:
            return
        mid = self.book.last_price() or agent.fundamental
        low, high = self.ruleset.price_band(mid)
        price = self._round_tick(max(low, min(high, mid + int(payload["offset"]))))
        side = Side.BUY if payload["side"] == "buy" else Side.SELL
        self.place_order(
            key, side, int(payload["qty"]), price=price,
            client_order_id=f"crowd:{payload['day']}:{payload['index']}",
            ts=ts, previous_close=mid,
        )



    def _run_closing_auction(self, day: date, ts: int) -> None:
        """收盘集合竞价：最后五分钟集中撮合，价格取最大成交量、最小不平衡、最接近参考价。"""
        self.book.begin_auction()
        for key in self.agent_keys():
            if key in self._exclude_from_auto:
                continue
            self._agent_order(key, 99, day, ts, prefix="cau:")
        reference = self.book.last_price() or (self._day_state or {}).get("previous_close", 10_000)
        for event in self.book.uncross(reference, ts):
            if isinstance(event, Trade):
                self._settle(event)
                self.closing_auction_trades += 1
            elif isinstance(event, Cancelled):
                self._unfreeze(event.order_id, event.remaining_qty, ts)

    def _check_breaker(self, day: date, ts: int) -> None:
        """单日波动触及阈值时熔断：撤掉全部挂单并暂停新订单。"""
        threshold = self.ruleset.circuit_breaker_bps
        if not threshold or self.breaker_active or self._day_state is None:
            return
        reference = self._day_state["previous_close"]
        last = self.book.last_price()
        if not reference or last is None:
            return
        move = abs(last - reference) * 10_000 // max(1, reference)
        if move < threshold:
            return
        self.breaker_active = True
        self.breaker_count += 1
        for order in self.book.open_orders():
            self.cancel_order(order.order_id, ts)
        self.news.append(
            Disclosure(
                event_id=-(len(self.news) + 1),
                publish_day=self._day_index,
                source=SourceType.OFFICIAL,
                credibility_bps=9_500,
                text=f"波动触及阈值（{move / 100:.2f}%），触发熔断，当日暂停交易",
                true_effect_bps=-move,
            )
        )
        self.causal_log.append({"day": self._day_index, "source": "circuit_breaker",
                                "target": "market", "amount": -move})

    def _pump(self, until_ms: int) -> None:
        day = self._day_state["day"]
        while True:
            event = self.scheduler.pop_due(until_ms)
            if event is None:
                break
            self.clock.advance_to(event.time_ms)
            if event.kind == "close_auction":
                self._run_closing_auction(day, event.time_ms)
            elif event.kind == "crowd_order":
                self._crowd_order(event.payload, event.time_ms)
            elif event.kind == "agent_order":
                self._agent_order(
                    str(event.payload["agent"]),
                    int(event.payload["index"]),
                    day,
                    event.time_ms,
                )
            self._check_breaker(day, event.time_ms)


    def _finalize_day(self) -> str:
        day = self._day_state["day"]
        previous_close = self._day_state["previous_close"]
        close_ms = self._day_state["close_ms"]
        self.clock.advance_to(close_ms)
        self._close_session(close_ms)
        self.ledger.assert_invariants()
        self.book.check_invariants()
        close_price = self.book.last_price() or previous_close
        self._last_return_bps = (
            0 if not self.closes else (close_price - self.closes[-1]) * 10_000 // max(1, self.closes[-1])
        )
        self.closes.append(close_price)

        digest = state_digest(self.snapshot(day))
        self.chain.append(self._day_index, digest)
        self._day_index += 1
        self._day_state = None
        return digest

    def run_day(self, day: date) -> str:
        if self._day_state is None:
            started = self._begin_day(day)
            if isinstance(started, tuple):
                return started[1]
        close_ms = self._day_state["close_ms"]
        self._pump(close_ms)
        return self._finalize_day()

    def advance_to(self, until_ms: int) -> str | None:
        """盘中推进到指定时刻；到收盘才结算并产出摘要。"""
        if self._day_state is None:
            raise RuntimeError("当天尚未开始")
        close_ms = self._day_state["close_ms"]
        target = until_ms if until_ms < close_ms else close_ms
        self._pump(target)
        if target >= close_ms:
            return self._finalize_day()
        # 时钟必须推进到目标时刻，否则连续分段推进会在同一时刻原地打转，
        # 分钟线也永远只出一根。
        self.clock.advance_to(max(self.clock.now_ms, target))
        return None


    def place_iceberg(self, agent_key: str, side: Side, total_qty: int, display_qty: int,
                      price: int, *, client_order_id: str, ts: int) -> list[object]:
        """冰山单：盘口只露出 display_qty，成交完自动补下一份。"""
        display_qty = max(self.ruleset.lot_size, min(display_qty, total_qty))
        self._icebergs[client_order_id] = {
            "agent": agent_key, "side": side, "remaining": total_qty,
            "display": display_qty, "price": price, "seq": 0,
        }
        return self._iceberg_child(client_order_id, ts)

    def _iceberg_child(self, parent: str, ts: int) -> list[object]:
        state = self._icebergs.get(parent)
        if state is None or state["remaining"] <= 0:
            return []
        chunk = min(state["display"], state["remaining"])
        child_id = f"{parent}#{state['seq']}"
        state["seq"] += 1
        state["remaining"] -= chunk
        return self.place_order(
            state["agent"], state["side"], chunk, price=state["price"],
            client_order_id=child_id, ts=ts,
        )

    def place_order(
        self,
        agent_key: str,
        side: Side,
        qty: int,
        *,
        price: int | None,
        protection_price: int | None = None,
        client_order_id: str,
        ts: int,
        previous_close: int | None = None,
        order_type: str = "limit",
    ) -> list[object]:
        """玩家与代理共用的下单入口：先校验规则，再冻结，再交给撮合。"""
        agent = self._agents[agent_key]
        if self.halted and agent_key != "__admin__":
            return [Rejected(client_order_id, RejectReason.INVALID, ts)]
        if self.breaker_active:
            return [Rejected(client_order_id, RejectReason.CIRCUIT_BREAKER, ts)]
        if not self.ruleset.is_valid_quantity(qty):
            return [Rejected(client_order_id, RejectReason.INVALID, ts)]
        if price is None:
            if protection_price is None or not self.ruleset.is_valid_price(protection_price):
                return [Rejected(client_order_id, RejectReason.INVALID, ts)]
            effective = protection_price
        else:
            if not self.ruleset.is_valid_price(price):
                return [Rejected(client_order_id, RejectReason.INVALID, ts)]
            effective = price

        reference = previous_close if previous_close is not None else (self.book.last_price() or FUNDAMENTAL_INITIAL)
        peers = [item.fundamental for item in self.agents()
                 if item.key not in self._exclude_from_auto]
        fair = sum(peers) // max(1, len(peers))
        fair_anchor = fair * self._secular_level // 10_000 if fair else 0
        if fair_anchor and abs(reference - fair_anchor) * 10_000 // max(1, fair_anchor) > 3_000:
            reference = (reference * 2 + fair_anchor) // 3
        low, high = self.ruleset.price_band(reference)
        if (fair_anchor and side is Side.SELL
                and effective < fair_anchor * 75 // 100):
            return [Rejected(client_order_id, RejectReason.INVALID, ts)]
        if not low <= effective <= high:
            return [Rejected(client_order_id, RejectReason.INVALID, ts)]

        if side is Side.BUY:
            amount = qty * effective
            if order_type == "stop":
                amount = amount * 105 // 100  # 触发后按市价上浮，预留缓冲
            required = amount + self.ruleset.fees.commission(amount)
            shortfall = required - self.ledger.balance(agent.cash_available)
            if shortfall > 0 and not self._borrow_for(agent, shortfall, effective, qty, ts, client_order_id):
                return [Rejected(client_order_id, RejectReason.INVALID, ts)]
            self.ledger.transfer(
                agent.cash_available,
                agent.cash_frozen,
                required,
                kind="freeze_cash",
                sim_ms=ts,
                cause=f"{agent_key} 买入冻结",
                idempotency_key=f"freeze:{self.stock}:{client_order_id}",
            )
            frozen_cash = required
        else:
            available = self.ledger.balance(agent.sec_available)
            if available < qty:
                shortfall = qty - available
                if not self._borrow_shares(agent, shortfall, ts, client_order_id):
                    return [Rejected(client_order_id, RejectReason.INVALID, ts)]
            self.ledger.transfer(
                agent.sec_available,
                agent.sec_frozen,
                qty,
                kind="freeze_sec",
                sim_ms=ts,
                cause=f"{agent_key} 卖出冻结",
                idempotency_key=f"freeze_sec:{self.stock}:{client_order_id}",
            )
            frozen_cash = 0

        events = self.book.submit(
            OrderRequest(client_order_id, agent_key, side, qty, price,
                         protection_price if price is None else None, order_type),
            ts,
        )
        if events and isinstance(events[0], Rejected):
            if side is Side.BUY:
                frozen_cash = self.ledger.balance(agent.cash_frozen)
                if frozen_cash > 0:
                    self.ledger.transfer(agent.cash_frozen, agent.cash_available, frozen_cash,
                                         kind="unfreeze_reject", sim_ms=ts, cause="订单被拒解冻",
                                         idempotency_key=f"unfreeze_reject:{client_order_id}")
            else:
                frozen_sec = self.ledger.balance(agent.sec_frozen)
                if frozen_sec > 0:
                    self.ledger.transfer(agent.sec_frozen, agent.sec_available, frozen_sec,
                                         kind="unfreeze_reject_sec", sim_ms=ts, cause="订单被拒解冻",
                                         idempotency_key=f"unfreeze_reject_sec:{client_order_id}")
        for event in events:
            if isinstance(event, Accepted):
                carried_cash = frozen_cash
                if event.client_order_id.endswith("#stop"):
                    original = self._frozen_by_client.pop(event.client_order_id[:-5], None)
                    if original is not None and original in self._frozen:
                        carried_cash = self._frozen[original].cash_frozen
                        del self._frozen[original]
                self._frozen[event.order_id] = FrozenOrder(
                    order_id=event.order_id,
                    agent=event.account,
                    side=event.side,
                    remaining_qty=event.qty,
                    cash_frozen=carried_cash,
                )
                self._frozen_by_client[event.client_order_id] = event.order_id
                self._frozen_client[event.order_id] = event.client_order_id
            elif isinstance(event, Trade):
                self._settle(event)
            elif isinstance(event, Cancelled):
                self._unfreeze(event.order_id, event.remaining_qty, ts)
        return list(events)

    def cancel_order(self, order_id: int, ts: int) -> list[object]:
        events = self.book.cancel(order_id, ts)
        for event in events:
            if isinstance(event, Cancelled):
                self._unfreeze(event.order_id, event.remaining_qty, ts)
        return list(events)

    # ---------- 内部 ----------

    def _session_windows(self, day: date) -> list[tuple[int, int]]:
        return list(self.calendar.session_windows(day))

    def _unlock_pending(self, day: date) -> None:
        for key in self.agent_keys():
            agent = self._agents[key]
            amount = self.ledger.balance(agent.sec_pending)
            if amount > 0:
                self.ledger.transfer(
                    agent.sec_pending,
                    agent.sec_available,
                    amount,
                    kind="t1_unlock",
                    sim_ms=self.calendar.open_ms(day),
                    cause=f"T+1 交收 {day.isoformat()}",
                    idempotency_key=f"t1:{day.isoformat()}:{key}",
                )

    def _agent_order(self, key: str, index: int, day: date, ts: int, prefix: str = "") -> None:
        agent = self._agents[key]
        mid = self.book.last_price() or agent.fundamental
        low, high = self.ruleset.price_band(mid)

        vol_bps = self._recent_vol_bps()

        if agent.kind == "mm":
            # 库存控制型报价：价差随近期波动加宽，中间价按库存偏移，多头时整体下压。
            # 半价差按万分比：十个基点到三十五个基点，随波动与风险加宽但不再拉到上百点，
            # 否则高波动日没人能成交，量价相关会被做成负数。
            inventory = (
                self.ledger.balance(agent.sec_available)
                + self.ledger.balance(agent.sec_pending)
                + self.ledger.balance(agent.sec_frozen)
            )
            base = max(1, agent.initial_shares)
            # Avellaneda–Stoikov 的两个核心量：保留价与最优价差。
            # 库存偏离越多，保留价越往对手方向挪；波动越大，价差越宽。
            inv_bps = (inventory - base) * 10_000 // base
            skew_bps = max(-120, min(120, -inv_bps * 35 // 100))
            half_spread_bps = 8 + min(30, vol_bps // 6) + abs(skew_bps) // 3
            spread = max(self.ruleset.tick_size, mid * half_spread_bps * self.mm_spread_pct // 1_000_000)
            # 报价中枢向“市场平均基本面”靠一部分：消息改变基本面后，
            # 价格才会经由做市商报价逐步反映出来，而不是只盯着上一笔成交价。
            peers = [item.fundamental for item in self.agents()
                     if item.key not in self._exclude_from_auto]
            anchor = sum(peers) // max(1, len(peers))
            anchor = anchor * self._secular_level // 10_000
            center = anchor * (10_000 + skew_bps) // 10_000
            # 队列反应：盘口哪边厚，做市商就在哪边多挂一点，让五档形状有依据。
            bid_depth = sum(o.qty for o in self.book.open_orders()
                            if o.side is Side.BUY and o.account != key)
            ask_depth = sum(o.qty for o in self.book.open_orders()
                            if o.side is Side.SELL and o.account != key)
            total_depth = max(1, bid_depth + ask_depth)
            imbalance = (bid_depth - ask_depth) * 100 // total_depth
            qty = self.ruleset.lot_size * max(1, 4 - self.vol_memory_bps // 150)
            qty = qty * (100 + max(-50, min(50, imbalance // 2))) // 100
            for stale in list(self.book.open_orders()):
                if stale.account == key:
                    self.cancel_order(stale.order_id, ts)
            bid = self._round_tick(max(low, center - spread))
            ask = self._round_tick(max(low, min(high, center + spread)))
            vol_ratio = self.vol_fast_bps * 100 // max(20, self.vol_slow_bps)
            if vol_ratio > 220:
                # 极端波动下做市商完全撤离，流动性瞬间消失
                return
            if vol_ratio > 145 or abs(inv_bps) > 150:
                # 压力时只报能减少库存的一侧
                if skew_bps > 0:
                    self.place_order(key, Side.SELL, qty, price=ask,
                                     client_order_id=f"{prefix}{key}:{day.isoformat()}:{index}:a",
                                     ts=ts, previous_close=mid)
                else:
                    self.place_order(key, Side.BUY, qty, price=bid,
                                     client_order_id=f"{prefix}{key}:{day.isoformat()}:{index}:b",
                                     ts=ts, previous_close=mid)
                return
            self.place_order(key, Side.BUY, qty, price=bid, client_order_id=f"{prefix}{key}:{day.isoformat()}:{index}:b", ts=ts, previous_close=mid)
            self.place_order(key, Side.SELL, qty, price=ask, client_order_id=f"{prefix}{key}:{day.isoformat()}:{index}:a", ts=ts, previous_close=mid)
            return

        gen = self.rng.ephemeral("agent", key, "order", day.isoformat(), f"i:{index}")
        is_market = int(gen.integers(0, 10)) == 0
        qty = self.ruleset.lot_size * int(gen.integers(2, 8))
        # 风险偏好越高，单笔仓位越大：这是波动聚集的资金面来源
        vol_ratio = self.vol_fast_bps * 100 // max(20, self.vol_slow_bps)
        qty *= 1 + min(8, self.risk // 25) + min(6, max(0, vol_ratio - 100) // 15)

        if agent.kind == "trend":
            recent = self.closes[-5:]
            if not recent:
                return
            average = sum(recent) // len(recent)
            deviation = (mid - average) * 10_000 // max(1, average)
            # 偏离不够大就不追，避免把每日噪声放大成强自相关
            if abs(deviation) < 80 or int(gen.integers(0, 100)) < 50:
                return
            side = Side.BUY if deviation > 0 else Side.SELL
            qty = self.ruleset.lot_size
            if self.risk > 90:
                qty *= 2
        elif agent.kind == "value":
            gap_bps = abs(agent.fundamental - mid) * 10_000 // max(1, mid)
            if gap_bps < 60:
                return  # 估值偏离不够大就不动手
            side = Side.BUY if agent.fundamental >= mid else Side.SELL
            qty = self.ruleset.lot_size * min(6, 1 + gap_bps // 120)
        elif agent.kind == "vol":
            # 波动率目标型：只在风险偏好明显偏离中枢时调仓，中间地带不动手。
            if 45 <= self.risk <= 75:
                return
            side = Side.SELL if self.risk > 75 else Side.BUY
            qty = self.ruleset.lot_size * max(1, 120 // max(vol_bps, 1))
        elif agent.kind == "inst":
            # 机构配置者：慢速再平衡，压力期减持，且不是每次窗口都出手。
            if self._day_index % 5 or int(gen.integers(0, 100)) < 40:
                return
            side = Side.SELL if self.risk > 80 else Side.BUY
            qty = self.ruleset.lot_size
        elif agent.kind == "alloc":
            # 资产配置者：按风险偏好在股票与现金之间慢速再平衡，形成跨资产的资金流。
            if self._day_index % 10:
                return
            shares = (
                self.ledger.balance(agent.sec_available)
                + self.ledger.balance(agent.sec_pending)
                + self.ledger.balance(agent.sec_frozen)
            )
            bond_qty = self.ledger.balance(agent.bond)
            bond_value = bond_qty * self.bond.price() // 10_000
            gold_qty = self.ledger.balance(agent.gold)
            gold_value = gold_qty * self.gold.price_cents // 10_000
            cash = self.ledger.balance(agent.cash_available)
            wealth = cash + shares * mid + bond_value + gold_value
            target_pct = 80 if self.risk < 40 else (50 if self.risk < 100 else 20)
            bond_pct = 20 if self.risk < 40 else (35 if self.risk < 100 else 55)
            gold_pct = 5 if self.risk < 40 else (10 if self.risk < 100 else 20)
            target_bond_value = wealth * bond_pct // 100
            delta_bond = target_bond_value - bond_value
            if delta_bond > 0:
                affordable = min(delta_bond, cash * 90 // 100)
                qty_delta = affordable * 10_000 // max(1, self.bond.price())
            else:
                qty_delta = delta_bond * 10_000 // max(1, self.bond.price())
            if qty_delta:
                self.trade_bond(agent, qty_delta, ts, f"{prefix}{agent.key}:{day}:{index}:bond")
            target_gold_value = wealth * gold_pct // 100
            delta_gold = target_gold_value - gold_value
            gold_qty_delta = delta_gold * 10_000 // max(1, self.gold.price_cents)
            if gold_qty_delta > 0:
                gold_cash = self.ledger.balance(agent.cash_available)
                gold_qty_delta = min(gold_qty_delta, gold_cash * 90 * 10_000
                                     // max(1, self.gold.price_cents))
            if gold_qty_delta:
                self.trade_gold(agent, gold_qty_delta, ts, f"{prefix}{agent.key}:{day}:{index}:gold")
            target_shares = wealth * target_pct // 100 // max(1, mid)
            delta = target_shares - shares
            if abs(delta) < self.ruleset.lot_size:
                return
            qty = self.ruleset.lot_size * min(5, max(1, abs(delta) // self.ruleset.lot_size))
            if delta > 0:
                side = Side.BUY
                price = self._round_tick(min(high, mid + mid * 30 // 10_000))
            else:
                side = Side.SELL
                price = self._round_tick(max(low, mid - mid * 30 // 10_000))
            self.place_order(agent.key, side, qty, price=price,
                             client_order_id=f"{prefix}{agent.key}:{day.isoformat()}:{index}:alloc",
                             ts=ts, previous_close=mid)
            return
        elif agent.kind == "lev":
            # 杠杆投机者：波动升高时去杠杆卖出，与流动性收缩联动；平时顺趋势加仓。
            holdings = self.ledger.balance(agent.sec_available) + self.ledger.balance(agent.sec_pending)
            if self.vol_memory_bps > 90 and holdings > 0:
                qty = self.ruleset.lot_size * max(1, 4 - self.vol_memory_bps // 150)
                side = Side.SELL
                price = self._round_tick(max(low, min(high, mid - mid * 30 // 10_000)))
                self.place_order(agent.key, side, qty, price=price,
                                 client_order_id=f"{prefix}{agent.key}:{day.isoformat()}:{index}:delev",
                                 ts=ts, previous_close=mid)
                return
            recent = self.closes[-5:]
            if not recent:
                return
            average = sum(recent) // len(recent)
            if abs(mid - average) * 10_000 < average * 800:
                return
            side = Side.BUY if mid > average else Side.SELL
            qty = self.ruleset.lot_size * max(1, 4 - self.vol_memory_bps // 150)
        elif agent.kind == "quant":
            # 量化：十日动量，信号不够强或随机跳过时不动手，仓位按目标波动率缩放。
            window = self.closes[-10:]
            if not window or int(gen.integers(0, 100)) < 50:
                return
            average = sum(window) // len(window)
            deviation = (mid - average) * 10_000 // max(1, average)
            if abs(deviation) < 60:
                return
            side = Side.BUY if deviation > 0 else Side.SELL
            qty = self.ruleset.lot_size * max(1, 120 // max(vol_bps, 1))
        else:
            side = Side.BUY if int(gen.integers(0, 2)) == 0 else Side.SELL

        side = self._style_side(agent, gen, side, mid)
        side, qty = self._fit_order(agent, side, qty, mid)
        if qty < self.ruleset.lot_size:
            return
        # 只有价值型锚在基本面上，其余形态锚在当前市价，避免把价格系统性地拉回基本面。
        anchor = agent.fundamental if agent.kind == "value" else mid
        spread_bps = int(gen.integers(3, 61))
        offset = max(self.ruleset.tick_size, anchor * spread_bps // 10_000)
        raw = anchor - offset if side is Side.BUY else anchor + offset
        if int(gen.integers(0, 100)) < 55:
            # 一部分订单直接吃盘口，避免整日没有成交、价格序列被零收益卡住
            raw = anchor + (self.ruleset.tick_size if side is Side.BUY else -self.ruleset.tick_size)
        price = self._round_tick(max(low, min(high, raw)))
        protection = (
            self._round_tick(max(low, min(high, anchor + anchor * 200 // 10_000)))
            if side is Side.BUY
            else self._round_tick(max(low, min(high, anchor - anchor * 200 // 10_000)))
        )
        self.place_order(
            key,
            side,
            qty,
            price=None if is_market else price,
            protection_price=protection if is_market else None,
            client_order_id=f"{prefix}{key}:{day.isoformat()}:{index}",
            ts=ts,
            previous_close=mid,
        )

    def _style_side(self, agent: MarketAgent, gen, base_side: Side, mid: int) -> Side:
        """行为风格：同一批人里有人追涨、有人抄底、有人跟风，按概率覆盖原方向。"""
        style = agent.style
        target = base_side
        if style == "momentum":
            target = Side.BUY if self._last_return_bps > 0 else Side.SELL
        elif style == "contrarian":
            target = Side.SELL if self._last_return_bps > 0 else Side.BUY
        elif style == "value":
            target = Side.BUY if agent.fundamental >= mid else Side.SELL
        elif style == "herd":
            herd = self.herding_bps()
            if herd != 0:
                target = Side.BUY if herd > 0 else Side.SELL
        elif style == "panic":
            target = Side.SELL if self._last_return_bps < -60 else Side.BUY
        elif style == "confident":
            target = Side.BUY if self._last_return_bps < 60 else Side.SELL
        if target is not base_side and int(gen.integers(0, 100)) < 8:
            return target
        return base_side


    def _fit_order(self, agent: MarketAgent, side: Side, qty: int, mid: int):
        """机构下单前的现实约束：现金、持仓、基本面偏离、新闻强弱。"""
        lot = self.ruleset.lot_size
        price = max(1, mid)
        cash = self.ledger.balance(agent.cash_available)
        held = self.ledger.balance(agent.sec_available)
        gap = (agent.fundamental - price) * 10_000 // price
        news = self.news_tone()
        if side is Side.BUY:
            affordable = (cash * 95 // 100) // price // lot * lot
            qty = min(qty, affordable)
            if gap > 50 or news > 0:
                qty = qty * 11 // 10
            elif gap < -50 or news < 0:
                qty = qty * 8 // 10
        else:
            qty = min(qty, held)
            if gap < -50 or news < 0:
                qty = qty * 11 // 10
            elif gap > 50 or news > 0:
                qty = qty * 8 // 10
        qty = qty // lot * lot
        return side, max(0, qty)

    def _borrow_for(self, agent: MarketAgent, shortfall: int, price: int, qty: int, ts: int, key: str) -> bool:
        if not agent.loan:
            return False
        loan_balance = -self.ledger.balance(agent.loan)
        shares = (
            self.ledger.balance(agent.sec_available)
            + self.ledger.balance(agent.sec_pending)
            + self.ledger.balance(agent.sec_frozen)
            + qty
        )
        position = shares * price
        cap = max(0, agent.initial_shares * FUNDAMENTAL_INITIAL // 2)
        if loan_balance + shortfall > min(position * 70 // 100, cap):
            return False
        self._post(
            "borrow",
            [(agent.loan, -shortfall), (agent.cash_available, shortfall)],
            sim_ms=ts,
            cause=f"{agent.key} 保证金贷款",
            idempotency_key=f"borrow:{self.stock}:{key}",
        )
        return True

    def _borrow_shares(self, agent: MarketAgent, qty: int, ts: int, key: str) -> bool:
        if not agent.short:
            return False
        borrowed = -self.ledger.balance(agent.short)
        if borrowed + qty > agent.initial_shares:
            return False
        self._post(
            "borrow_shares",
            [(agent.short, -qty), (agent.sec_available, qty)],
            sim_ms=ts,
            cause=f"{agent.key} 融券",
            idempotency_key=f"short:{self.stock}:{key}",
        )
        return True

    def _enforce_margins(self, day: date, mid: int) -> None:
        ts = self.calendar.open_ms(day)
        for agent in self.agents():
            if not agent.loan:
                continue
            shares = self.ledger.balance(agent.sec_available) + self.ledger.balance(agent.sec_pending)
            position = shares * mid
            loan = -self.ledger.balance(agent.loan)
            equity = self.ledger.balance(agent.cash_available) + position - loan
            # 下跌之后提高维持比例，逼出更多强平，让坏消息放大成更高的未来波动。
            maintenance = 20 + self.maintenance_bonus + self.risk // 5 + (20 if self._last_return_bps < -150 else 0)
            if position > 0 and equity * 100 < position * maintenance:
                shortfall = position * maintenance // 100 - equity
                if self._last_return_bps < -150:
                    # 连续下跌触发清仓式强平，形成踩踏级联
                    qty = shares
                else:
                    needed = max(self.ruleset.lot_size, shortfall * 100 // max(1, mid))
                    qty = min(shares, needed // self.ruleset.lot_size * self.ruleset.lot_size)
                    qty = max(self.ruleset.lot_size, qty)
                self.place_order(
                    agent.key,
                    Side.SELL,
                    qty,
                    price=max(1, self._round_tick(mid - mid * 30 // 10_000)),
                    client_order_id=f"margin:{day.isoformat()}:{agent.key}",
                    ts=ts,
                    previous_close=mid,
                )

    def adjusted_closes(self, mode: str = "none") -> list[int]:
        """三种口径：none 不复权、backward 后复权、forward 前复权。"""
        if mode not in ("none", "backward", "forward"):
            raise ValueError(f"未知复权口径：{mode}")
        if mode == "none" or not self.adjust_events:
            return list(self.closes)
        output = list(self.closes)
        for day_index, factor in self.adjust_events:
            if factor <= 0:
                continue
            if mode == "backward":
                for index in range(min(day_index, len(output))):
                    output[index] = output[index] * factor
            else:
                for index in range(min(day_index, len(output)), len(output)):
                    output[index] = output[index] // factor
        return output

    def adjust_price(self, day_index: int, price: int, mode: str = "none") -> int:
        """把某一天的价格换算到指定复权口径。"""
        if mode == "none" or not self.adjust_events:
            return price
        output = price
        for split_day, factor in self.adjust_events:
            if factor <= 0:
                continue
            if mode == "backward" and day_index < split_day:
                output *= factor
            elif mode == "forward" and day_index >= split_day:
                output //= factor
        return output

    def _maybe_corporate_actions(self, day: date, price: int) -> None:
        # 拆股：价格过高时按二比一拆分，持仓翻倍、参考价减半，撤掉全部挂单。
        if price >= 50_000:
            for order in self.book.open_orders():
                self.cancel_order(order.order_id, self.calendar.open_ms(day))
            for agent in self.agents():
                for account, tag in ((agent.sec_available, "a"), (agent.sec_pending, "p"), (agent.sec_frozen, "f")):
                    shares = self.ledger.balance(account)
                    if shares > 0:
                        self._post(
                            "split",
                            [(account, shares), (self._issuer, -shares)],
                            sim_ms=self.calendar.open_ms(day),
                            cause=f"{agent.key} 拆股",
                            idempotency_key=f"split:{day.isoformat()}:{agent.key}:{tag}",
                        )
            self.book.apply_corporate_action_price(price // 2)
            self.adjust_events.append((self._day_index, 2))
            self.news.append(
                Disclosure(
                    event_id=-(len(self.news) + 1),
                    publish_day=self._day_index,
                    source=SourceType.OFFICIAL,
                    credibility_bps=9_500,
                    text="公司宣布二比一拆股，持仓翻倍、参考价减半",
                    true_effect_bps=price // 2,
                )
            )
        # 退市：连续三十个交易日收盘价低于两元，只处理极端路径。
        if price < 200:
            self._sub_price_days += 1
        else:
            self._sub_price_days = 0
        if self._sub_price_days >= 30 and not self.delisted:
            self.delisted = True
            for order in self.book.open_orders():
                self.cancel_order(order.order_id, self.calendar.open_ms(day))
            self.news.append(
                Disclosure(
                    event_id=-(len(self.news) + 1),
                    publish_day=self._day_index,
                    source=SourceType.OFFICIAL,
                    credibility_bps=9_500,
                    text="公司连续二十个交易日低于面值，触发退市，交易终止",
                    true_effect_bps=-1,
                )
            )

    def inject_rumor(self, effect_bps: int = -150) -> None:
        self.rumor_sentiment_bps = max(-300, min(300, effect_bps))
        self.news.append(
            Disclosure(
                event_id=-(len(self.news) + 1),
                publish_day=self._day_index,
                source=SourceType.RUMOR,
                credibility_bps=3_000,
                text="市场传闻：公司经营出现重大变化（未经证实）",
                true_effect_bps=0,
            )
        )
        self.causal_log.append({"day": self._day_index, "source": "rumor", "target": "sentiment", "amount": effect_bps})

    def clarify_rumor(self) -> None:
        self.rumor_sentiment_bps = 0
        self._hawkes = 0.0
        self.player_dividends = 0
        self.news.append(
            Disclosure(
                event_id=-(len(self.news) + 1),
                publish_day=self._day_index,
                source=SourceType.OFFICIAL,
                credibility_bps=9_500,
                text="官方澄清：此前的市场传闻不属实",
                true_effect_bps=0,
            )
        )
        self.causal_log.append({"day": self._day_index, "source": "clarification", "target": "sentiment", "amount": 0})

    def _run_opening_auction(self, day: date, reference: int) -> None:
        open_ms = self.calendar.open_ms(day)
        self.book.begin_auction()
        for key in self.agent_keys():
            if key in self._exclude_from_auto:
                continue
            self._agent_order(key, 0, day, open_ms, prefix="auc:")
        events = self.book.uncross(reference, open_ms)
        for event in events:
            if isinstance(event, Trade):
                self._settle(event)
            elif isinstance(event, Cancelled):
                self._unfreeze(event.order_id, event.remaining_qty, open_ms)

    def _pay_dividend(self, day: date, per_share: int) -> None:
        total = 0
        postings: list[tuple[int, int]] = []
        for agent in self.agents():
            shares = (
                self.ledger.balance(agent.sec_available)
                + self.ledger.balance(agent.sec_pending)
                + self.ledger.balance(agent.sec_frozen)
            )
            amount = shares * per_share
            if amount:
                postings.append((agent.cash_available, amount))
                total += amount
                if agent.key == PLAYER:
                    self.player_dividends += amount
                    self.news.append(Disclosure(
                        event_id=-(len(self.news) + 1),
                        publish_day=self._day_index,
                        source=SourceType.OFFICIAL,
                        credibility_bps=9_800,
                        text=f"现金分红到账：每股 {per_share / 100:.2f} 元，按持股比例划入股东账户",
                        true_effect_bps=0,
                    ))
        if not postings or total > self.ledger.balance(self._company_cash):
            return
        postings.append((self._company_cash, -total))
        self._post(
            "dividend",
            postings,
            sim_ms=self.calendar.open_ms(day),
            cause=f"分红 {per_share} 分/股",
            idempotency_key=f"dividend:{day.isoformat()}",
        )

    def trade_gold(self, agent: MarketAgent, qty: int, ts: int, key: str) -> bool:
        """按模型价格买卖黄金。qty 为正买入、为负卖出。"""
        if qty == 0:
            return False
        price = self.gold.price_cents
        amount = abs(qty) * price // 10_000
        if amount <= 0:
            return False
        if qty > 0:
            if self.ledger.balance(agent.cash_available) < amount:
                return False
            self._post(
                "gold_buy",
                [
                    (agent.cash_available, -amount),
                    (self._central, amount),
                    (self._gold_issuer, -qty),
                    (agent.gold, qty),
                ],
                sim_ms=ts,
                cause=f"{agent.key} 买入黄金（模型价）",
                idempotency_key=f"gold:{self.stock}:{key}",
            )
        else:
            held = self.ledger.balance(agent.gold)
            qty = -min(-qty, held)
            if qty == 0:
                return False
            amount = -qty * price // 10_000
            self._post(
                "gold_sell",
                [
                    (agent.gold, qty),
                    (self._gold_issuer, -qty),
                    (self._central, -amount),
                    (agent.cash_available, amount),
                ],
                sim_ms=ts,
                cause=f"{agent.key} 卖出黄金（模型价）",
                idempotency_key=f"gold:{self.stock}:{key}",
            )
        return True

    def trade_bond(self, agent: MarketAgent, qty: int, ts: int, key: str) -> bool:
        """按模型价格买卖债券（面值一万）。qty 为正买入、为负卖出。"""
        if qty == 0:
            return False
        price = self.bond.price()
        amount = abs(qty) * price // 10_000
        if amount <= 0:
            return False
        if qty > 0:
            if self.ledger.balance(agent.cash_available) < amount:
                return False
            self._post(
                "bond_buy",
                [
                    (agent.cash_available, -amount),
                    (self._central, amount),
                    (self._bond_issuer, -qty),
                    (agent.bond, qty),
                ],
                sim_ms=ts,
                cause=f"{agent.key} 买入债券（模型价）",
                idempotency_key=f"bond:{self.stock}:{key}",
            )
        else:
            held = self.ledger.balance(agent.bond)
            qty = -min(-qty, held)
            if qty == 0:
                return False
            amount = -qty * price // 10_000
            self._post(
                "bond_sell",
                [
                    (agent.bond, qty),
                    (self._bond_issuer, -qty),
                    (self._central, -amount),
                    (agent.cash_available, amount),
                ],
                sim_ms=ts,
                cause=f"{agent.key} 卖出债券（模型价）",
                idempotency_key=f"bond:{self.stock}:{key}",
            )
        return True

    def limit_state(self) -> str | None:
        """涨跌停状态：最新价触及当日价格带上下沿时返回 limit_up / limit_down。"""
        if self.ruleset.price_limit_bps is None:
            return None
        price = self.book.last_price()
        if price is None:
            return None
        reference = self.closes[-1] if self.closes else FUNDAMENTAL_INITIAL
        low, high = self.ruleset.price_band(reference)
        if price >= high:
            return "limit_up"
        if price <= low:
            return "limit_down"
        return None

    def session_state(self, utc_ms: int | None = None) -> str:
        moment = self.clock.now_ms if utc_ms is None else utc_ms
        return self.calendar.session_state(moment).value

    def _recent_vol_bps(self) -> int:
        """近五个交易日平均绝对涨跌幅，整数基点，进入决策前已取整。"""
        closes = self.closes[-6:]
        if len(closes) < 2:
            return 30
        moves = [
            abs(closes[i] - closes[i - 1]) * 10_000 // max(1, closes[i - 1])
            for i in range(1, len(closes))
        ]
        return max(1, sum(moves) // len(moves))

    def _round_tick(self, price: int) -> int:
        tick = self.ruleset.tick_size
        return max(tick, price // tick * tick)

    def _settle(self, trade: Trade) -> None:
        buyer = self._agents[trade.buyer]
        seller = self._agents[trade.seller]
        amount = trade.price * trade.qty

        buy_order = self._order_of(trade, trade.buyer)
        sell_order = self._order_of(trade, trade.seller)
        # 手续费按订单累计成交额计算，避免部分成交被重复收取最低佣金。
        buy_order.filled_amount += amount
        new_buy_fee = self.ruleset.fees.commission(buy_order.filled_amount)
        buy_fee = new_buy_fee - buy_order.fee_paid
        buy_order.fee_paid = new_buy_fee

        sell_order.filled_amount += amount
        new_sell_fee = self.ruleset.fees.commission(sell_order.filled_amount)
        sell_fee = new_sell_fee - sell_order.fee_paid
        sell_order.fee_paid = new_sell_fee
        tax = self.ruleset.fees.sell_tax(amount)
        # 极端低价成交时，最低佣金加税可能超过成交额；费用封顶在成交额内，
        # 否则卖方会被扣成负现金，破坏账本不变量。
        if sell_fee + tax > amount:
            tax = min(tax, amount)
            sell_fee = min(sell_fee, amount - tax)

        buy_order.cash_frozen -= amount + buy_fee
        proceeds = amount - sell_fee - tax
        postings = [(buyer.cash_frozen, -(amount + buy_fee))]
        if proceeds:
            postings.append((seller.cash_available, proceeds))
        fee_total = buy_fee + sell_fee + tax
        if fee_total:
            postings.append((self._fees, fee_total))
        self._post(
            "settle_cash",
            postings,
            sim_ms=trade.ts,
            cause=f"成交 {trade.trade_id}",
            idempotency_key=f"settle:cash:{self.stock}:{trade.trade_id}",
        )
        destination = buyer.sec_pending if self.ruleset.t_plus_one else buyer.sec_available
        self._post(
            "settle_sec",
            [(seller.sec_frozen, -trade.qty), (destination, trade.qty)],
            sim_ms=trade.ts,
            cause=f"成交 {trade.trade_id}",
            idempotency_key=f"settle:sec:{self.stock}:{trade.trade_id}",
        )

        for frozen in (buy_order, sell_order):
            frozen.remaining_qty -= trade.qty
            if frozen.remaining_qty == 0:
                self._refund_remaining_cash(frozen, trade.ts)
                del self._frozen[frozen.order_id]
                client = self._frozen_client.pop(frozen.order_id, None)
                if client and "#" in client:
                    parent = client.rsplit("#", 1)[0]
                    if parent in self._icebergs:
                        self._iceberg_child(parent, trade.ts)
        self.trades.append(trade)

    def _order_of(self, trade: Trade, agent_key: str) -> FrozenOrder:
        for order_id in (trade.maker_order_id, trade.taker_order_id):
            frozen = self._frozen.get(order_id)
            if frozen is not None and frozen.agent == agent_key:
                return frozen
        raise GFMSError(f"成交 {trade.trade_id} 找不到 {agent_key} 的冻结订单")

    def _refund_remaining_cash(self, frozen: FrozenOrder, ts: int) -> None:
        if frozen.cash_frozen <= 0:
            return
        agent = self._agents[frozen.agent]
        self.ledger.transfer(
            agent.cash_frozen,
            agent.cash_available,
            frozen.cash_frozen,
            kind="unfreeze_cash",
            sim_ms=ts,
            cause=f"订单完成退还未用冻结 {frozen.order_id}",
            idempotency_key=f"refund_order:{self.stock}:{frozen.order_id}",
        )
        frozen.cash_frozen = 0

    def _unfreeze(self, order_id: int, remaining_qty: int, ts: int) -> None:
        frozen = self._frozen.pop(order_id, None)
        if frozen is None:
            return
        agent = self._agents[frozen.agent]
        remaining_qty = min(int(remaining_qty), frozen.remaining_qty)
        if frozen.side is Side.BUY:
            refund = frozen.cash_frozen
            if refund > 0:
                self.ledger.transfer(
                    agent.cash_frozen,
                    agent.cash_available,
                    refund,
                    kind="unfreeze_cash",
                    sim_ms=ts,
                    cause=f"撤单解冻 {order_id}",
                    idempotency_key=f"unfreeze:{self.stock}:{order_id}",
                )
        elif remaining_qty > 0:
            self.ledger.transfer(
                agent.sec_frozen,
                agent.sec_available,
                remaining_qty,
                kind="unfreeze_sec",
                sim_ms=ts,
                cause=f"撤单解冻 {order_id}",
                idempotency_key=f"unfreeze_sec:{self.stock}:{order_id}",
            )

    def _close_session(self, ts: int) -> None:
        for order in self.book.open_orders():
            for event in self.book.cancel(order.order_id, ts):
                if isinstance(event, Cancelled):
                    self._unfreeze(event.order_id, event.remaining_qty, ts)
        for stop_id in self.book.drain_stops():
            frozen = self._frozen.get(stop_id)
            if frozen is not None:
                self._unfreeze(stop_id, frozen.remaining_qty, ts)
        if self._frozen:
            raise GFMSError(f"收盘后仍有未释放的冻结订单：{sorted(self._frozen)}")
        for agent in self.agents():
            if self.ledger.balance(agent.cash_frozen) != 0 or self.ledger.balance(agent.sec_frozen) != 0:
                raise GFMSError(f"收盘后代理 {agent.key} 仍有冻结余额")

    def _post(
        self,
        kind: str,
        postings: list[tuple[int, int]] | tuple[tuple[int, int], ...],
        *,
        sim_ms: int,
        cause: str,
        idempotency_key: str,
    ):
        """本世界过账入口，同时推进本世界的过账链。

        重复幂等键返回旧交易，不重复入链。
        """
        txn = self.ledger.post(
            kind, postings, sim_ms=sim_ms, cause=cause, idempotency_key=idempotency_key
        )
        if txn.id > self._last_posting_txn_id:
            self._last_posting_txn_id = txn.id
            # 只用本笔内容与本世界前序，不引用全局交易号与 prev_hash：
            # 那两样随跨世界交错变化，会把容器顺序带进单世界摘要。
            body = {
                "prev": self._posting_head,
                "kind": txn.kind,
                "sim_ms": txn.sim_ms,
                "cause": txn.cause,
                "postings": [[posting.account_id, posting.amount] for posting in txn.postings],
                "key": txn.idempotency_key,
            }
            self._posting_head = hashlib.blake2b(encode_canonical(body), digest_size=32).hexdigest()
            for posting in txn.postings:
                self._own_balances[posting.account_id] = (
                    self._own_balances.get(posting.account_id, 0) + posting.amount
                )
        return txn

    def snapshot(self, day: date) -> dict[str, object]:
        return {
            "date": day.isoformat(),
            "day_index": self._day_index,
            "clock_ms": self.clock.now_ms,
            "ruleset": self.ruleset.key,
            "ledger_head": self._posting_head,
            "balances": {str(account_id): self._own_balances.get(account_id, 0)
                         for account_id in sorted(self._own_balances)},
            "book": self.book.snapshot(),
            "last_price": self.book.last_price() if self.book.last_price() is not None else -1,
            "trade_count": len(self.trades),
            "risk": self.risk,
            "event_drift": self.events.daily_drift_bps(),
            "halted": bool(getattr(self, "halted", False)),
            "external_drift": self.exogenous_drift_bps,
            "bond_yield_bps": self.bond.yield_bps,
            "policy_rate_bps": self.macro.state.policy_rate_bps,
            "cpi_published": self.macro.visible("cpi", self._day_index) or 0,
            "earnings_surprise": self.earnings[-1].surprise_bps if self.earnings else 0,
            "delisted": self.delisted,
            "fundamentals": {key: self._agents[key].fundamental for key in sorted(self._agents)},
            "bond_price": self.bond.price(),
            "gold_price": self.gold.price_cents,
            "interventions": self.intervention_count,
            "adjust_events": list(self.adjust_events),
            "vol_memory_bps": self.vol_memory_bps,
            "vol_ratio": self.vol_fast_bps * 100 // max(20, self.vol_slow_bps),
            "sfc_money": self.sfc.money_created - self.sfc.money_destroyed,
            "breaker_count": self.breaker_count,
            "closing_auction_trades": self.closing_auction_trades,
            "news_count": len(self.news),
            "rng": self.rng.light_state(),
        }
