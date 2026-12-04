"""债券与收益率：首期是模型价格，不是撮合价格。

任务书 I2：尚无订单簿的资产必须明确标注为“模型价格”。债券价格由收益率与久期按整数近似计算，
价格变化进入世界摘要，但绝不写成成交价。
"""

from __future__ import annotations

from dataclasses import dataclass

FACE = 10_000  # 面值一万（最小单位）


@dataclass(slots=True)
class BondModel:
    yield_bps: int = 300       # 年化收益率，基点
    duration_years: int = 5    # 久期近似，整数年
    min_yield_bps: int = 10
    max_yield_bps: int = 2_000

    def price(self) -> int:
        """面值一万的整数近似价格：简单久期贴现。"""
        denominator = 10_000 + self.yield_bps * self.duration_years
        return FACE * 10_000 // max(1, denominator)

    def advance(self, shock_bps: int) -> int:
        updated = self.yield_bps + int(shock_bps)
        self.yield_bps = max(self.min_yield_bps, min(self.max_yield_bps, updated))
        return self.price()

    def is_model_price(self) -> bool:
        return True
