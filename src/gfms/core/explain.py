"""解释引擎：沿因果链说明一笔成交是怎么发生的。

任务书 10.2：第一层是因果链追溯——沿原因指针从价格变动回溯到订单、代理决策、
事件与政策。这里给出可读链条，不做反事实重跑（那属于第二层）。
"""

from __future__ import annotations

from typing import Any


def explain_trade(world: Any, trade_id: int) -> dict[str, Any]:
    if not 1 <= trade_id <= len(world.trades):
        raise ValueError(f"没有编号为 {trade_id} 的成交")
    trade = world.trades[trade_id - 1]
    maker = world.book.order(trade.maker_order_id)
    chain: list[str] = [
        f"成交 #{trade.trade_id}：{trade.qty} 股以 {trade.price / 100:.2f} 成交，"
        f"买方 {trade.buyer}，卖方 {trade.seller}。",
        f"价格来自撮合：挂单 #{trade.maker_order_id} 先到，吃单 #{trade.taker_order_id} 后到，"
        "按价格优先、时间优先成交，成交价取挂单方价格。",
    ]
    if maker is not None:
        chain.append(f"挂单当时剩余 {maker.qty} 股，价位 {maker.price / 100:.2f}。")

    ledger = getattr(world, "ledger", None)
    if ledger is not None:
        cause = f"成交 {trade.trade_id}"
        postings = [t for t in ledger.journal() if t.cause == cause]
        for txn in postings:
            chain.append(f"结算过账：{txn.kind}，涉及 {len(txn.postings)} 个账户，借贷平衡。")

    events = [e for e in getattr(world, "events", None).active] if getattr(world, "events", None) else []
    if events:
        descriptions = "；".join(
            f"{e.prototype_key}（冲击 {e.effect_bps} 个基点，剩余 {e.remaining_days} 天）" for e in events
        )
        chain.append(f"同期活跃事件：{descriptions}，通过基本面漂移影响代理报价。")

    causal = getattr(world, "causal_log", None)
    if causal:
        recent = [item for item in causal if item["day"] <= getattr(world, "_day_index", 10**9)][-5:]
        if recent:
            steps = "；".join(
                f"第 {item['day'] + 1} 日 {item['source']} → {item['target']}，{item['amount']:+d} 个基点"
                for item in recent
            )
            chain.append(f"传导记录：{steps}。")

    macro = getattr(world, "macro", None)
    if macro is not None:
        chain.append(
            f"宏观背景：政策利率 {macro.state.policy_rate_bps / 100:.2f}%，"
            f"通胀 {macro.state.inflation_bps / 100:.2f}%，失业率 {macro.state.unemployment_bps / 100:.2f}%。"
        )

    news = getattr(world, "news", [])
    if news:
        latest = news[-1]
        chain.append(f"最近披露：{latest.text}（来源 {latest.source.value}，可信度 {latest.credibility_bps / 100:.0f}%）。")

    return {
        "trade_id": trade.trade_id,
        "causal": [
            {
                "day": item["day"],
                "date": world.trading_dates(item["day"] + 1)[-1].isoformat(),
                "source": item["source"],
                "target": item["target"],
                "amount": item["amount"],
            }
            for item in (getattr(world, "causal_log", []) or [])[-10:]
        ],
        "price": trade.price,
        "qty": trade.qty,
        "buyer": trade.buyer,
        "seller": trade.seller,
        "chain": chain,
        "note": "这是因果链追溯，不是反事实归因；贡献分解需要分叉重跑。",
    }
