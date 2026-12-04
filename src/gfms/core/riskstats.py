"""风险统计：滚动波动与相关性。

任务书 11.3：不同资产之间的相关性随状态变化，既不恒为一也不恒为零。
这里只做可观测统计，不做预测。
"""

from __future__ import annotations

import math


def returns(closes: list[int]) -> list[float]:
    return [
        closes[i] / closes[i - 1] - 1.0
        for i in range(1, len(closes))
        if closes[i - 1] > 0
    ]


def rolling_vol_bps(closes: list[int], window: int = 20) -> int:
    series = returns(closes[-(window + 1):] if window > 0 else closes)
    if not series:
        return 0
    mean = sum(series) / len(series)
    variance = sum((value - mean) ** 2 for value in series) / max(1, len(series) - 1)
    return int(math.sqrt(variance) * 10_000)


def correlation(a: list[int], b: list[int], window: int = 20) -> float:
    ra = returns(a[-(window + 1):] if window > 0 else a)
    rb = returns(b[-(window + 1):] if window > 0 else b)
    length = min(len(ra), len(rb))
    if length < 3:
        return 0.0
    ra, rb = ra[-length:], rb[-length:]
    mean_a = sum(ra) / length
    mean_b = sum(rb) / length
    cov = sum((x - mean_a) * (y - mean_b) for x, y in zip(ra, rb)) / (length - 1)
    var_a = sum((x - mean_a) ** 2 for x in ra) / (length - 1)
    var_b = sum((y - mean_b) ** 2 for y in rb) / (length - 1)
    if var_a <= 0 or var_b <= 0:
        return 0.0
    return max(-1.0, min(1.0, cov / math.sqrt(var_a * var_b)))


def matrix(named_closes: dict[str, list[int]], window: int = 20) -> dict[str, object]:
    names = sorted(named_closes)
    vols = {name: rolling_vol_bps(named_closes[name], window) for name in names}
    correlations: list[dict[str, object]] = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            correlations.append({
                "a": names[i],
                "b": names[j],
                "value": round(correlation(named_closes[names[i]], named_closes[names[j]], window), 4),
            })
    return {"window": window, "volatility_bps": vols, "correlations": correlations}
