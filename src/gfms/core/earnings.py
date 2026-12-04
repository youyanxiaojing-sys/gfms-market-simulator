"""财报与分析师的预期差。

任务书 5.4：公司按季度发布财报，财报相对分析师一致预期产生“意外”，
意外与业绩指引一起进入投资者信念。首期把整个市场当作一个上市公司集合体。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class EarningsReport:
    quarter: int
    actual_bps: int       # 本季盈利同比，基点
    consensus_bps: int    # 分析师一致预期
    surprise_bps: int     # 意外 = 实际 - 预期

    def headline(self) -> str:
        sign = "超预期" if self.surprise_bps >= 0 else "不及预期"
        return f"季度盈利 {self.actual_bps / 100:.2f}%，分析师预期 {self.consensus_bps / 100:.2f}%，{sign} {abs(self.surprise_bps) / 100:.2f} 个百分点"


def make_report(quarter: int, previous_actual_bps: int, noise_bps: int, bias_bps: int) -> EarningsReport:
    """实际值与一致预期各自带噪声，分析师有系统性偏差。"""
    actual = previous_actual_bps + noise_bps
    consensus = previous_actual_bps + bias_bps
    return EarningsReport(quarter, actual, consensus, actual - consensus)
