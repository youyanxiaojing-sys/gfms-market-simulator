"""把 GFMS 包装成一个强化学习交易环境。

接口沿用 FinRL / Gym 的 reset/step 习惯（FinRL 为 MIT 许可），但不依赖
gym、torch 或 stable-baselines。环境直接架在真实撮合与复式账本上：
玩家账户下的每一笔买卖都会冻结资金、成交、结算，和其他代理一样受规则约束。

用法：
    env = TraderEnv(seed=1)
    obs = env.reset()
    obs, reward, done, info = env.step(1)   # 买一手
"""
from __future__ import annotations

from dataclasses import dataclass, field

from gfms.core.matching import Side
from gfms.lab.market import FUNDAMENTAL_INITIAL

PLAYER = "agent:000"
from gfms.server.app import Terminal

ACTIONS = ("hold", "buy_1", "sell_1", "buy_5", "sell_5")


@dataclass
class TraderEnv:
    seed: int = 20_261_202
    market: str = "CN"
    stock: str = "AAA"
    crowd_size: int = 800
    minutes_per_step: int = 15
    max_steps: int = 240
    _terminal: Terminal = field(init=False, repr=False)
    _steps: int = 0
    _peak_equity: int = 0

    def __post_init__(self) -> None:
        self._terminal = Terminal(seed=self.seed, crowd_size=self.crowd_size)

    # ---------- 环境接口 ----------

    def reset(self) -> list[float]:
        self._terminal = Terminal(seed=self.seed, crowd_size=self.crowd_size)
        self._steps = 0
        self._peak_equity = self._equity()
        return self._observation()

    def step(self, action: int | str):
        if isinstance(action, str):
            action = ACTIONS.index(action)
        action = max(0, min(len(ACTIONS) - 1, int(action)))
        before = self._equity()
        name = ACTIONS[action]
        if name != "hold":
            side = Side.BUY if name.startswith("buy") else Side.SELL
            qty = self._terminal.cn.worlds[self.stock].ruleset.lot_size * (5 if name.endswith("5") else 1)
            self._trade(side, qty)
        self._advance()
        after = self._equity()
        self._peak_equity = max(self._peak_equity, after)
        reward = (after - before) / max(1, self._peak_equity)
        self._steps += 1
        done = self._steps >= self.max_steps
        info = {
            "equity": after,
            "cash": self._cash(),
            "shares": self._shares(),
            "action": name,
            "drawdown_bps": (after - self._peak_equity) * 10_000 // max(1, self._peak_equity),
        }
        return self._observation(), reward, done, info

    def close(self) -> None:
        self._terminal = None  # type: ignore[assignment]

    # ---------- 内部 ----------

    def _world(self):
        return self._terminal.cn.worlds[self.stock]

    def _trade(self, side: Side, qty: int) -> None:
        world = self._world()
        mid = world.book.last_price() or FUNDAMENTAL_INITIAL
        bids, asks = self._book_sides()
        if side is Side.BUY:
            price = asks[0][0] if asks else mid + world.ruleset.tick_size
        else:
            price = bids[0][0] if bids else max(1, mid - world.ruleset.tick_size)
        day = self._terminal.days[self._terminal.cursor]
        ts = max(world.clock.now_ms, world.calendar.open_ms(day))
        world.place_order(
            PLAYER, side, qty, price=world._round_tick(price),
            client_order_id=f"ai:{day.isoformat()}:{self._steps}:{side.value}",
            ts=ts, previous_close=mid,
        )

    def _book_sides(self):
        world = self._world()
        bids = sorted({o.price for o in world.book.open_orders() if o.side is Side.BUY}, reverse=True)
        asks = sorted({o.price for o in world.book.open_orders() if o.side is Side.SELL})
        return [(p, 0) for p in bids], [(p, 0) for p in asks]

    def _advance(self) -> None:
        self._terminal.tick(seconds=self.minutes_per_step * 60)

    def _cash(self) -> int:
        world = self._world()
        agent = world.agent(PLAYER)
        return world.ledger.balance(agent.cash_available)

    def _shares(self) -> int:
        world = self._world()
        agent = world.agent(PLAYER)
        return (world.ledger.balance(agent.sec_available)
                + world.ledger.balance(agent.sec_pending)
                + world.ledger.balance(agent.sec_frozen))

    def _equity(self) -> int:
        world = self._world()
        price = world.book.last_price() or FUNDAMENTAL_INITIAL
        return self._cash() + self._shares() * price

    def _observation(self) -> list[float]:
        world = self._world()
        price = world.book.last_price() or FUNDAMENTAL_INITIAL
        bids, asks = self._book_sides()[:2]
        spread_bps = ((asks[0][0] - bids[0][0]) * 10_000 // max(1, price)) if bids and asks else 0
        equity = max(1, self._equity())
        recent = world.closes[-5:]
        ret5 = (recent[-1] - recent[0]) * 10_000 // max(1, recent[0]) if len(recent) >= 2 else 0
        return [
            price / FUNDAMENTAL_INITIAL,
            min(500, spread_bps) / 100.0,
            self._shares() * price / equity,
            self._cash() / equity,
            world._last_return_bps / 100.0,
            max(-50.0, min(50.0, ret5 / 100.0)),
            world.risk / 200.0,
            world.news_tone() / 15.0,
            min(2.0, self._shares() / max(1, world.agent(PLAYER).initial_shares)),
        ]
