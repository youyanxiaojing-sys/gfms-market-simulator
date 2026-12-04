"""黄金：没有订单簿的资产，价格是明确的模型价格（I2）。

任务书 4.5 要求系统能产生“加息通常压制黄金，但加息已被充分预期、同期避险上升时黄金仍可能上涨”
这类多通道结果。所以金价由三个可解释的通道合成，每个通道的贡献都留痕，供解释引擎引用：

- 实际利率通道：实际利率（政策利率减通胀）高于中性水平时压金价，低于时抬金价。
- 预期差通道：只有超出市场预期的那部分加息才压金价；已被充分预期的加息几乎无影响。
- 避险通道：世界风险偏好越高，金价越受支撑。

价格只写进世界状态与摘要，绝不写成股票成交价。
"""

from __future__ import annotations

from dataclasses import dataclass, field

NEUTRAL_REAL_RATE_BPS = 100


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


@dataclass(slots=True)
class GoldModel:
    price_cents: int = 20_000_000       # 每单位金价，最小单位（每单位 20 万元）
    expected_rate_bps: int = 300        # 市场已经计入的预期政策利率
    min_price: int = 1_000
    max_price: int = 100_000_000
    last_factors: list[dict[str, int | str]] = field(default_factory=list)

    def is_model_price(self) -> bool:
        return True

    def advance(self, policy_rate_bps: int, inflation_bps: int, risk: int) -> int:
        """按日更新模型价格，返回新的整数价格。"""
        real_rate = policy_rate_bps - inflation_bps
        rate_delta = -(real_rate - NEUTRAL_REAL_RATE_BPS) * 2
        surprise = policy_rate_bps - self.expected_rate_bps
        surprise_delta = -surprise * 4
        haven_delta = max(0, risk - 60) * 3
        total = _clamp(rate_delta + surprise_delta + haven_delta, -500, 500)
        # 预期逐步向现实靠拢：下一次同样的利率不再算作意外。
        self.expected_rate_bps = self.expected_rate_bps + (policy_rate_bps - self.expected_rate_bps) // 2
        self.last_factors = [
            {"channel": "实际利率", "bps": rate_delta,
             "note": f"实际利率 {real_rate / 100:.2f}%，中性 {NEUTRAL_REAL_RATE_BPS / 100:.2f}%"},
            {"channel": "预期差", "bps": surprise_delta,
             "note": f"政策利率较预期 {surprise:+d} 个基点"},
            {"channel": "避险需求", "bps": haven_delta,
             "note": f"风险偏好 {risk}"},
        ]
        self.price_cents = _clamp(self.price_cents * (10_000 + total) // 10_000,
                                  self.min_price, self.max_price)
        return self.price_cents

    def explain(self) -> dict[str, object]:
        """给学习者看的通道分解，正文来自模型状态而不是事后编故事。"""
        parts = [f"{item['channel']} {int(item['bps']) / 100:+.2f}%（{item['note']}）"
                 for item in self.last_factors]
        return {
            "price": self.price_cents,
            "is_model_price": True,
            "factors": list(self.last_factors),
            "text": "金价变动来自：" + "；".join(parts) + "。" if parts else "本日无金价变动记录。",
        }
