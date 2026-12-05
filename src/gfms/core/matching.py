"""最小撮合引擎。

I2：价格只能由撮合产生。引擎内部只用整数（价格最小报价单位、整股数量）。

阶段零支持：限价单、市价单（实现为带保护价的可成交限价，剩余即撤）、撤单。
规则：价格优先、时间优先、部分成交、自成交防范（撤销挂单方）、成交回报。
集合竞价、涨跌停、T+1 等规则集引擎放到阶段一。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import Enum


class Side(str, Enum):
    BUY = "buy"
    SELL = "sell"

    @property
    def opposite(self) -> "Side":
        return Side.SELL if self is Side.BUY else Side.BUY


class RejectReason(str, Enum):
    INVALID = "invalid"
    INSUFFICIENT_LIQUIDITY = "insufficient_liquidity"
    DUPLICATE_CLIENT_ID = "duplicate_client_id"
    UNKNOWN_ORDER = "unknown_order"
    NOT_MARKETABLE = "not_marketable"
    CIRCUIT_BREAKER = "circuit_breaker"


# ---------- 输入 ----------


@dataclass(frozen=True, slots=True)
class OrderRequest:
    client_order_id: str
    account: str
    side: Side
    qty: int
    price: int | None = None          # 限价；市价时为 None
    protection_price: int | None = None  # 市价保护价，必填于市价单
    order_type: str = "limit"         # limit / market / ioc / fok / stop


# ---------- 输出事件 ----------


@dataclass(frozen=True, slots=True)
class Accepted:
    order_id: int
    client_order_id: str
    account: str
    side: Side
    price: int
    qty: int
    is_market: bool
    ts: int


@dataclass(frozen=True, slots=True)
class Rejected:
    client_order_id: str
    reason: RejectReason
    ts: int


@dataclass(frozen=True, slots=True)
class Trade:
    trade_id: int
    maker_order_id: int
    taker_order_id: int
    buyer: str
    seller: str
    price: int
    qty: int
    ts: int


@dataclass(frozen=True, slots=True)
class Cancelled:
    order_id: int
    client_order_id: str
    account: str
    side: Side
    remaining_qty: int
    reason: str
    ts: int


Event = Accepted | Rejected | Trade | Cancelled


@dataclass(slots=True)
class RestingOrder:
    order_id: int
    client_order_id: str
    account: str
    side: Side
    price: int
    qty: int
    arrival: int


class OrderBook:
    """单只股票的限价订单簿，价格优先 + 时间优先。"""

    def __init__(self) -> None:
        self._bids: dict[int, deque[RestingOrder]] = {}
        self._asks: dict[int, deque[RestingOrder]] = {}
        self._bid_prices: list[int] = []  # 升序，最优买价在末尾
        self._ask_prices: list[int] = []  # 升序，最优卖价在开头
        self._orders: dict[int, RestingOrder] = {}
        self._next_order_id = 1
        self._next_trade_id = 1
        self._seq = 0
        self._last_price: int | None = None
        self._seen_clients: dict[str, int] = {}
        self._stops: dict[int, RestingOrder] = {}
        self._auction = False
        self._auction_orders: list[RestingOrder] = []

    # ---------- 公共接口 ----------

    @property
    def next_order_id(self) -> int:
        return self._next_order_id

    def drain_stops(self) -> list[int]:
        ids = sorted(self._stops)
        self._stops.clear()
        return ids

    def begin_auction(self) -> None:
        self._auction = True

    def _auction_submit(self, incoming: RestingOrder, ts: int) -> list[Event]:
        self._auction_orders.append(incoming)
        self._orders[incoming.order_id] = incoming
        return [Accepted(incoming.order_id, incoming.client_order_id, incoming.account, incoming.side,
                         incoming.price, incoming.qty, False, ts)]

    def uncross(self, reference_price: int, ts: int) -> list[Event]:
        """集合竞价：按最大成交量、最小不平衡、最接近参考价确定单一成交价。"""
        self._auction = False
        events: list[Event] = []
        orders = sorted(self._auction_orders, key=lambda o: (o.price, o.arrival))
        self._auction_orders = []
        if not orders:
            return events
        candidates = sorted({order.price for order in orders})
        best: tuple[int, int, int] | None = None  # (-成交量, 不平衡, 与参考价距离)
        clearing = candidates[0]
        for price in candidates:
            demand = sum(o.qty for o in orders if o.side is Side.BUY and o.price >= price)
            supply = sum(o.qty for o in orders if o.side is Side.SELL and o.price <= price)
            volume, imbalance = min(demand, supply), abs(demand - supply)
            key = (-volume, imbalance, abs(price - reference_price))
            if best is None or key < best:
                best, clearing = key, price
        if best is None or best[0] == 0:
            for order in orders:
                self._orders.pop(order.order_id, None)
                events.append(Cancelled(order.order_id, order.client_order_id, order.account, order.side,
                                        order.qty, "auction_no_fill", ts))
            return events

        buyers = [o for o in orders if o.side is Side.BUY and o.price >= clearing]
        sellers = [o for o in orders if o.side is Side.SELL and o.price <= clearing]
        buyers.sort(key=lambda o: (-o.price, o.arrival))
        sellers.sort(key=lambda o: (o.price, o.arrival))
        i = j = 0
        while i < len(buyers) and j < len(sellers):
            buyer, seller = buyers[i], sellers[j]
            if buyer.account == seller.account:
                # 集合竞价同样禁止自成交
                events.append(Cancelled(buyer.order_id, buyer.client_order_id, buyer.account, buyer.side,
                                        buyer.qty, "self_trade", ts))
                events.append(Cancelled(seller.order_id, seller.client_order_id, seller.account, seller.side,
                                        seller.qty, "self_trade", ts))
                buyer.qty = 0
                seller.qty = 0
                i += 1
                j += 1
                continue
            qty = min(buyer.qty, seller.qty)
            if qty <= 0:
                break
            trade_id = self._next_trade_id
            self._next_trade_id += 1
            events.append(Trade(trade_id, seller.order_id, buyer.order_id, buyer.account, seller.account,
                                clearing, qty, ts))
            self._last_price = clearing
            buyer.qty -= qty
            seller.qty -= qty
            if buyer.qty == 0:
                i += 1
            if seller.qty == 0:
                j += 1

        for order in orders:
            self._orders.pop(order.order_id, None)
            if order.qty <= 0:
                continue
            rests = (order.side is Side.BUY and order.price > clearing) or (
                order.side is Side.SELL and order.price < clearing
            )
            if rests:
                self._rest(order)
            else:
                events.append(Cancelled(order.order_id, order.client_order_id, order.account, order.side,
                                        order.qty, "auction_remainder", ts))
        return events

    def stop_count(self) -> int:
        return len(self._stops)

    def last_price(self) -> int | None:
        return self._last_price

    def best_bid(self) -> int | None:
        return self._bid_prices[-1] if self._bid_prices else None

    def best_ask(self) -> int | None:
        return self._ask_prices[0] if self._ask_prices else None

    def order(self, order_id: int) -> RestingOrder | None:
        return self._orders.get(order_id)

    def open_orders(self) -> tuple[RestingOrder, ...]:
        return tuple(self._orders[i] for i in sorted(self._orders))

    def submit(self, request: OrderRequest, ts: int) -> list[Event]:
        """提交订单，返回有序事件流。"""
        events: list[Event] = []
        if request.client_order_id in self._seen_clients:
            return [Rejected(request.client_order_id, RejectReason.DUPLICATE_CLIENT_ID, ts)]
        if request.qty <= 0:
            return [Rejected(request.client_order_id, RejectReason.INVALID, ts)]

        order_type = request.order_type or ("market" if request.price is None else "limit")
        if order_type not in ("limit", "market", "ioc", "fok", "stop"):
            return [Rejected(request.client_order_id, RejectReason.INVALID, ts)]
        is_market = order_type == "market" or request.price is None
        if order_type == "stop":
            if request.price is None or request.price <= 0:
                return [Rejected(request.client_order_id, RejectReason.INVALID, ts)]
            stop_id = self._next_order_id
            self._next_order_id += 1
            self._seen_clients[request.client_order_id] = stop_id
            self._seq += 1
            stop = RestingOrder(stop_id, request.client_order_id, request.account, Side(request.side),
                                int(request.price), int(request.qty), self._seq)
            self._stops[stop_id] = stop
            return [Accepted(stop_id, request.client_order_id, request.account, Side(request.side),
                             int(request.price), int(request.qty), False, ts)]
        if is_market:
            if request.protection_price is None or request.protection_price <= 0:
                return [Rejected(request.client_order_id, RejectReason.INVALID, ts)]
            effective_price = int(request.protection_price)
        else:
            if request.price <= 0:
                return [Rejected(request.client_order_id, RejectReason.INVALID, ts)]
            effective_price = int(request.price)

        if order_type == "fok":
            fillable = self._fillable(Side(request.side), effective_price)
            if fillable < int(request.qty):
                return [Rejected(request.client_order_id, RejectReason.INSUFFICIENT_LIQUIDITY, ts)]

        order_id = self._next_order_id
        self._next_order_id += 1
        self._seen_clients[request.client_order_id] = order_id
        self._seq += 1
        incoming = RestingOrder(
            order_id=order_id,
            client_order_id=request.client_order_id,
            account=request.account,
            side=Side(request.side),
            price=effective_price,
            qty=int(request.qty),
            arrival=self._seq,
        )
        events.append(
            Accepted(
                order_id=order_id,
                client_order_id=incoming.client_order_id,
                account=incoming.account,
                side=incoming.side,
                price=effective_price,
                qty=incoming.qty,
                is_market=is_market,
                ts=ts,
            )
        )

        if self._auction:
            return self._auction_submit(incoming, ts)
        self._match(incoming, events, ts)

        if incoming.qty > 0:
            if is_market or order_type == "ioc":
                events.append(
                    Cancelled(order_id, incoming.client_order_id, incoming.account, incoming.side, incoming.qty, "market_remainder", ts)
                )
            else:
                self._rest(incoming)
        return events

    def _fillable(self, side: Side, price: int) -> int:
        total = 0
        if side is Side.BUY:
            for level in self._ask_prices:
                if level > price:
                    break
                total += sum(order.qty for order in self._asks[level])
        else:
            for level in reversed(self._bid_prices):
                if level < price:
                    break
                total += sum(order.qty for order in self._bids[level])
        return total

    def _check_stops(self, events: list[Event], ts: int) -> None:
        price = self._last_price
        if price is None:
            return
        for stop_id in sorted(self._stops):
            stop = self._stops[stop_id]
            hit = price >= stop.price if stop.side is Side.BUY else price <= stop.price
            if not hit:
                continue
            del self._stops[stop_id]
            protection = stop.price * 102 // 100 if stop.side is Side.BUY else stop.price * 98 // 100
            events.extend(
                self.submit(
                    OrderRequest(f"{stop.client_order_id}#stop", stop.account, stop.side, stop.qty, None, max(1, protection), "market"),
                    ts,
                )
            )

    def cancel(self, order_id: int, ts: int) -> list[Event]:
        resting = self._orders.get(order_id)
        if resting is None:
            client_id = f"cancel:{order_id}"
            return [Rejected(client_id, RejectReason.UNKNOWN_ORDER, ts)]
        self._remove(resting)
        return [
            Cancelled(
                order_id=resting.order_id,
                client_order_id=resting.client_order_id,
                account=resting.account,
                side=resting.side,
                remaining_qty=resting.qty,
                reason="cancelled",
                ts=ts,
            )
        ]

    # ---------- 内部 ----------

    def _match(self, incoming: RestingOrder, events: list[Event], ts: int) -> None:
        while incoming.qty > 0:
            maker = self._best_opposite(incoming.side)
            if maker is None:
                return
            if incoming.side is Side.BUY:
                if maker.price > incoming.price:
                    return
            else:
                if maker.price < incoming.price:
                    return

            if maker.account == incoming.account:
                # 自成交防范：撤销挂单方，吃单方继续。
                self._remove(maker)
                events.append(
                    Cancelled(maker.order_id, maker.client_order_id, maker.account, maker.side, maker.qty, "self_trade", ts)
                )
                continue

            qty = min(maker.qty, incoming.qty)
            trade_id = self._next_trade_id
            self._next_trade_id += 1
            buyer = incoming.account if incoming.side is Side.BUY else maker.account
            seller = maker.account if incoming.side is Side.BUY else incoming.account
            events.append(
                Trade(trade_id, maker.order_id, incoming.order_id, buyer, seller, maker.price, qty, ts)
            )
            self._last_price = maker.price
            maker.qty -= qty
            incoming.qty -= qty
            if maker.qty == 0:
                self._remove(maker)
            self._check_stops(events, ts)

    def _best_opposite(self, side: Side) -> RestingOrder | None:
        if side is Side.BUY:
            prices = self._ask_prices
            levels = self._asks
            price = prices[0] if prices else None
        else:
            prices = self._bid_prices
            levels = self._bids
            price = prices[-1] if prices else None
        if price is None:
            return None
        queue = levels[price]
        return queue[0] if queue else None

    def _rest(self, order: RestingOrder) -> None:
        if order.side is Side.BUY:
            levels, prices = self._bids, self._bid_prices
        else:
            levels, prices = self._asks, self._ask_prices
        queue = levels.get(order.price)
        if queue is None:
            queue = deque()
            levels[order.price] = queue
            self._insert_price(prices, order.price)
        queue.append(order)
        self._orders[order.order_id] = order

    def _remove(self, order: RestingOrder) -> None:
        if order.side is Side.BUY:
            levels, prices = self._bids, self._bid_prices
        else:
            levels, prices = self._asks, self._ask_prices
        queue = levels.get(order.price)
        if queue is not None:
            try:
                queue.remove(order)
            except ValueError:
                pass
            if not queue:
                del levels[order.price]
                self._remove_price(prices, order.price)
        self._orders.pop(order.order_id, None)

    @staticmethod
    def _insert_price(prices: list[int], price: int) -> None:
        # 订单簿深度有限，线性插入足够；关键是结果确定。
        lo, hi = 0, len(prices)
        while lo < hi:
            mid = (lo + hi) // 2
            if prices[mid] < price:
                lo = mid + 1
            else:
                hi = mid
        prices.insert(lo, price)

    @staticmethod
    def _remove_price(prices: list[int], price: int) -> None:
        lo, hi = 0, len(prices)
        while lo < hi:
            mid = (lo + hi) // 2
            if prices[mid] < price:
                lo = mid + 1
            else:
                hi = mid
        if lo < len(prices) and prices[lo] == price:
            prices.pop(lo)

    # ---------- 快照与自检 ----------

    def snapshot(self) -> dict[str, object]:
        def side_state(levels: dict[int, deque[RestingOrder]], prices: list[int]) -> list[object]:
            out: list[object] = []
            for price in prices:
                queue = levels[price]
                out.append([price, [[o.order_id, o.qty, o.account] for o in queue]])
            return out

        return {
            "bids": side_state(self._bids, self._bid_prices),
            "asks": side_state(self._asks, self._ask_prices),
            "last_price": self._last_price,
            "next_order_id": self._next_order_id,
            "next_trade_id": self._next_trade_id,
        }

    def apply_corporate_action_price(self, new_price: int) -> None:
        """拆股等公司行为调整参考价；这不是成交价，必须有明确原因。"""
        if new_price <= 0:
            raise ValueError("参考价必须为正")
        self._last_price = int(new_price)

    def check_invariants(self) -> None:
        from .errors import InvariantViolation

        best_bid, best_ask = self.best_bid(), self.best_ask()
        if best_bid is not None and best_ask is not None and best_bid >= best_ask:
            raise InvariantViolation("I2", "订单簿交叉", best_bid=best_bid, best_ask=best_ask)
        for order_id in sorted(self._orders):
            order = self._orders[order_id]
            if order.qty <= 0 or order.price <= 0:
                raise InvariantViolation("I2", "订单簿存在非法挂单", order_id=order_id, qty=order.qty, price=order.price)
