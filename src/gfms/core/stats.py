"""典型事实统计：厚尾、自相关、波动聚集、杠杆效应、量价关系。

只用于分析与验收，不参与世界状态；允许浮点，但不能把结果写回账本或订单。
"""

from __future__ import annotations

import math


def daily_returns(closes: list[int] | tuple[int, ...]) -> list[float]:
    return [
        (closes[i] / closes[i - 1]) - 1.0
        for i in range(1, len(closes))
        if closes[i - 1] > 0
    ]


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def stdev(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mu = mean(values)
    return math.sqrt(sum((v - mu) ** 2 for v in values) / (len(values) - 1))


def excess_kurtosis(values: list[float]) -> float:
    n = len(values)
    if n < 4:
        return 0.0
    mu = mean(values)
    m2 = sum((v - mu) ** 2 for v in values) / n
    m4 = sum((v - mu) ** 4 for v in values) / n
    # 浮点累加会让常数序列出现 1e-36 级别的“伪方差”，按相对尺度视为零。
    if m2 <= (max(abs(mu), 1e-12) * 1e-9) ** 2:
        return 0.0
    return m4 / (m2 * m2) - 3.0


def autocorrelation(values: list[float], lag: int) -> float:
    if lag <= 0 or len(values) <= lag + 2:
        return 0.0
    mu = mean(values)
    denom = sum((v - mu) ** 2 for v in values)
    if denom <= (max(abs(mu), 1e-12) * 1e-9) ** 2 * len(values):
        return 0.0
    numer = sum((values[i] - mu) * (values[i + lag] - mu) for i in range(len(values) - lag))
    return numer / denom


def typical_facts(closes: list[int] | tuple[int, ...], volumes: list[int] | tuple[int, ...]) -> dict[str, float]:
    returns = daily_returns(closes)
    absolute = [abs(r) for r in returns]
    squared = [r * r for r in returns]
    lag1_acf = autocorrelation(absolute, 1) if len(absolute) > 3 else 0.0
    leverage = 0.0
    if len(returns) > 3:
        past = returns[:-1]
        future_vol = [abs(r) for r in returns[1:]]
        mp, mf = mean(past), mean(future_vol)
        sp, sf = stdev(past), stdev(future_vol)
        if sp > 0 and sf > 0:
            cov = sum((p - mp) * (f - mf) for p, f in zip(past, future_vol)) / (len(past) - 1)
            leverage = cov / (sp * sf)
    volume_vol = 0.0
    if len(volumes) >= len(returns) and len(returns) > 3:
        pairs = list(zip(volumes[-len(returns):], absolute))
        xs = [p[0] for p in pairs]
        ys = [p[1] for p in pairs]
        if stdev(xs) > 0 and stdev(ys) > 0:
            mx, my = mean(xs), mean(ys)
            cov = sum((x - mx) * (y - my) for x, y in pairs) / (len(pairs) - 1)
            volume_vol = cov / (stdev(xs) * stdev(ys))
    squared_acf = 0.0
    if len(squared) > 12:
        squared_acf = sum(autocorrelation(squared, lag) for lag in range(1, 11)) / 10.0
    return {
        "days": float(len(returns)),
        "kurtosis": excess_kurtosis(returns),
        "return_acf1": autocorrelation(returns, 1),
        "abs_return_acf1": lag1_acf,
        "leverage": leverage,
        "volume_vol_corr": volume_vol,
        "squared_acf_1_10": squared_acf,
    }
