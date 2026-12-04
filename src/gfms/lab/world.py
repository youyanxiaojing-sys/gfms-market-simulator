"""阶段零的无头世界：一只股票 + 少量噪声代理。

它的作用不是展示行情，而是证明整条链能走通且可复现：
世界状态 -> 代理信念 -> 订单 -> 撮合 -> 成交 -> 账本结算 -> 每日状态摘要。
"""

from __future__ import annotations

from dataclasses import dataclass

from gfms.core.clock import MS_PER_DAY, MS_PER_HOUR, Clock
from gfms.core.digest import DigestChain, state_digest
from gfms.core.errors import GFMSError
from gfms.core.ledger import AccountType, Ledger
from gfms.core.matching import (
    Accepted,
    Cancelled,
    OrderBook,
    OrderRequest,
    Rejected,
    Side,
    Trade,
)
from gfms.core.rng import StreamRegistry
from gfms.core.scheduler import Phase, Scheduler

CURRENCY = "CNY"
STOCK = "GFX"
LOT = 100
SESSION_OPEN_MS = 9 * MS_PER_HOUR + 30 * 60 * 1000
SESSION_CLOSE_MS = 15 * MS_PER_HOUR
FUNDAMENTAL_INITIAL = 10_000  # 100.00 元，以分为最小报价单位


@dataclass(slots=True)
class Agent:
    key: str
    cash_available: int
    cash_frozen: int
    sec_available: int
    sec_frozen: int
    fundamental: int

    def cash_accounts(self) -> tuple[int, int]:
        return self.cash_available, self.cash_frozen


@dataclass(slots=True)
class FrozenOrder:
    order_id: int
    agent: str
    side: Side
    limit_price: int
    remaining_qty: int


class World:
    """单股票世界。所有状态都由整数构成，所有随机性取自命名流。"""

    def __init__(
        self,
        master_seed: int,
        *,
        agent_count: int = 12,
        shares_per_agent: int = 20_000,
        cash_per_agent: int = 200_000_000,  # 分（2,000,000 元）
        total_shares: int = 1_000_000,
    ) -> None:
        self.seed = int(master_seed)
        self.clock = Clock(0)
        self.rng = StreamRegistry(self.seed)
        self.ledger = Ledger()
        self.book = OrderBook()
        self.scheduler = Scheduler()
        self.chain = DigestChain()
        self.trades: list[Trade] = []
        self._frozen: dict[int, FrozenOrder] = {}
        self._agents: dict[str, Agent] = {}

        self._issuer = self.ledger.create_account("issuer:GFX", AccountType.EQUITY, f"SEC:{STOCK}", "发行在外股份", True)
        self._treasury = self.ledger.create_account("treasury:GFX", AccountType.ASSET, f"SEC:{STOCK}", "未发行库存股", True)
        self._central = self.ledger.create_account("world:central", AccountType.EQUITY, CURRENCY, "世界货币发行", True)

        self.ledger.post(
            "issuance",
            [(self._issuer, -int(total_shares)), (self._treasury, int(total_shares))],
            sim_ms=0,
            cause="创世：股份发行",
            idempotency_key="genesis:issuance",
        )

        for index in range(int(agent_count)):
            key = f"agent:{index:03d}"
            agent = Agent(
                key=key,
                cash_available=self.ledger.create_account(key, AccountType.ASSET, CURRENCY, "可用资金"),
                cash_frozen=self.ledger.create_account(key, AccountType.ASSET, CURRENCY, "冻结资金"),
                sec_available=self.ledger.create_account(key, AccountType.ASSET, f"SEC:{STOCK}", "可用证券"),
                sec_frozen=self.ledger.create_account(key, AccountType.ASSET, f"SEC:{STOCK}", "冻结证券"),
                fundamental=FUNDAMENTAL_INITIAL,
            )
            self._agents[key] = agent
            self.ledger.post(
                "genesis:cash",
                [(self._central, -int(cash_per_agent)), (agent.cash_available, int(cash_per_agent))],
                sim_ms=0,
                cause="创世：初始资金",
                idempotency_key=f"genesis:cash:{key}",
            )
            self.ledger.post(
                "genesis:securities",
                [(self._treasury, -int(shares_per_agent)), (agent.sec_available, int(shares_per_agent))],
                sim_ms=0,
                cause="创世：初始持股",
                idempotency_key=f"genesis:sec:{key}",
            )

        self.ledger.assert_invariants()

    # ---------- 对外 ----------

    def agent_keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._agents))

    def agents(self) -> tuple[Agent, ...]:
        return tuple(self._agents[key] for key in sorted(self._agents))

    def run(self, days: int) -> list[str]:
        """无头运行若干模拟日，返回逐日状态摘要。"""
        digests: list[str] = []
        for day in range(int(days)):
            self._run_day(day)
            digest = state_digest(self.snapshot(day))
            self.chain.append(day, digest)
            digests.append(digest)
        return digests

    def snapshot(self, day: int) -> dict[str, object]:
        return {
            "day": int(day),
            "clock_ms": self.clock.now_ms,
            "ledger_head": self.ledger.head_hash,
            "balances": self.ledger.balances_digest_state(),
            "book": self.book.snapshot(),
            "last_price": self.book.last_price() if self.book.last_price() is not None else -1,
            "trade_count": len(self.trades),
            "rng": self.rng.snapshot(),
        }

    def summary(self) -> dict[str, object]:
        prices = [t.price for t in self.trades]
        return {
            "seed": self.seed,
            "trades": len(self.trades),
            "volume": sum(t.qty for t in self.trades),
            "last_price": prices[-1] if prices else None,
            "min_price": min(prices) if prices else None,
            "max_price": max(prices) if prices else None,
            "digest_head": self.chain.head,
            "ledger_head": self.ledger.head_hash,
        }

    # ---------- 一天 ----------

    def _run_day(self, day: int) -> None:
        open_ms = day * MS_PER_DAY + SESSION_OPEN_MS
        close_ms = day * MS_PER_DAY + SESSION_CLOSE_MS
        self.clock.advance_to(open_ms)

        for key in self.agent_keys():
            agent = self._agents[key]
            g = self.rng.stream("agent", key, "fundamental", f"day:{day}")
            shock_bps = int(g.integers(-250, 251))
            agent.fundamental = max(1, agent.fundamental + agent.fundamental * shock_bps // 10_000)
            orders = int(g.integers(1, 4))
            for k in range(orders):
                offset_ms = int(g.integers(0, SESSION_CLOSE_MS - SESSION_OPEN_MS))
                self.scheduler.schedule(
                    open_ms + offset_ms,
                    Phase.ORDER,
                    f"{key}#{k}",
                    "agent_order",
                    {"agent": key, "day": day, "index": k},
                )

        while True:
            event = self.scheduler.pop_due(close_ms)
            if event is None:
                break
            self.clock.advance_to(event.time_ms)
            if event.kind == "agent_order":
                self._agent_order(
                    str(event.payload["agent"]),
                    int(event.payload["day"]),
                    int(event.payload["index"]),
                    event.time_ms,
                )

        self.clock.advance_to(close_ms)
        self._close_session(close_ms)
        self.ledger.assert_invariants()
        self.book.check_invariants()

    def _agent_order(self, key: str, day: int, index: int, ts: int) -> None:
        agent = self._agents[key]
        g = self.rng.stream("agent", key, "order", f"day:{day}", f"i:{index}")

        is_market = int(g.integers(0, 10)) == 0
        buy = int(g.integers(0, 2)) == 0
        side = Side.BUY if buy else Side.SELL
        qty = LOT * int(g.integers(1, 6))
        spread_bps = int(g.integers(3, 61))
        offset = max(1, agent.fundamental * spread_bps // 10_000)

        if is_market:
            protection = agent.fundamental + agent.fundamental * 500 // 10_000 if buy else max(1, agent.fundamental - agent.fundamental * 500 // 10_000)
            price: int | None = None
        else:
            price = max(1, agent.fundamental - offset if buy else agent.fundamental + offset)
            protection = price

        if buy:
            required = qty * int(protection)
            if self.ledger.balance(agent.cash_available) < required:
                return
            self.ledger.transfer(
                agent.cash_available,
                agent.cash_frozen,
                required,
                kind="freeze_cash",
                sim_ms=ts,
                cause=f"{key} 下单冻结",
                idempotency_key=f"freeze:{key}:{day}:{index}",
            )
        else:
            if self.ledger.balance(agent.sec_available) < qty:
                return
            self.ledger.transfer(
                agent.sec_available,
                agent.sec_frozen,
                qty,
                kind="freeze_sec",
                sim_ms=ts,
                cause=f"{key} 下单冻结",
                idempotency_key=f"freeze_sec:{key}:{day}:{index}",
            )

        client_id = f"{key}:{day}:{index}"
        events = self.book.submit(
            OrderRequest(
                client_order_id=client_id,
                account=key,
                side=side,
                qty=qty,
                price=price,
                protection_price=protection if is_market else None,
            ),
            ts,
        )

        for event in events:
            if isinstance(event, Accepted):
                self._frozen[event.order_id] = FrozenOrder(
                    order_id=event.order_id,
                    agent=key,
                    side=side,
                    limit_price=int(protection),
                    remaining_qty=qty,
                )
            elif isinstance(event, Trade):
                self._settle(event)
            elif isinstance(event, Cancelled):
                self._unfreeze(event.order_id, int(event.remaining_qty), ts)
            elif isinstance(event, Rejected):
                raise GFMSError(f"撮合引擎拒绝了代理订单：{event}")

    def _settle(self, trade: Trade) -> None:
        buyer = self._agents[trade.buyer]
        seller = self._agents[trade.seller]
        amount = trade.price * trade.qty

        self.ledger.post(
            "settle_cash",
            [(buyer.cash_frozen, -amount), (seller.cash_available, amount)],
            sim_ms=trade.ts,
            cause=f"成交 {trade.trade_id}",
            idempotency_key=f"settle:cash:{trade.trade_id}",
        )
        self.ledger.post(
            "settle_sec",
            [(seller.sec_frozen, -trade.qty), (buyer.sec_available, trade.qty)],
            sim_ms=trade.ts,
            cause=f"成交 {trade.trade_id}",
            idempotency_key=f"settle:sec:{trade.trade_id}",
        )

        # 买单按限价冻结，成交价更优时把差额退回可用资金。
        # 一笔成交的两方都可能是被冻结的订单，两边的剩余量都要递减。
        for order_id in (trade.maker_order_id, trade.taker_order_id):
            frozen = self._frozen.get(order_id)
            if frozen is None:
                continue
            if frozen.side is Side.BUY:
                refund = (frozen.limit_price - trade.price) * trade.qty
                if refund > 0:
                    self.ledger.transfer(
                        buyer.cash_frozen,
                        buyer.cash_available,
                        refund,
                        kind="unfreeze_refund",
                        sim_ms=trade.ts,
                        cause=f"成交价优于限价，退回差额 {trade.trade_id}",
                        idempotency_key=f"refund:{trade.trade_id}",
                    )
            frozen.remaining_qty -= trade.qty
            if frozen.remaining_qty == 0:
                del self._frozen[order_id]

        self.trades.append(trade)

    def _unfreeze(self, order_id: int, remaining_qty: int, ts: int) -> None:
        frozen = self._frozen.pop(order_id, None)
        if frozen is None:
            return
        agent = self._agents[frozen.agent]
        remaining_qty = min(int(remaining_qty), frozen.remaining_qty)
        if frozen.side is Side.BUY:
            amount = frozen.limit_price * remaining_qty
            if amount > 0:
                self.ledger.transfer(
                    agent.cash_frozen,
                    agent.cash_available,
                    amount,
                    kind="unfreeze_cash",
                    sim_ms=ts,
                    cause=f"撤单解冻 {order_id}",
                    idempotency_key=f"unfreeze:{order_id}",
                )
        else:
            if remaining_qty > 0:
                self.ledger.transfer(
                    agent.sec_frozen,
                    agent.sec_available,
                    remaining_qty,
                    kind="unfreeze_sec",
                    sim_ms=ts,
                    cause=f"撤单解冻 {order_id}",
                    idempotency_key=f"unfreeze_sec:{order_id}",
                )

    def _close_session(self, ts: int) -> None:
        for order in self.book.open_orders():
            for event in self.book.cancel(order.order_id, ts):
                if isinstance(event, Cancelled):
                    self._unfreeze(event.order_id, int(event.remaining_qty), ts)

        if self._frozen:
            raise GFMSError(f"收盘后仍有未释放的冻结订单：{sorted(self._frozen)}")
        for key in self.agent_keys():
            agent = self._agents[key]
            if self.ledger.balance(agent.cash_frozen) != 0 or self.ledger.balance(agent.sec_frozen) != 0:
                raise GFMSError(f"收盘后代理 {key} 仍有冻结余额")


def run_world(master_seed: int, days: int = 20) -> list[str]:
    return World(master_seed).run(days)
