"""朴素撮合参考实现，只用于差分测试。

刻意写得慢而直白：每次从全部挂单里线性扫描出最优对手单，
不复用任何索引结构。它不追求性能，只作为 OrderBook 的黄金对照。
"""

from __future__ import annotations

from .matching import (
    Accepted,
    Cancelled,
    Event,
    OrderRequest,
    RejectReason,
    Rejected,
    RestingOrder,
    Side,
    Trade,
)


class NaiveOrderBook:
    def __init__(self) -> None:
        self._active: list[RestingOrder] = []
        self._next_order_id = 1
        self._next_trade_id = 1
        self._seq = 0
        self._last_price: int | None = None
        self._seen_clients: set[str] = set()

    def submit(self, request: OrderRequest, ts: int) -> list[Event]:
        events: list[Event] = []
        if request.client_order_id in self._seen_clients:
            return [Rejected(request.client_order_id, RejectReason.DUPLICATE_CLIENT_ID, ts)]
        if request.qty <= 0:
            return [Rejected(request.client_order_id, RejectReason.INVALID, ts)]
        is_market = request.price is None
        if is_market:
            if request.protection_price is None or request.protection_price <= 0:
                return [Rejected(request.client_order_id, RejectReason.INVALID, ts)]
            effective = int(request.protection_price)
        else:
            if request.price <= 0:
                return [Rejected(request.client_order_id, RejectReason.INVALID, ts)]
            effective = int(request.price)

        order_id = self._next_order_id
        self._next_order_id += 1
        self._seen_clients.add(request.client_order_id)
        self._seq += 1
        incoming = RestingOrder(order_id, request.client_order_id, request.account, Side(request.side), effective, int(request.qty), self._seq)
        events.append(
            Accepted(order_id, incoming.client_order_id, incoming.account, incoming.side, effective, incoming.qty, is_market, ts)
        )

        while incoming.qty > 0:
            maker = self._best(incoming.side)
            if maker is None:
                break
            if incoming.side is Side.BUY and maker.price > incoming.price:
                break
            if incoming.side is Side.SELL and maker.price < incoming.price:
                break
            if maker.account == incoming.account:
                self._active.remove(maker)
                events.append(Cancelled(maker.order_id, maker.client_order_id, maker.account, maker.side, maker.qty, "self_trade", ts))
                continue
            qty = min(maker.qty, incoming.qty)
            trade_id = self._next_trade_id
            self._next_trade_id += 1
            buyer = incoming.account if incoming.side is Side.BUY else maker.account
            seller = incoming.account if incoming.side is Side.SELL else maker.account
            events.append(Trade(trade_id, maker.order_id, incoming.order_id, buyer, seller, maker.price, qty, ts))
            self._last_price = maker.price
            maker.qty -= qty
            incoming.qty -= qty
            if maker.qty == 0:
                self._active.remove(maker)

        if incoming.qty > 0:
            if is_market:
                events.append(Cancelled(order_id, incoming.client_order_id, incoming.account, incoming.side, incoming.qty, "market_remainder", ts))
            else:
                self._active.append(incoming)
        return events

    def cancel(self, order_id: int, ts: int) -> list[Event]:
        for resting in self._active:
            if resting.order_id == order_id:
                self._active.remove(resting)
                return [Cancelled(resting.order_id, resting.client_order_id, resting.account, resting.side, resting.qty, "cancelled", ts)]
        return [Rejected(f"cancel:{order_id}", RejectReason.UNKNOWN_ORDER, ts)]

    def _best(self, incoming_side: Side) -> RestingOrder | None:
        opposite = incoming_side.opposite
        if incoming_side is Side.BUY:
            best: RestingOrder | None = None
            for order in self._active:
                if order.side is not opposite:
                    continue
                if best is None or (order.price, order.arrival) < (best.price, best.arrival):
                    best = order
            return best
        best = None
        for order in self._active:
            if order.side is not opposite:
                continue
            if best is None or (-order.price, order.arrival) < (-best.price, best.arrival):
                best = order
        return best

    def open_orders(self) -> tuple[RestingOrder, ...]:
        return tuple(sorted(self._active, key=lambda o: o.order_id))

    def last_price(self) -> int | None:
        return self._last_price
