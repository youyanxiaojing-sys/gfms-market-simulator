"""多市场世界与跨市场传导。

任务书 3.4：跨市场传导只有一条合法载体——真实的信息与资金通道。先收盘市场的价格是公开信息，
后开盘市场的代理读取它并更新信念，影响强弱取决于经济联系与持仓，而不是预设固定相关。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from gfms.core.fx import FxModel
from .market import MarketWorld


@dataclass
class MarketLink:
    market: MarketWorld
    # 对每个先行市场，传导系数（万分比）：先行市场涨跌基点 * 系数 / 10000 计入本市场基本面漂移
    linkages: dict[str, int] = field(default_factory=dict)


class MultiMarket:
    def __init__(self) -> None:
        self.markets: dict[str, MarketLink] = {}
        self._pending: dict[str, int] = {}
        self._last_close: dict[str, int] = {}
        self.closed_today: list[str] = []
        self.fx = FxModel()
        self._day: date | None = None
        self._day_index = 0
        self._finalized: set[str] = set()
        self._today_drift: dict[str, int] | None = None
        # 跨市场持仓：换汇流向某市场的累计金额，用来放大或缩小传导强度
        self.carry_flow: dict[str, int] = {}

    def add(self, key: str, market: MarketWorld, linkages: dict[str, int] | None = None) -> None:
        self.markets[key] = MarketLink(market, dict(linkages or {}))
        self._pending.setdefault(key, 0)

    def keys(self) -> tuple[str, ...]:
        return tuple(sorted(self.markets))

    def ordered_keys(self, day: date) -> tuple[str, ...]:
        """按当日收盘时刻排序：先收盘的市场先推进，信息才有先后。"""
        closers = []
        for key in self.keys():
            market = self.markets[key].market
            if market.calendar.is_trading_day(day):
                closers.append((market.calendar.close_ms(day), key))
        return tuple(key for _, key in sorted(closers))

    def advance(self, boundary: str, day: date | None = None) -> dict[str, object]:
        """按会话边界分段推进：每个市场用各自时区的边界时刻，互不干扰。"""
        if boundary not in ("morning", "afternoon", "close"):
            raise ValueError(f"未知会话边界：{boundary}")
        if day is None:
            primary = self.markets[self.keys()[0]].market
            if self._day is None:
                self._day = primary.trading_dates(self._day_index + 1)[-1]
            day = self._day
        if day != self._day:
            self._day = day
            self._finalized = set()
            self._today_drift = None
        self._start_composite_day()
        closed: dict[str, str] = {}
        for key in self.ordered_keys(day):
            world = self.markets[key].market
            if key in self._finalized:
                continue
            if world._day_state is None:
                world.exogenous_drift_bps = (self._today_drift or {}).pop(key, 0)
                started = world._begin_day(day)
                if isinstance(started, tuple):
                    closed[key] = started[1]
                    self._finalized.add(key)
                    self._publish(key, world)
                    continue
            windows = world.calendar.session_windows(day)
            target = {
                "morning": windows[0][1],
                "afternoon": windows[-1][0],
                "close": world._day_state["close_ms"],
            }[boundary]
            target = max(target, world.clock.now_ms)
            digest = world.advance_to(target)
            if digest is not None:
                closed[key] = digest
                self._finalized.add(key)
                self._publish(key, world)
        if len(self._finalized) >= len(self.ordered_keys(day)):
            self._day = None
            self._finalized = set()
            self._today_drift = None
            self._day_index += 1
        return {"closed": closed, "day": day.isoformat(),
                "finished": self._day is None}

    def _start_composite_day(self) -> None:
        """把跨市场信号冻结为当天的漂移，保证整日与分段推进语义一致。"""
        if self._today_drift is None:
            self._today_drift = {key: self._pending.pop(key, 0) for key in self.keys()}


    def rebalance_fx(self, agent_key: str | None = None, fraction_bps: int = 100) -> dict[str, int]:
        """代理主动换汇：把一部分现金从低息货币换到高息货币，利率平价之外的真实资金流。"""
        moved: dict[str, int] = {}
        if len(self.markets) < 2:
            return moved
        keys = [key for key in self.keys() if self.markets[key].market.calendar is not None]
        if len(keys) < 2:
            return moved
        source_key, target_key = keys[0], keys[1]
        source = self.markets[source_key].market
        target = self.markets[target_key].market
        source_rate = source.macro.state.policy_rate_bps
        target_rate = target.macro.state.policy_rate_bps
        if target_rate == source_rate:
            return moved
        if target_rate < source_rate:
            source_key, target_key = target_key, source_key
            source, target = target, source
        if agent_key is None or agent_key not in [item.key for item in source.agents()]:
            candidates = [item.key for item in source.agents() if item.kind == "alloc"]
            if not candidates:
                return moved
            agent_key = candidates[0]
        agent = source.agent(agent_key)
        cash = source.ledger.balance(agent.cash_available)
        amount = cash * max(0, fraction_bps) // 10_000
        if amount <= 0:
            return moved
        try:
            received = self.convert(source_key, target_key, agent_key, agent_key,
                                    amount, 50, source.clock.now_ms,
                                    f"carry:{source_key}:{target_key}:{source._day_index}:{agent_key}")
        except (ValueError, KeyError):
            return moved
        moved[target_key] = received
        self.carry_flow[target_key] = self.carry_flow.get(target_key, 0) + received
        return moved


    def tick(self, day: date, minutes: int = 15) -> dict[str, object]:
        """把每个市场向前推进若干模拟分钟；跨日时返回 finished。"""
        return self._advance(day, max(1, int(minutes)) * 60_000)

    def tick_seconds(self, day: date, seconds: float) -> dict[str, object]:
        """按秒推进，支持“现实一秒走一分钟”以下的慢速档位。"""
        return self._advance(day, max(1, int(float(seconds) * 1000)))

    def _advance(self, day: date, delta_ms: int) -> dict[str, object]:
        if self._day != day:
            self._day = day
            self._finalized = set()
            self._today_drift = None
        self._start_composite_day()
        closed: dict[str, str] = {}
        ordered = self.ordered_keys(day)
        for key in ordered:
            if key in self._finalized:
                continue
            world = self.markets[key].market
            if world._day_state is None:
                world.exogenous_drift_bps = (self._today_drift or {}).pop(key, 0)
                started = world._begin_day(day)
                if isinstance(started, tuple):
                    closed[key] = started[1]
                    self._finalized.add(key)
                    self._publish(key, world)
                    continue
            close_ms = world._day_state["close_ms"]
            base = max(world.clock.now_ms, world.calendar.open_ms(day))
            target = min(close_ms, base + delta_ms)
            digest = world.advance_to(target)
            if digest is not None:
                closed[key] = digest
                self._finalized.add(key)
                self._publish(key, world)
        if closed and len(self._finalized) < len(ordered):
            # 有市场已收盘时，其余市场也在本拍走到收盘，避免一天被拆成两拍
            for key in ordered:
                if key in self._finalized:
                    continue
                world = self.markets[key].market
                if world._day_state is None:
                    continue
                digest = world.advance_to(world._day_state["close_ms"])
                if digest is not None:
                    closed[key] = digest
                    self._finalized.add(key)
                    self._publish(key, world)
        finished = len(self._finalized) >= len(ordered) and bool(ordered)
        if finished:
            self._day = None
            self._finalized = set()
            self._today_drift = None
            self._day_index += 1
        return {"closed": closed, "day": day.isoformat(), "finished": finished}

    def run_day(self, day: date) -> dict[str, str]:
        digests: dict[str, str] = {}
        self.closed_today = []
        self._start_composite_day()
        for key in self.ordered_keys(day):
            market = self.markets[key].market
            if not market.calendar.is_trading_day(day):
                continue
            market.exogenous_drift_bps = (self._today_drift or {}).pop(key, 0)
            digests[key] = market.run_day(day)
            self._publish(key, market)
            if not self._today_drift:
                self._today_drift = None
        self._advance_fx()
        self.rebalance_fx()
        return digests

    def _advance_fx(self) -> None:
        """利差推动汇率：高利率货币走强，单日幅度受限。"""
        if "CN" not in self.markets or "US" not in self.markets:
            return
        cn_rate = self.markets["CN"].market.macro.state.policy_rate_bps
        us_rate = self.markets["US"].market.macro.state.policy_rate_bps
        shock = max(-20, min(20, -(us_rate - cn_rate) // 20))
        try:
            self.fx.advance("CNY", "USD", shock)
        except KeyError:
            return

    def run_days(self, count: int) -> list[dict[str, str]]:
        primary = self.markets[self.keys()[0]].market
        days = primary.calendar.trading_days(primary.start_date, count)
        return [self.run_day(day) for day in days]

    def convert(
        self,
        from_key: str,
        to_key: str,
        from_agent: str,
        to_agent: str,
        amount: int,
        spread_bps: int,
        sim_ms: int,
        idempotency_key: str,
    ) -> int:
        """跨市场换汇：两个市场各自记账，换汇清算账户承担相反头寸。"""
        source = self.markets[from_key].market
        target = self.markets[to_key].market
        source_agent = source.agent(from_agent)
        target_agent = target.agent(to_agent)
        rate = self.fx.rate(source.ruleset.currency, target.ruleset.currency)
        gross = amount * rate // 1_000_000
        fee = gross * max(0, spread_bps) // 10_000
        received = gross - fee
        if received <= 0:
            raise ValueError("换汇金额过小")
        source.ledger.post(
            "fx_out",
            [(source_agent.cash_available, -amount), (source._fx_clear, amount)],
            sim_ms=sim_ms,
            cause="跨市场换汇：付出",
            idempotency_key=f"{idempotency_key}:out",
        )
        postings = [(target._fx_clear, -gross), (target_agent.cash_available, received)]
        if fee:
            postings.append((target._fees, fee))
        target.ledger.post(
            "fx_in",
            postings,
            sim_ms=sim_ms,
            cause="跨市场换汇：收到并扣点差",
            idempotency_key=f"{idempotency_key}:in",
        )
        return received

    def composite_index(self) -> list[int]:
        """按自由流通市值加权的综合指数，首日归一为 1000。"""
        series = []
        for key in self.keys():
            market = self.markets[key].market
            series.append(market.closes)
        length = min((len(item) for item in series if item), default=0)
        if length == 0:
            return []
        output: list[int] = []
        anchors = [item[0] for item in series]
        for day in range(length):
            total = 0
            for item, anchor in zip(series, anchors):
                total += 1_000 * item[day] // max(1, anchor)
            output.append(total // max(1, len(series)))
        return output

    def _publish(self, key: str, market: MarketWorld) -> None:
        close = market.book.last_price()
        if close is None:
            return
        previous = self._last_close.get(key)
        self._last_close[key] = close
        if previous is None or previous <= 0:
            return
        change_bps = (close - previous) * 10_000 // previous
        self.closed_today.append(key)
        for other_key in self.keys():
            if other_key == key:
                continue
            coefficient = self.markets[other_key].linkages.get(key, 0)
            if coefficient:
                # 持仓结构放大传导：流入该市场的跨境资金越多，对先行市场的敏感度越高
                flow = self.carry_flow.get(key, 0)
                bonus = min(3_000, flow // 1_000_000)
                effective = coefficient * (10_000 + bonus) // 10_000
                self._pending[other_key] = self._pending.get(other_key, 0) + change_bps * effective // 10_000
