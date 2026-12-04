"""市场状态标签：由可观测统计量计算，不写死剧本。

任务书 6.5：牛市、熊市、震荡、高波动、低流动性等标签由滚动波动率分位、
回撤、价差与深度算出来，展示给学习者。
"""

from __future__ import annotations


def _returns(closes: list[int]) -> list[float]:
    return [
        closes[i] / closes[i - 1] - 1.0
        for i in range(1, len(closes))
        if closes[i - 1] > 0
    ]


def _stdev(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return (sum((v - mean) ** 2 for v in values) / (len(values) - 1)) ** 0.5


def classify(closes: list[int], book_depth: int = 0) -> dict[str, object]:
    labels: list[str] = []
    if len(closes) < 6:
        return {"trend": "未知", "volatility": "未知", "liquidity": "未知",
                "drawdown_bps": 0, "labels": ["样本不足"]}

    window = closes[-20:]
    average = sum(window) / len(window)
    last = closes[-1]
    change = (last - average) / average if average else 0.0
    if change > 0.03:
        trend = "上涨"
    elif change < -0.03:
        trend = "下跌"
    else:
        trend = "震荡"

    returns = _returns(closes[-21:])
    volatility = _stdev(returns)
    long_run = _stdev(_returns(closes))
    if long_run > 0 and volatility > long_run * 1.5:
        vol_label = "高波动"
    elif long_run > 0 and volatility < long_run * 0.6:
        vol_label = "低波动"
    else:
        vol_label = "波动正常"

    peak = max(closes)
    drawdown_bps = (last - peak) * 10_000 // max(1, peak)

    liquidity = "流动性正常"
    if book_depth <= 0:
        liquidity = "缺乏报价"
    elif book_depth < 2_000:
        liquidity = "流动性偏薄"

    labels = [trend, vol_label]
    if drawdown_bps <= -2_000:
        labels.append("深度回撤")
    if liquidity != "流动性正常":
        labels.append(liquidity)

    return {
        "trend": trend,
        "volatility": vol_label,
        "liquidity": liquidity,
        "drawdown_bps": drawdown_bps,
        "labels": labels,
    }
