"""交易复盘：用统计事实指出行为偏差，不说教。

任务书 10.5：识别处置效应、过度交易、追涨杀跌、持仓过度集中，
用统计事实呈现而不是讲道理。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PlayerTrade:
    day_index: int
    side: str      # "buy" 或 "sell"
    price: int
    qty: int


def _moving_average(closes: list[int], index: int, window: int = 5) -> int:
    start = max(0, index - window + 1)
    window_values = closes[start : index + 1]
    return sum(window_values) // max(1, len(window_values))


def review(trades: list[PlayerTrade], closes: list[int], capital: int = 0) -> dict[str, object]:
    if not trades:
        return {"trades": 0, "flags": [], "note": "这一局还没有交易记录。"}

    days = max(1, len(closes))
    chase = 0
    panic = 0
    for trade in trades:
        index = min(max(trade.day_index, 0), len(closes) - 1)
        if not closes:
            break
        average = _moving_average(closes, index)
        if trade.side == "buy" and trade.price * 10_000 > average * 10_100:
            chase += 1
        if trade.side == "sell" and trade.price * 10_000 < average * 9_900:
            panic += 1

    gain_sells = loss_sells = 0
    average_cost = 0
    bought = 0
    for trade in sorted(trades, key=lambda item: item.day_index):
        if trade.side == "buy":
            total_cost = average_cost * bought + trade.price * trade.qty
            bought += trade.qty
            average_cost = total_cost // max(1, bought)
        elif average_cost:
            if trade.price > average_cost:
                gain_sells += 1
            else:
                loss_sells += 1

    flags: list[str] = []
    if len(trades) / days > 0.5:
        flags.append(f"交易 {len(trades)} 笔，平均每个交易日 {len(trades) / days:.2f} 笔，属于过度交易（买卖太频繁，手续费和税会悄悄吃掉你的利润）")
    if chase:
        flags.append(f"{chase} 笔买入发生在价格高于五日均线 1% 以上，接近追涨（价格已经涨高时追着买，容易买在短期高点）")
    if panic:
        flags.append(f"{panic} 笔卖出发生在价格低于五日均线 1% 以下，接近杀跌（价格已经跌深时恐慌卖出，容易卖在短期低点）")
    if gain_sells and loss_sells and gain_sells * 10 > (gain_sells + loss_sells) * 6:
        flags.append(f"{gain_sells} 笔卖出在成本之上、{loss_sells} 笔在成本之下，倾向卖出盈利单、留下亏损单（这是处置效应：赚一点就急着卖、亏了却死扛不卖）")
    largest = max((trade.price * trade.qty for trade in trades), default=0)
    if capital and largest * 100 > capital * 30:
        flags.append(f"单笔最大订单约占总权益的 {largest * 100 // capital}%，仓位偏集中（把太多钱押在一只股票上，跌一次就伤筋动骨）")
    if not flags:
        flags.append("没有明显的追涨杀跌或过度交易迹象，做得不错")

    return {
        "trades": len(trades),
        "days": days,
        "chase_buys": chase,
        "panic_sells": panic,
        "flags": flags,
        "note": "这些是统计事实，不评价对错；同一笔交易在不同路径下结果可能完全不同。",
    }
