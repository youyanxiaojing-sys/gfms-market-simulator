"""K 线与指数：由成交确定性生成，不读墙钟、不引入随机。

任务书 6.8：逐笔成交是权威数据，分钟线与日线都由成交确定性生成。
"""

from __future__ import annotations

from dataclasses import dataclass

from .calendar import TradingCalendar
from .matching import Trade


@dataclass(frozen=True, slots=True)
class Bar:
    start_ms: int
    open: int
    high: int
    low: int
    close: int
    volume: int
    trades: int


def aggregate(trades: list[Trade] | tuple[Trade, ...], period_ms: int) -> list[Bar]:
    """按固定周期聚合成交。输入必须按时间有序。"""
    if period_ms <= 0:
        raise ValueError("周期必须为正")
    bars: list[Bar] = []
    current_start: int | None = None
    open_price = high = low = close = volume = count = 0
    for trade in trades:
        start = trade.ts // period_ms * period_ms
        if current_start is None:
            current_start = start
        if start != current_start:
            bars.append(Bar(current_start, open_price, high, low, close, volume, count))
            current_start = start
            volume = count = 0
        price = trade.price
        if count == 0:
            open_price = high = low = close = price
        else:
            high = max(high, price)
            low = min(low, price)
            close = price
        volume += trade.qty
        count += 1
    if current_start is not None:
        bars.append(Bar(current_start, open_price, high, low, close, volume, count))
    return bars


def daily_bars(trades: list[Trade] | tuple[Trade, ...], calendar: TradingCalendar) -> list[Bar]:
    """按交易日聚合。日界按交易所本地日期，而不是 UTC。"""
    bars: list[Bar] = []
    current_day: str | None = None
    open_price = high = low = close = volume = count = 0
    start_ms = 0
    for trade in trades:
        day = calendar.local_date(trade.ts).isoformat()
        if current_day is None:
            current_day = day
            start_ms = calendar.open_ms(calendar.local_date(trade.ts))
        if day != current_day:
            bars.append(Bar(start_ms, open_price, high, low, close, volume, count))
            current_day = day
            start_ms = calendar.open_ms(calendar.local_date(trade.ts))
            count = 0
            volume = 0
        price = trade.price
        if count == 0:
            open_price = high = low = close = price
        else:
            high = max(high, price)
            low = min(low, price)
            close = price
        volume += trade.qty
        count += 1
    if current_day is not None:
        bars.append(Bar(start_ms, open_price, high, low, close, volume, count))
    return bars


def index_levels(closes: list[int] | tuple[int, ...], base: int = 1_000) -> list[int]:
    """单资产指数：首日定为基点，之后按价格比例缩放，保持整数。"""
    if not closes:
        return []
    anchor = closes[0]
    if anchor <= 0:
        raise ValueError("指数基期价格必须为正")
    return [base * price // anchor for price in closes]
