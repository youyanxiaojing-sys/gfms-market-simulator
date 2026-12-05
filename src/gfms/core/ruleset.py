"""交易所规则集：制度即数据。

任务书 6.1：每个市场的规则集是带版本的数据，不同市场各自配置，禁止互相套用。
阶段一先落地四套最小规则集（美式、A 股式、日本式、欧式），只覆盖阶段一用到的字段：
交易单位、最小报价单位、涨跌幅限制、卖出限制、费用与税、交易时段。

未能核验的制度细节在 sources 里标注“待确认”，并按保守简化处理。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .calendar import SessionSpec


@dataclass(frozen=True, slots=True)
class FeeSchedule:
    """费用以最小货币单位计，比例用基点表示。"""

    commission_bps: int = 0
    min_commission: int = 0
    sell_tax_bps: int = 0

    def commission(self, amount: int) -> int:
        if amount <= 0 or self.commission_bps == 0:
            return 0
        return max(self.min_commission, amount * self.commission_bps // 10_000)

    def sell_tax(self, amount: int) -> int:
        if amount <= 0 or self.sell_tax_bps == 0:
            return 0
        return amount * self.sell_tax_bps // 10_000


@dataclass(frozen=True, slots=True)
class Ruleset:
    key: str
    name: str
    currency: str
    lot_size: int
    tick_size: int
    price_limit_bps: int | None
    t_plus_one: bool
    fees: FeeSchedule
    sessions: tuple[SessionSpec, ...]
    # 熔断阈值：单日内相对前收盘的波动达到该基点后暂停交易，零表示不启用。
    circuit_breaker_bps: int = 0
    closing_auction: bool = False
    sources: tuple[str, ...] = field(default_factory=tuple)
    notes: str = ""

    def is_valid_quantity(self, qty: int) -> bool:
        return qty > 0 and qty % self.lot_size == 0

    def is_valid_price(self, price: int) -> bool:
        return price > 0 and price % self.tick_size == 0

    def price_band(self, previous_close: int) -> tuple[int, int]:
        """返回（跌停价, 涨停价）。没有涨跌幅限制时返回 (0, 极大值)。"""
        if self.price_limit_bps is None:
            return (0, 1 << 62)
        low = previous_close * (10_000 - self.price_limit_bps) // 10_000
        high = previous_close * (10_000 + self.price_limit_bps) // 10_000
        low = max(self.tick_size, low // self.tick_size * self.tick_size)
        high = max(low + self.tick_size, high // self.tick_size * self.tick_size)
        return (low, high)


US = Ruleset(
    key="US",
    name="美式规则集",
    currency="USD",
    lot_size=1,
    tick_size=1,
    price_limit_bps=None,
    t_plus_one=False,
    fees=FeeSchedule(commission_bps=0, min_commission=0, sell_tax_bps=0),
    sessions=(SessionSpec("09:30", "16:00"),),
    circuit_breaker_bps=500,
    sources=("阶段一简化：连续竞价、无涨跌幅、T+0；LULD 式熔断按百分之五简化",),
    notes="零佣金按零售经纪商常见形态简化；交易所费用未计入。",
)

CN = Ruleset(
    key="CN",
    name="A 股式规则集",
    currency="CNY",
    lot_size=100,
    tick_size=1,
    price_limit_bps=1_000,
    t_plus_one=True,
    fees=FeeSchedule(commission_bps=3, min_commission=500, sell_tax_bps=5),
    sessions=(SessionSpec("09:30", "11:30"), SessionSpec("13:00", "15:00")),
    closing_auction=False,  # 默认关闭：集中撮合会压低波动聚集，需要时在内容包里打开
    sources=(
        "整手 100 股、±10% 涨跌幅、T+1：待以交易所规则原文复核（阶段一待确认）",
        "印花税 0.05%（卖出单边，2023-08-28 起减半）",
        "佣金按 0.03%、最低 5 元简化，实际费率因券商而异",
    ),
    notes="集合竞价、ST 股 ±5%、科创板 ±20% 等未纳入。",
)

JP = Ruleset(
    key="JP",
    name="日本式规则集",
    currency="JPY",
    lot_size=100,
    tick_size=1,
    price_limit_bps=1_000,
    t_plus_one=False,
    fees=FeeSchedule(commission_bps=3, min_commission=0, sell_tax_bps=0),
    sessions=(SessionSpec("09:00", "11:30"), SessionSpec("12:30", "15:00")),
    sources=("报价单位随价格分档、涨跌幅按基准价分档：待确认，此处统一简化为 1 日元与 ±10%",),
    notes="日元无小数位，最小单位即 1 日元。",
)

EU = Ruleset(
    key="EU",
    name="欧式规则集",
    currency="EUR",
    lot_size=1,
    tick_size=1,
    price_limit_bps=None,
    t_plus_one=False,
    fees=FeeSchedule(commission_bps=3, min_commission=0, sell_tax_bps=0),
    sessions=(SessionSpec("08:00", "16:30"),),
    sources=("连续竞价与波动中断：阶段一简化为连续竞价，无涨跌幅",),
    notes="欧洲各交易所时段差异较大，08:00-16:30 为示意值。",
)

RULESETS = {ruleset.key: ruleset for ruleset in (US, CN, JP, EU)}
