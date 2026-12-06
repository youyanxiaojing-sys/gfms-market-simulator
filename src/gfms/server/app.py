"""最小交易终端：中国三只股票 + 美式一只，可换汇，单线程 HTTP 服务。

I8 单写者：所有世界状态修改都发生在服务线程里，HTTP 请求排队执行。
"""

from __future__ import annotations

import hashlib
import hashlib
import json
import threading
import time
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from gfms.core import ruleset as rs
from gfms.core.bars import aggregate, daily_bars
from gfms.core.calendar import TradingCalendar
from gfms.core.matching import Accepted, Cancelled, RejectReason, Rejected, Side, Trade
from gfms.core.events import EventInstance
from gfms.core.eventstats import frequency
from gfms.core.explain import explain_trade
from gfms.core.marketstate import classify
from gfms.core.riskstats import matrix as risk_matrix
from gfms.core.stats import typical_facts
from gfms.content.holidays import HOLIDAYS_2026
from gfms.content.financials import quarterly_reports
from gfms.content.model import RELATIONS
from gfms.content.universe import (
    INDUSTRIES,
    COMPANY_NAMES,
    name_of,
    profile_of,
    float_ratios_for,
    MARKETS as UNIVERSE_MARKETS,
    MARKET_META,
    industries_for,
)
from gfms.content.limitations import DISCLAIMER, LIMITATIONS
from gfms.content.presets import PRESETS, apply as apply_preset
from gfms.core.ledger import AccountType
from gfms.core.store import Store
from gfms.lab.snapshot import dumps, loads
from gfms.lab.worldline import fork_line
from gfms.core.news import visible
from gfms.core.review import PlayerTrade, review
from gfms.lab.market import MarketWorld
from gfms.lab.multi import MultiMarket
from gfms.lab.stockmarket import StockMarket
from gfms.lab.classroom import buy_and_hold, luck_percentile, momentum, run_class
from gfms.server.auth import ADMIN_ROLES, TEACHER_ROLES, Role, UserStore

PLAYER = "agent:000"
_APP_START = int(time.time() * 1000)


def _build_id() -> str:
    digest = hashlib.sha1()
    here = Path(__file__)
    digest.update(here.read_bytes())
    page = here.with_name("static") / "index.html"
    if page.exists():
        digest.update(page.read_bytes())
    return digest.hexdigest()[:12]


APP_VERSION = _build_id()

DEFAULT_PORT = 8765
MARKETS = UNIVERSE_MARKETS
STOCK_OPTIONS = "".join(
    f'<option value="{market}:{stock}">{COMPANY_NAMES.get(stock, stock)}（{stock}）</option>'
    for market, stocks in MARKETS.items() for stock in stocks
)


class Terminal:
    def __init__(self, seed: int = 20_261_202, days: int = 120, store: Store | None = None,
                 crowd_size: int = 2_000) -> None:
        self._tick_lock = threading.Lock()
        self.markets: dict[str, StockMarket] = {}
        for offset, (market_key, stocks) in enumerate(MARKETS.items()):
            meta = MARKET_META[market_key]
            ruleset = getattr(rs, market_key)
            calendar = TradingCalendar(
                meta["timezone"], ruleset.sessions,
                HOLIDAYS_2026[meta["holidays"]], frozenset({2026}),
                infer_uncovered=True,
            )
            self.markets[market_key] = StockMarket(
                seed + offset * 100,
                ruleset=ruleset,
                calendar=calendar,
                start_date=date(2026, 3, 2),
                stocks=stocks,
                agent_count=8,
                exclude_from_auto=(PLAYER,),
                opening_auction=True,
                industries=industries_for(market_key),
                float_ratios=float_ratios_for(market_key),
                crowd_size=crowd_size,
                crowd_activation_bps=1_500,
            )
        self.cn = self.markets["CN"]
        self.us = self.markets["US"].worlds["USX"]

        self.multi = MultiMarket()
        for market_key, market in self.markets.items():
            for stock, world in market.worlds.items():
                self.multi.add(f"{market_key}:{stock}", world)
        for key in self.multi.keys():
            self.multi.markets[key].linkages = {other: 2_000 for other in self.multi.keys() if other != key}
        self.multi.fx.set_rate("CNY", "USD", 138_889)
        self.multi.fx.set_rate("USD", "JPY", 15_000_000)
        self.multi.fx.set_rate("USD", "EUR", 900_000)

        self.store = store
        self.world_id = 1
        self.seen: dict[str, dict[str, Any]] = {}
        if store is not None:
            store.create_world(self.world_id, seed, "CN", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        self.initial_equity: dict[str, int] = {}
        for key in self.multi.keys():
            world = self.multi.markets[key].market
            agent = world.agent(PLAYER)
            price = world.book.last_price() or 10_000
            self.initial_equity[key] = (
                world.ledger.balance(agent.cash_available)
                + world.ledger.balance(agent.sec_available) * price
            )
        self.forks: list[dict[str, Any]] = []
        self.next_fork_id = 2
        self.watchlist: list[str] = ["CN:AAA", "CN:BBB"]
        self.alerts: list[dict[str, Any]] = []
        self.triggered: list[str] = []
        self.audit: list[dict[str, Any]] = []
        self.paused = False
        self.speed = 60
        self.classroom_mode = False
        self.auth_enabled = False
        self.users = UserStore()
        self.teacher_key = "teacher"
        self.seen_teacher = False
        self.cn.set_region_exposure("port", {"AAA": 100, "BBB": 30, "CCC": 60})
        self.cn.set_region_exposure("flood", {"AAA": 40, "BBB": 100, "CCC": 20})
        self.days = self.cn.worlds["AAA"].trading_dates(days)
        self.cursor = 0

    # ---------- 查询 ----------

    def key(self, market: str, stock: str) -> str | None:
        candidate = f"{market}:{stock}"
        return candidate if candidate in self.multi.markets else None

    def state(self, market: str = "CN", stock: str = "AAA") -> dict[str, Any]:
        if market not in MARKETS:
            market = "CN"
        if stock not in MARKETS[market]:
            stock = MARKETS[market][0]
        world = self.multi.markets[f"{market}:{stock}"].market
        agent = world.agent(PLAYER)
        orders = [
            {"id": o.order_id, "side": o.side.value, "price": o.price, "qty": o.qty}
            for o in world.book.open_orders()
            if o.account == PLAYER
        ]
        bids: dict[int, int] = {}
        asks: dict[int, int] = {}
        for order in world.book.open_orders():
            bucket = bids if order.side is Side.BUY else asks
            bucket[order.price] = bucket.get(order.price, 0) + order.qty
        trades = [
            {"id": t.trade_id, "price": t.price, "qty": t.qty, "ts": t.ts}
            for t in world.trades[-20:][::-1]
        ]
        cny = self.multi.markets["CN:AAA"].market
        day = self.days[min(self.cursor, len(self.days) - 1)]
        open_ms = world.calendar.open_ms(day) if world.calendar.is_trading_day(day) else 0
        today = [t for t in world.trades if t.ts >= open_ms] if open_ms else []
        sim_ms = world.clock.now_ms
        if not sim_ms and world.calendar.is_trading_day(day):
            sim_ms = world.calendar.open_ms(day)
        sim_time = (world.calendar.local_datetime(sim_ms).strftime("%Y-%m-%d %H:%M:%S")
                    if sim_ms else "")
        phase_labels = {"pre_open": "盘前", "open_auction": "开盘竞价", "continuous": "连续竞价",
                        "lunch": "午休", "close_auction": "收盘竞价", "post_close": "盘后",
                        "closed": "已收盘", "holiday": "休市"}
        sim_phase = phase_labels.get(world.calendar.phase(sim_ms), "") if sim_ms else ""
        quote = {
            "prev_close": (world.closes[-2] if len(world.closes) >= 2
                           else (world._day_state or {}).get("previous_close")),
            "open": today[0].price if today else None,
            "high": max((t.price for t in today), default=None),
            "low": min((t.price for t in today), default=None),
            "vwap": (sum(t.price * t.qty for t in today) // max(1, sum(t.qty for t in today))
                     if today else None),
            "limit_low": (world.ruleset.price_band(world._day_state["previous_close"])[0]
                          if world._day_state else None),
            "limit_high": (world.ruleset.price_band(world._day_state["previous_close"])[1]
                           if world._day_state else None),
        }
        return {
            "market": market,
            "stock": stock,
            "stocks": list(MARKETS[market]),
            "stock_names": {code: name_of(code) for code in MARKETS[market]},
            "company_profiles": {code: profile_of(code) for code in MARKETS[market]},
            "currency": world.ruleset.currency,
            "day": self.cursor,
            "date": self.days[min(self.cursor, len(self.days) - 1)].isoformat(),
            "finished": self.cursor >= len(self.days),
            "last_price": world.book.last_price(),
            "quote": quote,
            "sim_time": sim_time,
            "sim_ms": sim_ms,
            "sim_phase": sim_phase,
            "bond": {
                "held": world.ledger.balance(agent.bond),
                "price": world.bond.price(),
                "yield_bps": world.bond.yield_bps,
                "value": world.ledger.balance(agent.bond) * world.bond.price() // 10_000,
            },
            "gold": {
                "held": world.ledger.balance(agent.gold),
                "price": world.gold.price_cents,
                "value": world.ledger.balance(agent.gold) * world.gold.price_cents // 10_000,
                "is_model_price": True,
            },
            "account": {
                "cash": world.ledger.balance(agent.cash_available),
                "dividends": world.player_dividends,
                "frozen": world.ledger.balance(agent.cash_frozen),
                "shares": world.ledger.balance(agent.sec_available),
                "pending": world.ledger.balance(agent.sec_pending),
                "frozen_shares": world.ledger.balance(agent.sec_frozen),
            },
            "wallets": {
                "CNY": cny.ledger.balance(cny.agent(PLAYER).cash_available),
                "USD": self.us.ledger.balance(self.us.agent(PLAYER).cash_available),
            },
            "orders": orders,
            "book": {
                "bids": [[p, bids[p]] for p in sorted(bids, reverse=True)[:5]],
                "asks": [[p, asks[p]] for p in sorted(asks)[:5]],
            },
            "trades": trades,
            "news": [
                {"day": d.publish_day, "text": d.text, "source": d.source.value, "credibility": d.credibility_bps}
                for d in visible(world.news, self.cursor)[-10:][::-1]
            ],
            "limit_state": world.limit_state(),
            "session": "trading" if world.calendar.is_trading_day(self.days[min(self.cursor, len(self.days) - 1)]) else "holiday",
            "band": self._band(world),
            "regime": classify(world.closes, sum(bids.values()) + sum(asks.values())),
            "metrics": self._metrics(world),
            "totals": {
                "currency": world.currency_total(),
                "securities": world.security_total(),
                "fees": world.fee_balance(),
            },
        }

    def watchlist_state(self) -> dict[str, Any]:
        return {"items": list(self.watchlist), "alerts": list(self.alerts), "triggered": list(self.triggered)}

    def watch(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = self.key(str(payload.get("market", "CN")), str(payload.get("stock", "AAA")))
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        action = str(payload.get("action", "add"))
        if action == "add" and key not in self.watchlist:
            self.watchlist.append(key)
        elif action == "remove" and key in self.watchlist:
            self.watchlist.remove(key)
        return {"ok": True, "message": f"自选已更新（{len(self.watchlist)} 只）"}

    def set_alert(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = self.key(str(payload.get("market", "CN")), str(payload.get("stock", "AAA")))
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        direction = str(payload.get("direction", "above"))
        price = int(payload.get("price", 0))
        threshold_bps = int(payload.get("threshold_bps", 200))
        if direction in ("above", "below") and price <= 0:
            return {"ok": False, "message": "提醒价必须为正"}
        self.alerts.append({
            "key": key,
            "price": price,
            "direction": direction,
            "threshold_bps": threshold_bps,
            "done": False,
        })
        return {"ok": True, "message": f"已设置提醒：{'高于' if direction == 'above' else '低于'} {price / 100:.2f}"}

    def check_alerts(self) -> list[str]:
        messages: list[str] = []
        for alert in self.alerts:
            if alert["done"]:
                continue
            world = self.multi.markets[alert["key"]].market
            price = world.book.last_price()
            if price is None:
                continue
            direction = alert["direction"]
            if direction == "above":
                hit = price >= alert["price"]
                limit = alert["price"]
            elif direction == "below":
                hit = price <= alert["price"]
                limit = alert["price"]
            elif direction == "change_above":
                hit = self._metrics(world)["change_bps"] >= alert["threshold_bps"]
                limit = alert["threshold_bps"]
            else:
                hit = self._metrics(world)["change_bps"] <= -alert["threshold_bps"]
                limit = -alert["threshold_bps"]
            alert["limit"] = limit
            if hit:
                alert["done"] = True
                if direction in ("change_above", "change_below"):
                    text = f"{alert['key']} 触发提醒：涨跌幅 {self._metrics(world)['change_bps'] / 100:+.2f}%"
                else:
                    text = f"{alert['key']} 触发提醒：{price / 100:.2f}（阈值 {alert['price'] / 100:.2f}）"
                self.triggered.append(text)
                messages.append(text)
        return messages

    def _luck_percentile(self, player_bps: int) -> float:
        from gfms.lab.teaching import buy_hold_benchmark, percentile_of

        days = max(10, min(self.cursor, 60))
        benchmark = buy_hold_benchmark(days, samples=5)
        return percentile_of(player_bps / 10_000.0, benchmark)

    def report(self, market: str, stock: str) -> str:
        data = self.summary(market, stock)
        if not data.get("ok"):
            return "<p>无法生成报告</p>"
        key = self.key(market, stock)
        world = self.multi.markets[key].market
        rows = "".join(
            f"<tr><td>{t.trade_id}</td><td>{t.price / 100:.2f}</td><td>{t.qty}</td>"
            f"<td>{'买入' if t.buyer == PLAYER else ('卖出' if t.seller == PLAYER else '旁观')}</td></tr>"
            for t in world.trades[-50:][::-1]
        )
        limits = "".join(f"<li>{item}</li>" for item in LIMITATIONS)
        flags = "".join(f"<li>{item}</li>" for item in data["review"])
        return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>GFMS 复盘报告</title>
<style>body{{font-family:"Microsoft YaHei",system-ui;max-width:800px;margin:32px auto;line-height:1.8;color:#1f2937}}
table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #e5e7eb;padding:4px;text-align:left;font-size:13px}}
.tag{{color:#b45309}}</style></head><body>
<h1>GFMS 复盘报告 <span class="tag">模拟世界</span></h1>
<p>{world.ruleset.name} · {market}:{stock} · 第 {self.cursor} 个交易日 · 种子 {world.seed}</p>
<h2>本局表现</h2>
<ul>
<li>收益：{data['return_bps'] / 100:.2f}%</li>
<li>平均波动：{data['volatility_bps'] / 100:.2f}%</li>
<li>风险调整值：{data['risk_adjusted']}</li>
<li>运气百分位：{data['luck_percentile']:.0f}%</li>
<li>权益：{data['equity'] / 100:,.2f}</li>
</ul>
<h2>行为复盘</h2><ul>{flags or '<li>没有记录</li>'}</ul>
<h2>最近成交</h2>
<table><tr><th>编号</th><th>价格</th><th>数量</th><th>你的角色</th></tr>{rows or '<tr><td colspan="4">没有成交</td></tr>'}</table>
<h2>模型局限</h2><ul>{limits}</ul>
<p><strong>模拟世界，非投资建议。</strong>摘要链头：{world.chain.head[:24]}…</p>
</body></html>"""

    def summary(self, market: str, stock: str) -> dict[str, Any]:
        key = self.key(market, stock)
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        metrics = self._metrics(world)
        review_data = self.review(market, stock)
        closes = [value for value in world.closes if value][-21:]
        volatility = 0
        if len(closes) > 2:
            moves = [
                abs(closes[i] - closes[i - 1]) * 10_000 // max(1, closes[i - 1])
                for i in range(1, len(closes))
            ]
            volatility = sum(moves) // len(moves)
        risk_adjusted = metrics["pnl_bps"] * 100 // volatility if volatility else 0
        return {
            "ok": True,
            "return_bps": metrics["pnl_bps"],
            "volatility_bps": volatility,
            "risk_adjusted": risk_adjusted,
            "review": review_data.get("flags", []),
            "luck_percentile": self._luck_percentile(metrics["pnl_bps"]),
            "equity": metrics["equity"],
            "note": "风险调整值是每单位平均波动的收益；单条路径的输赢都含运气成分。",
        }

    def review(self, market: str, stock: str) -> dict[str, Any]:
        key = self.key(market, stock)
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        day_of = {trade.ts: world.calendar.local_date(trade.ts) for trade in world.trades}
        first_day = world.trading_dates(1)[0] if world.trading_dates(1) else None
        trades: list[PlayerTrade] = []
        for trade in world.trades:
            if trade.buyer != PLAYER and trade.seller != PLAYER:
                continue
            current = day_of[trade.ts]
            day_index = (current - first_day).days if first_day else 0
            side = "buy" if trade.buyer == PLAYER else "sell"
            trades.append(PlayerTrade(day_index, side, trade.price, trade.qty))
        return {"ok": True, **review(trades, list(world.closes), capital=self.initial_equity.get(key, 0))}

    def history(self, market: str, stock: str) -> dict[str, Any]:
        key = self.key(market, stock)
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        rows = []
        for trade in world.trades[-100:][::-1]:
            if trade.buyer == PLAYER:
                mine = "买入"
            elif trade.seller == PLAYER:
                mine = "卖出"
            else:
                mine = "旁观"
            rows.append({"id": trade.trade_id, "price": trade.price, "qty": trade.qty, "mine": mine})
        return {"ok": True, "rows": rows}

    def _band(self, world: MarketWorld) -> dict[str, int] | None:
        ruleset = world.ruleset
        if ruleset.price_limit_bps is None:
            return None
        reference = world.book.last_price() or 10_000
        low, high = ruleset.price_band(reference)
        return {"low": low, "high": high}

    def _metrics(self, world: MarketWorld) -> dict[str, Any]:
        closes = [value for value in world.closes if value]
        last = world.book.last_price() or (closes[-1] if closes else 10_000)
        previous = closes[-2] if len(closes) >= 2 else last
        change_bps = (last - previous) * 10_000 // previous if previous else 0
        bars = daily_bars(world.trades, world.calendar)
        today = bars[-1] if bars else None
        amplitude_bps = 0
        volume = 0
        if today and today.low:
            amplitude_bps = (today.high - today.low) * 10_000 // today.low
            volume = today.volume
        key = None
        for candidate, link in self.multi.markets.items():
            if link.market is world:
                key = candidate
                break
        agent = world.agent(PLAYER)
        equity = (
            world.ledger.balance(agent.cash_available)
            + world.ledger.balance(agent.sec_available) * last
            + world.ledger.balance(agent.sec_pending) * last
        )
        base = self.initial_equity.get(key or "", 0) or 1
        pnl = equity - base
        return {
            "equity": equity,
            "pnl": pnl,
            "pnl_bps": pnl * 10_000 // base,
            "change_bps": change_bps,
            "amplitude_bps": amplitude_bps,
            "volume": volume,
            "prev_close": previous,
        }

    def event_stats(self, market: str, stock: str) -> dict[str, Any]:
        key = self.key(market, stock)
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        return {"ok": True, **frequency(world.event_history, max(1, world._day_index))}

    def news_stats(self, market: str, stock: str) -> dict[str, Any]:
        key = self.key(market, stock)
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        texts = [item.text for item in world.news]
        unique = len(set(texts))
        return {
            "ok": True,
            "total": len(texts),
            "unique": unique,
            "duplicate_rate": (len(texts) - unique) / len(texts) if texts else 0.0,
        }

    def news_for(self, market: str, stock: str, date_str: str) -> dict[str, Any]:
        key = self.key(market, stock)
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        try:
            target = date.fromisoformat(date_str)
        except ValueError:
            return {"ok": False, "message": "日期格式不对"}
        days = list(self.days)
        if target not in days:
            return {"ok": True, "date": date_str, "items": []}
        day_index = days.index(target)
        items = [
            {"text": item.text, "source": item.source.value, "credibility": item.credibility_bps}
            for item in world.news
            if item.publish_day == day_index
        ]
        return {"ok": True, "date": date_str, "items": items}

    def scenario(self, key: str, seed: int = 1) -> dict[str, Any]:
        from gfms.lab.scenario_run import catalog as scenario_catalog
        from gfms.lab.scenario_run import run_scenario

        if key not in scenario_catalog():
            return {"ok": False, "message": "没有这个情景", "catalog": scenario_catalog()}
        try:
            result = run_scenario(key, seed=seed, days=40)
        except KeyError as exc:
            return {"ok": False, "message": str(exc)}
        return {"ok": True, **result}

    def facts(self, market: str, stock: str) -> dict[str, Any]:
        key = self.key(market, stock)
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        bars = daily_bars(world.trades, world.calendar)
        closes = [bar.close for bar in bars]
        volumes = [bar.volume for bar in bars]
        return {"ok": True, "facts": typical_facts(closes, volumes), "days": len(closes)}

    def reveal(self, market: str, stock: str) -> dict[str, Any]:
        key = self.key(market, stock)
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        latent = {
            "policy_rate_bps": world.macro.state.policy_rate_bps,
            "inflation_bps": world.macro.state.inflation_bps,
            "unemployment_bps": world.macro.state.unemployment_bps,
        }
        published = {
            "cpi": world.macro.visible("cpi", self.cursor),
            "unemployment": world.macro.visible("unemployment", self.cursor),
            "policy_rate": world.macro.visible("policy_rate", self.cursor),
        }
        rumors = [
            {"text": item.text, "publish_day": item.publish_day, "credibility": item.credibility_bps,
             "true_effect_bps": item.true_effect_bps}
            for item in world.news
            if item.source.value == "rumor"
        ]
        events = [
            {"prototype": event.prototype_key, "days_left": event.remaining_days,
             "true_effect_bps": event.current_effect_bps()}
            for event in world.events.active
        ]
        return {"ok": True, "latent": latent, "published": published, "rumors": rumors, "events": events,
                "note": "真值揭示仅供事后教学，玩家在交易时只能看到公布值。"}

    def risk(self, window: int = 20) -> dict[str, Any]:
        named = {stock: world.closes for stock, world in self.cn.worlds.items()}
        return {"ok": True, **risk_matrix(named, window=max(5, min(60, window)))}

    def breadth(self, market: str = "CN") -> dict[str, Any]:
        if market not in self.markets:
            market = "CN"
        worlds = dict(self.markets[market].worlds)
        changes: list[int] = []
        for stock, world in worlds.items():
            closes = [value for value in world.closes if value]
            if len(closes) >= 2 and closes[-2]:
                changes.append((closes[-1] - closes[-2]) * 10_000 // closes[-2])
        if not changes:
            return {"ok": True, "market": market, "advances": 0, "declines": 0,
                    "unchanged": 0, "median_bps": 0, "breadth": 0.0}
        ordered = sorted(changes)
        advances = sum(1 for value in changes if value > 0)
        declines = sum(1 for value in changes if value < 0)
        unchanged = len(changes) - advances - declines
        median = ordered[len(ordered) // 2]
        return {
            "ok": True,
            "market": market,
            "advances": advances,
            "declines": declines,
            "unchanged": unchanged,
            "median_bps": median,
            "breadth": (advances - declines) / len(changes),
        }

    def index(self) -> dict[str, Any]:
        members = []
        total = 0
        for key, link in self.cn.worlds.items():
            world = link
            price = world.book.last_price() or 10_000
            shares = sum(
                world.ledger.balance(agent.sec_available) + world.ledger.balance(agent.sec_pending)
                for agent in world.agents()
            )
            cap = price * shares
            members.append({"stock": key, "price": price, "shares": shares, "cap": cap})
            total += cap
        if members and total:
            for item in members:
                item["weight_bp"] = item["cap"] * 10_000 // total
            # 整数取整会丢几个基点，补到权重最大的一只，保证合计正好一万
            largest = max(members, key=lambda item: item["weight_bp"])
            largest["weight_bp"] += 10_000 - sum(item["weight_bp"] for item in members)
        members.sort(key=lambda item: item["weight_bp"], reverse=True)
        return {"ok": True, "members": members}

    def industry(self, name: str) -> dict[str, Any]:
        members = self.cn.industry_members(name)
        if not members:
            return {"ok": False, "message": "没有这个行业"}
        return {"ok": True, "name": name, "members": list(members), "index": self.cn.industry_index(name)}


    @staticmethod
    def _bar_label(world, start_ms: int, period: str) -> str:
        moment = world.calendar.local_datetime(start_ms)
        if period == "month":
            return moment.strftime("%Y-%m")
        if period == "quarter":
            return f"{moment.year}Q{(moment.month - 1) // 3 + 1}"
        if period == "year":
            return str(moment.year)
        if period in ("1s", "5s"):
            return moment.strftime("%H:%M:%S")
        if period in ("day", "all"):
            return moment.strftime("%m-%d")
        return moment.strftime("%H:%M")

    def bars(self, market: str, stock: str, period: str = "day", adjust: str = "none") -> dict[str, Any]:
        key = self.key(market, stock)
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        periods = {"1s": 1_000, "5s": 5_000, "1m": 60_000, "minute": 60_000,
                   "5m": 300_000, "15m": 900_000, "60m": 3_600_000}
        if period in periods:
            step = periods[period]
            raw = aggregate(world.trades, step)
            if raw:
                # 从开盘补到最近一个时刻：没成交的分钟沿用上一价，
                # 这样 K 线是连续的时间轴，而不是“有几笔成交才画几根”。
                by_start = {bar.start_ms: bar for bar in raw}
                session_open = world.calendar.open_ms(world.calendar.local_date(raw[0].start_ms))
                start = min(raw[0].start_ms, session_open)
                end = max(raw[-1].start_ms, world.clock.now_ms // step * step)
                price = raw[0].open
                filled = []
                moment = start
                while moment <= end:
                    bar = by_start.get(moment)
                    if bar is not None:
                        filled.append(bar)
                        price = bar.close
                    else:
                        filled.append(type(raw[0])(moment, price, price, price, price, 0, 0))
                    moment += step
                raw = filled
            bars = raw[-240:]
        else:
            daily = daily_bars(world.trades, world.calendar)
            if period in ("month", "quarter", "year") and daily:
                def bucket(bar):
                    moment = world.calendar.local_date(bar.start_ms)
                    if period == "year":
                        return (moment.year,)
                    if period == "month":
                        return (moment.year, moment.month)
                    return (moment.year, (moment.month - 1) // 3 + 1)

                grouped: dict[tuple, list] = {}
                for bar in daily:
                    name = bucket(bar)
                    if name in grouped:
                        row = grouped[name]
                        row[3] = max(row[3], bar.high)
                        row[4] = min(row[4], bar.low)
                        row[5] = bar.close
                        row[6] += bar.volume
                        row[7] += bar.trades
                    else:
                        grouped[name] = [name, bar.start_ms, bar.open, bar.high,
                                         bar.low, bar.close, bar.volume, bar.trades]
                template = type(daily[0])
                bars = [template(row[1], row[2], row[3], row[4], row[5], row[6], row[7])
                        for row in grouped.values()]
            else:
                bars = daily
            bars = bars[-240:]
        if adjust not in ("none", "forward", "backward"):
            adjust = "none"
        if adjust != "none" and period not in periods:
            day_indices = {day.isoformat(): index for index, day in enumerate(self.days)}
            converted = []
            for bar in bars:
                key_date = world.calendar.local_date(bar.start_ms).isoformat()
                factor_day = day_indices.get(key_date, 0)
                converted.append(type(bar)(
                    bar.start_ms,
                    world.adjust_price(factor_day, bar.open, adjust),
                    world.adjust_price(factor_day, bar.high, adjust),
                    world.adjust_price(factor_day, bar.low, adjust),
                    world.adjust_price(factor_day, bar.close, adjust),
                    bar.volume, bar.trades,
                ))
            bars = converted
        return {
            "ok": True,
            "bars": [
                {"date": world.calendar.local_date(b.start_ms).isoformat(),
                 "time": self._bar_label(world, b.start_ms, period),
                 "open": b.open, "high": b.high, "low": b.low, "close": b.close, "volume": b.volume}
                for b in bars[-240:]
            ],
        }

    def explain(self, market: str, stock: str, trade_id: int) -> dict[str, Any]:
        key = self.key(market, stock)
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        try:
            result = explain_trade(world, trade_id)
        except ValueError as exc:
            return {"ok": False, "message": str(exc)}
        return {"ok": True, **result}


    def _audit(self, entry: dict[str, Any]) -> None:
        """审计条目带哈希链，且管理员操作一并写入输入日志。"""
        previous = (self.audit[-1].get("hash") or "0" * 64) if self.audit else "0" * 64
        body = json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256((previous + body).encode("utf-8")).hexdigest()
        record = dict(entry)
        record["prev"] = previous
        record["hash"] = digest
        self.audit.append(record)
        self._log("admin", {"entry": entry})

    def _log(self, command: str, payload: dict[str, Any]) -> None:
        if self.store is None:
            return
        self.store.append_command(self.world_id, self.cursor, command, json.dumps(payload, ensure_ascii=False))

    # ---------- 管理员 ----------

    def admin_state(self) -> dict[str, Any]:
        worlds = {key: link.market for key, link in self.multi.markets.items()}
        return {
            "day": self.cursor,
            "paused": self.paused,
            "speed": self.speed,
            "markets": {
                key: {
                    "last_price": world.book.last_price(),
                    "trades": len(world.trades),
                    "events": [
                        {"id": e.event_id, "prototype": e.prototype_key, "left": e.remaining_days,
                         "effect_bps": e.effect_bps}
                        for e in world.events.active
                    ],
                    "invariants": {
                        "currency": world.currency_total(),
                        "securities": world.security_total(),
                    },
                    "digest": world.chain.head[:16],
                }
                for key, world in worlds.items()
            },
            "audit": self.audit[-20:],
            "forks": self.forks[-10:],
        }

    def admin_time(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action", ""))
        if action == "pause":
            self.paused = True
        elif action == "resume":
            self.paused = False
        elif action == "speed":
            speed = int(payload.get("speed", 60))
            if speed < 1:
                return {"ok": False, "message": "速度必须大于零"}
            self.speed = speed
        elif action in ("halt", "resume_trading"):
            suspended = action == "halt"
            for link in self.multi.markets.values():
                link.market.halted = suspended
            self._audit({"kind": "halt", "suspended": suspended, "day": self.cursor})
            return {"ok": True, "message": "已临时停牌" if suspended else "已恢复交易"}
        elif action == "jump":
            # 向前跳转等于以最高速度推进，中间每一天都完整模拟，不许跳天。
            days = int(payload.get("days", 1))
            if days < 1:
                return {"ok": False, "message": "跳转天数必须大于零"}
            if self._intraday_in_progress():
                return {"ok": False, "message": "当天还在盘中，请先推进到收盘"}
            jumped = min(days, len(self.days) - self.cursor)
            for _ in range(jumped):
                self.multi.run_day(self.days[self.cursor])
                self.cursor += 1
            self.check_alerts()
            self._audit({"kind": "time", "action": "jump", "days": jumped, "day": self.cursor})
            return {"ok": True, "message": f"向前跳转 {jumped} 个交易日",
                    "day": self.cursor, "finished": self.cursor >= len(self.days)}
        else:
            return {"ok": False, "message": "未知时间动作"}
        self._audit({"kind": "time", "action": action, "day": self.cursor})
        return {"ok": True, "message": f"时间控制：{action}"}

    def admin_fork(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = self.key(str(payload.get("market", "CN")), str(payload.get("stock", "AAA")))
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        day = int(payload.get("day", self.cursor))
        preset = payload.get("preset") or None
        world = self.multi.markets[key].market
        if self.store is not None and day < self.cursor:
            try:
                child = fork_line(self.store, 1, day, self.next_fork_id, preset=preset)
            except KeyError as exc:
                return {"ok": False, "message": str(exc)}
        else:
            child = loads(dumps(world))
            if preset:
                apply_preset(child, str(preset))
        for trading_day in self.days[day:self.cursor]:
            child.run_day(trading_day)
        self.forks.append({
            "id": self.next_fork_id,
            "day": day,
            "preset": preset,
            "parent_digest": world.chain.head[:16],
            "child_digest": child.chain.head[:16],
            "parent_price": world.book.last_price(),
            "child_price": child.book.last_price(),
        })
        self.next_fork_id += 1
        self._audit({"kind": "fork", "day": day, "preset": preset})
        return {"ok": True, "message": f"已分叉世界线 #{self.next_fork_id - 1}", "fork": self.forks[-1]}

    def admin_preset(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = self.key(str(payload.get("market", "CN")), str(payload.get("stock", "AAA")))
        name = str(payload.get("preset", "standard"))
        if key is None or name not in PRESETS:
            return {"ok": False, "message": "没有这个市场或预设"}
        world = self.multi.markets[key].market
        preset = apply_preset(world, name)
        self._audit({"kind": "preset", "market": key, "preset": name, "day": self.cursor})
        return {"ok": True, "message": f"已切换到「{preset.name}」：{preset.description}", "preset": name}

    def admin_params(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = self.key(str(payload.get("market", "CN")), str(payload.get("stock", "AAA")))
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        if payload.get("action", "get") == "set":
            if "risk_bias" in payload:
                world.risk_bias = max(-100, min(100, int(payload["risk_bias"])))
            if "maintenance_bonus" in payload:
                world.maintenance_bonus = max(-10, min(40, int(payload["maintenance_bonus"])))
            if "event_rate_pct" in payload:
                world.event_rate_pct = max(0, min(300, int(payload["event_rate_pct"])))
            if "mm_spread_pct" in payload:
                world.mm_spread_pct = max(25, min(400, int(payload["mm_spread_pct"])))
            self._audit({"kind": "params", "market": key, "day": self.cursor})
        return {
            "ok": True,
            "market": key,
            "params": {
                "risk_bias": world.risk_bias,
                "maintenance_bonus": world.maintenance_bonus,
                "event_rate_pct": world.event_rate_pct,
                "mm_spread_pct": world.mm_spread_pct,
            },
        }

    def admin_rumor(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = self.key(str(payload.get("market", "CN")), str(payload.get("stock", "AAA")))
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        if payload.get("action") == "clarify":
            world.clarify_rumor()
            self._audit({"kind": "clarify", "market": key, "day": self.cursor})
            return {"ok": True, "message": "已发布官方澄清"}
        effect = int(payload.get("effect_bps", -150))
        world.inject_rumor(effect)
        self._audit({"kind": "rumor", "market": key, "effect_bps": effect, "day": self.cursor})
        return {"ok": True, "message": f"已放出传闻，情绪冲击 {effect} 个基点"}




    def admin_economy(self, market: str = "CN") -> dict[str, Any]:
        if market not in self.markets:
            market = "CN"
        world = self.markets[market].worlds[MARKETS[market][0]]
        state = world.macro.state
        latent = {
            "产出缺口": state.output_gap_bps, "通胀": state.inflation_bps,
            "核心通胀": state.core_inflation_bps, "政策利率": state.policy_rate_bps,
            "失业率": state.unemployment_bps, "信用增速": state.credit_growth_bps,
            "汇率指数": state.fx_index, "风险溢价": state.risk_premium_bps,
            "财政赤字": state.fiscal_deficit_bps, "贸易差额": state.trade_balance_bps,
        }
        published = {key: world.macro.visible(key, world._day_index)
                     for key in ("cpi", "gdp", "unemployment", "policy_rate", "pmi")}
        return {"ok": True, "market": market, "latent": latent, "published": published}

    def admin_companies(self, market: str = "CN") -> dict[str, Any]:
        if market not in self.markets:
            market = "CN"
        rows = []
        for stock, world in self.markets[market].worlds.items():
            rows.append({
                "stock": stock,
                "name": name_of(stock),
                "profile": profile_of(stock),
                "industry": self.markets[market].industries.get(stock, ""),
                "price": world.book.last_price(),
                "trades": len(world.trades),
                "delisted": world.delisted,
                "interventions": world.intervention_count,
            })
        return {"ok": True, "market": market, "companies": rows}




    def portfolio(self) -> dict[str, Any]:
        """玩家持仓明细：按市场、股票拆开，含待交收与冻结。"""
        rows = []
        for market_key, market in self.markets.items():
            first_world = market.worlds[MARKETS[market_key][0]]
            agent = first_world.agent(PLAYER)
            cash = first_world.ledger.balance(agent.cash_available)
            frozen_cash = first_world.ledger.balance(agent.cash_frozen)
            for stock, world in market.worlds.items():
                holder = world.agent(PLAYER)
                shares = (world.ledger.balance(holder.sec_available)
                          + world.ledger.balance(holder.sec_pending)
                          + world.ledger.balance(holder.sec_frozen))
                price = world.book.last_price() or 10_000
                rows.append({
                    "market": market_key, "stock": stock, "name": name_of(stock),
                    "shares": shares,
                    "pending": world.ledger.balance(holder.sec_pending),
                    "frozen": world.ledger.balance(holder.sec_frozen),
                    "price": price, "value": shares * price,
                    "cash": cash, "frozen_cash": frozen_cash,
                })
        total_value = sum(row["value"] for row in rows)
        return {"ok": True, "rows": rows, "total_value": total_value,
                "wallets": {"CNY": self.cn.worlds["AAA"].ledger.balance(self.cn.worlds["AAA"].agent(PLAYER).cash_available),
                            "USD": self.us.ledger.balance(self.us.agent(PLAYER).cash_available)}}

    def ledger_detail(self) -> dict[str, Any]:
        """各市场账本按单元汇总；正常应全部为零。"""
        data = {}
        for market_key, market in self.markets.items():
            totals = market.ledger.unit_totals()
            data[market_key] = {unit: value for unit, value in totals.items() if value != 0} or {"合计": 0}
        return {"ok": True, "markets": data,
                "note": "每个单元的资金与证券合计必须为零；非零说明账本出错。"}

    def fees_detail(self) -> dict[str, Any]:
        rows = []
        for market_key, market in self.markets.items():
            world = market.worlds[MARKETS[market_key][0]]
            rows.append({"market": market_key, "fees": world.fee_balance()})
        return {"ok": True, "rows": rows,
                "note": "费用与税进入交易所费用账户，不销毁也不创造货币。"}

    def health(self) -> dict[str, Any]:
        worlds = [link.market for link in self.multi.markets.values()]
        return {
            "ok": True,
            "day": self.cursor,
            "markets": len(worlds),
            "currency_total": sum(world.currency_total() for world in worlds),
            "securities_total": sum(world.security_total() for world in worlds),
            "last_price": self.multi.markets[f"CN:{MARKETS['CN'][0]}"].market.book.last_price(),
            "note": "本币与证券总额必须为零；非零说明账本出问题。",
        }

    def export_trades(self, market: str = "CN", stock: str = "AAA") -> dict[str, Any]:
        key = self.key(market, stock)
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        rows = ["trade_id,sim_ms,price,qty,buyer,seller"]
        rows += [f"{t.trade_id},{t.ts},{t.price},{t.qty},{t.buyer},{t.seller}" for t in world.trades]
        return {"ok": True, "filename": f"{market}-{stock}-trades.csv",
                "content": "\n".join(rows) + "\n", "count": len(world.trades)}

    def model_relations(self) -> dict[str, Any]:
        return {"ok": True, "relations": list(RELATIONS),
                "note": "每一行都是代码里真实执行的运算；完整说明见 docs/MODEL-RELATIONS.md。"}

    def company_detail(self, market: str, stock: str) -> dict[str, Any]:
        key = self.key(market, stock)
        if key is None:
            return {"ok": False, "message": "没有这个公司"}
        stock_market = self.markets[market]
        world = stock_market.worlds.get(stock)
        if world is None:
            return {"ok": False, "message": "没有这个公司"}
        links = []
        for edge in stock_market.graph.neighbors(stock):
            links.append({"target": edge.target, "name": name_of(edge.target),
                          "elasticity_pct": edge.elasticity_pct, "lag_days": edge.lag_days})
        reports = quarterly_reports(stock, world.agent(PLAYER).fundamental,
                                    max(0, self.cursor))
        return {"ok": True, "stock": stock, "name": name_of(stock),
                "profile": profile_of(stock), "industry": getattr(stock_market, "industries", {}).get(stock, "综合"),
                "links": links, "reports": reports,
                "note": "财报由基本面与确定性噪声生成，用于阅读训练，不是真实披露。"}

    def names(self) -> dict[str, Any]:
        return {"ok": True,
                "names": {code: name_of(code) for stocks in MARKETS.values() for code in stocks},
                "profiles": {code: profile_of(code) for stocks in MARKETS.values() for code in stocks}}

    def admin_users(self) -> dict[str, Any]:
        users = [{"name": item.name, "role": item.role.value}
                 for item in self.users.users.values()]
        return {"ok": True, "auth_enabled": self.auth_enabled, "users": users,
                "note": "未启用鉴权时只有单机本地面板，不会出现账号。"}

    def search(self, query: str) -> dict[str, Any]:
        text = (query or "").strip().upper()
        hits = []
        if text:
            for market, stocks in MARKETS.items():
                for stock in stocks:
                    industry = self.markets[market].industries.get(stock, "")
                    name = name_of(stock)
                    if text in stock or text in industry or text in name:
                        hits.append({"market": market, "stock": stock, "industry": industry,
                                     "name": name, "profile": profile_of(stock)})
        return {"ok": True, "query": query, "hits": hits[:50]}

    def economic_calendar(self, market: str = "CN", days: int = 10) -> dict[str, Any]:
        if market not in self.markets:
            market = "CN"
        world = self.markets[market].worlds[MARKETS[market][0]]
        upcoming = []
        for offset in range(max(1, min(60, days))):
            day_index = world._day_index + offset
            for spec in world.macro.due(day_index):
                if spec.key in world.macro.MAJOR:
                    upcoming.append({"in_days": offset, "indicator": spec.label,
                                     "source": world.macro.latent(spec.key)})
        phases = []
        if self.days:
            day = self.days[min(self.cursor, len(self.days) - 1)]
            calendar = world.calendar
            for moment in (calendar.open_ms(day), calendar.open_ms(day) + 3_600_000,
                           calendar.close_ms(day) - 600_000, calendar.close_ms(day)):
                phases.append({"time": calendar.local_datetime(moment).strftime("%H:%M"),
                               "phase": calendar.phase(moment)})
        return {"ok": True, "market": market, "phases": phases, "upcoming": upcoming}


    def classroom_export(self, payload: dict[str, Any]) -> dict[str, Any]:
        """把课堂评分导出成 CSV 文本，教师可直接贴进表格或作为讨论材料。"""
        result = self.classroom_run(payload)
        rows = ["学生,收益,波动,风险调整,成交笔数,运气百分位"]
        for item in result["students"]:
            rows.append(",".join(str(item[key]) for key in
                                 ("name", "return", "volatility", "risk_adjusted", "trades", "luck_percentile")))
        return {"ok": True, "filename": "classroom-scores.csv",
                "content": "\n".join(rows) + "\n"}

    def classroom_scenarios(self) -> dict[str, Any]:
        from gfms.content.scenarios import SCENARIOS
        return {"ok": True, "scenarios": [
            {"key": item.key, "name": item.name, "mechanism": item.mechanism,
             "goal": item.learning_goal, "questions": list(item.questions)}
            for item in SCENARIOS
        ]}

    def classroom_run(self, payload: dict[str, Any]) -> dict[str, Any]:
        seed = int(payload.get("seed", 20_261_202))
        days = max(10, min(250, int(payload.get("days", 60))))
        names = payload.get("students") or ["学生甲", "学生乙"]
        strategies = {"学生甲": buy_and_hold, "学生乙": momentum}
        picked = {name: strategies.get(name, buy_and_hold) for name in names[:8]}
        results = run_class(seed, days, picked)
        rows = []
        for name, result in results.items():
            rows.append({
                "name": name,
                "return": round(result.total_return, 4),
                "volatility": round(result.volatility, 4),
                "risk_adjusted": round(result.risk_adjusted, 4),
                "trades": result.trades,
                "luck_percentile": round(luck_percentile(seed, days, result, samples=6), 1),
            })
        self._log("classroom", {"seed": seed, "days": days, "students": list(picked)})
        return {"ok": True, "seed": seed, "days": days, "students": rows,
                "note": "评分以风险调整后的表现为主，并显示运气百分位。"}

    def admin_sessions(self) -> dict[str, Any]:
        day = self.days[min(self.cursor, len(self.days) - 1)]
        calendar = self.cn.worlds["AAA"].calendar
        windows = calendar.session_windows(day)
        labels = ["开盘", "上午收盘"]
        entries = []
        for index, (start, end) in enumerate(windows):
            entries.append({"label": labels[index % len(labels)], "ms": start,
                            "time": calendar.local_datetime(start).strftime("%H:%M")})
            entries.append({"label": "收盘" if index == len(windows) - 1 else "午休",
                            "ms": end, "time": calendar.local_datetime(end).strftime("%H:%M")})
        return {"ok": True, "date": day.isoformat(), "boundaries": entries,
                "intraday": self._intraday_in_progress(),
                "note": "可分段推进到上午收盘、下午开盘或收盘；分段与整日推进的逐日摘要一致。"}

    def admin_region(self, payload: dict[str, Any]) -> dict[str, Any]:
        region = str(payload.get("region", "port"))
        effect = int(payload.get("effect_bps", -300))
        applied = self.cn.inject_region_event(region, effect, self.cursor)
        self._audit({"kind": "region", "region": region, "effect_bps": effect, "applied": applied,
                           "day": self.cursor})
        return {"ok": True, "message": f"区域「{region}」冲击已注入，影响 {len(applied)} 只股票",
                "applied": applied}

    def admin_batch(self, payload: dict[str, Any]) -> dict[str, Any]:
        from gfms.lab.teaching import monte_carlo

        seeds = max(1, min(20, int(payload.get("seeds", 5))))
        days = max(5, min(250, int(payload.get("days", 60))))
        result = monte_carlo(seeds, days)
        returns = sorted(item["return"] for item in result["runs"])
        self._audit({"kind": "batch", "seeds": seeds, "days": days, "day": self.cursor})
        return {
            "ok": True,
            "seeds": seeds,
            "days": days,
            "mean": result["mean"],
            "min": returns[0],
            "max": returns[-1],
            "median": result["median"],
            "returns": [round(value, 6) for value in returns],
        }



    def tick(self, minutes: int = 15, seconds: float | None = None) -> dict[str, Any]:
        """自动运行的节拍：按分钟或秒推进，跨日则结算并递增日期。"""
        if not self._tick_lock.acquire(blocking=False):
            return {"ok": True, "busy": True, "day": self.cursor}
        try:
            return self._tick_locked(minutes, seconds)
        finally:
            self._tick_lock.release()

    def _extend_days(self, ahead: int = 30) -> None:
        """跑到数据末尾后按日历继续往后生成交易日，让世界可以一直走。"""
        while len(self.days) < self.cursor + ahead:
            self.days.append(self.cn.worlds["AAA"].calendar.next_trading_day(self.days[-1]))

    def _tick_locked(self, minutes: int = 15, seconds: float | None = None) -> dict[str, Any]:
        self._extend_days()
        if self.cursor >= len(self.days):
            return {"ok": True, "finished": True, "day": self.cursor}
        day = self.days[self.cursor]
        if seconds is None:
            result = self.multi.tick(day, max(1, min(240, int(minutes))))
        else:
            result = self.multi.tick_seconds(day, max(1.0, min(2_592_000.0, float(seconds))))
        if result["finished"]:
            self.cursor += 1
            self.check_alerts()
            if self.store is not None:
                world = self.cn.worlds["AAA"]
                self.store.save_snapshot(self.world_id, self.cursor, dumps(world), world.chain.head)
        return {"ok": True, "finished": self.cursor >= len(self.days),
                "closed_day": result["finished"], "day": self.cursor, "date": day.isoformat()}

    def admin_capital(self, payload: dict[str, Any]) -> dict[str, Any]:
        """管理员给玩家加钱或扣钱：走专用调整账户的复式过账，并写入审计。"""
        market_key = str(payload.get("market", "CN"))
        if market_key not in self.markets:
            market_key = "CN"
        world = self.markets[market_key].worlds[MARKETS[market_key][0]]
        amount = int(payload.get("amount", 0))
        if amount == 0:
            return {"ok": False, "message": "金额不能为零"}
        if not hasattr(self, "_adjust_accounts"):
            self._adjust_accounts: dict[str, int] = {}
        account = self._adjust_accounts.get(market_key)
        if account is None:
            account = world.ledger.create_account(
                "world:admin_adjust", AccountType.EQUITY, world.ruleset.currency,
                "管理员调整", True,
            )
            self._adjust_accounts[market_key] = account
        player = world.agent(PLAYER)
        if amount < 0 and world.ledger.balance(player.cash_available) < -amount:
            return {"ok": False, "message": "扣减超过玩家可用资金"}
        world.ledger.post(
            "admin_adjust",
            [(account, -amount), (player.cash_available, amount)],
            sim_ms=max(1, world.clock.now_ms),
            cause="管理员调整玩家资金",
            idempotency_key=f"admin:capital:{market_key}:{self.cursor}:{len(self.audit)}",
        )
        self._audit({"kind": "capital", "market": market_key, "amount": amount, "day": self.cursor})
        return {"ok": True, "message": f"资金调整 {amount / 100:+.2f}，当前可用 {world.ledger.balance(player.cash_available) / 100:.2f}",
                "cash": world.ledger.balance(player.cash_available)}

    def admin_policy(self, payload: dict[str, Any]) -> dict[str, Any]:
        """货币政策：只改政策利率，债券、黄金即时重定价，信贷/汇率/基本面按模型逐日传导。"""
        action = str(payload.get("action", "raise"))
        bps = int(payload.get("bps", 25))
        scope = str(payload.get("scope", "market"))
        market_key = str(payload.get("market", "CN"))
        if market_key not in self.markets:
            market_key = "CN"
        targets = list(self.markets) if scope == "all" else [market_key]
        if action not in ("raise", "cut", "set"):
            return {"ok": False, "message": "未知政策动作"}
        # 若当天还没开盘，先把世界推进一分钟，确保有订单簿可以即时反映政策
        if self.cursor < len(self.days):
            if any(link.market._day_state is None for link in self.multi.markets.values()):
                self.multi.tick(self.days[self.cursor], 1)
        rows = []
        for name in targets:
            market = self.markets[name]
            state = market.macro.state
            before_rate = state.policy_rate_bps
            if action == "raise":
                state.policy_rate_bps = max(0, min(1_500, state.policy_rate_bps + abs(bps)))
            elif action == "cut":
                state.policy_rate_bps = max(0, min(1_500, state.policy_rate_bps - abs(bps)))
            else:
                state.policy_rate_bps = max(0, min(1_500, bps))
            delta = state.policy_rate_bps - before_rate
            bond_before = gold_before = bond_after = gold_after = 0
            price_before = price_after = None
            for world in market.worlds.values():
                if not bond_before:
                    bond_before = world.bond.yield_bps
                    gold_before = world.gold.price_cents
                world.bond.yield_bps = max(10, min(2_000, 50 + state.policy_rate_bps + world.risk // 10))
                # 黄金即时重定价：加息超出预期→金价下跌；降息→上涨
                world.gold.advance(state.policy_rate_bps, state.inflation_bps, world.risk)
                # 股票即时重估并重新撮合，K 线当场反映政策变化
                moved = world.apply_rate_shock(delta)
                if price_before is None:
                    price_before, price_after = moved["price_before"], moved["price_after"]
                if not bond_after:
                    bond_after = world.bond.yield_bps
                    gold_after = world.gold.price_cents
            world = market.worlds[MARKETS[name][0]]
            self._audit({"kind": "policy", "market": name, "action": action,
                         "before": before_rate, "after": state.policy_rate_bps, "day": self.cursor})
            rows.append({
                "market": name,
                "policy_rate": [before_rate, state.policy_rate_bps],
                "bond_yield": [bond_before, bond_after],
                "gold": [gold_before, gold_after],
                "price": [price_before, price_after],
            })
        first = rows[0]
        gold_move = (first["gold"][1] - first["gold"][0]) * 100 // max(1, first["gold"][0])
        chain = (f"{first['market']} 政策利率 {first['policy_rate'][0]/100:.2f}% → {first['policy_rate'][1]/100:.2f}%，"
                 f"债券收益率 {first['bond_yield'][0]/100:.2f}% → {first['bond_yield'][1]/100:.2f}%，"
                 f"黄金 {first['gold'][0]/100:.0f} → {first['gold'][1]/100:.0f}（{gold_move:+.2f}%），"
                 f"{name_of(MARKETS[first['market']][0])} "
                 f"{(first['price'][0] or 0)/100:.2f} → {(first['price'][1] or 0)/100:.2f}。"
                 "信贷、汇率与基本面会在接下来的交易日继续传导。")
        if scope == "all":
            chain = "全部市场：" + chain
        return {"ok": True, "message": chain, "rows": rows}

    def admin_overview(self, market: str = "CN") -> dict[str, Any]:
        """控制台联动面板：把被控制量当前的值一次给全。"""
        if market not in self.markets:
            market = "CN"
        model = self.markets[market]
        world = model.worlds[MARKETS[market][0]]
        prices = [w.book.last_price() for w in model.worlds.values() if w.book.last_price()]
        return {
            "ok": True, "market": market,
            "policy_rate_bps": world.macro.state.policy_rate_bps,
            "inflation_bps": world.macro.state.inflation_bps,
            "credit_growth_bps": world.macro.state.credit_growth_bps,
            "fx_index": world.macro.state.fx_index,
            "bond_yield_bps": world.bond.yield_bps,
            "gold_price": world.gold.price_cents,
            "risk": world.risk,
            "gold_factors": world.gold.explain()["factors"],
            "stocks_up": sum(1 for p in prices if p and p > 0),
            "breadth": len(prices),
        }


    @staticmethod
    def _industry_sensitivity(category: str, industry: str) -> int:
        """同一事件对不同行业的冲击不同：能源冲击先打能源材料，需求冲击先打消费科技。"""
        table = {
            "supply": {"能源": 160, "材料": 135, "工业": 115, "公用事业": 105,
                       "消费": 90, "科技": 85, "金融": 75, "医疗": 60},
            "demand": {"消费": 150, "科技": 120, "工业": 110, "金融": 95,
                       "医疗": 90, "材料": 80, "能源": 70, "公用事业": 60},
            "policy": {"金融": 150, "科技": 120, "工业": 110, "消费": 90,
                       "医疗": 80, "材料": 80, "能源": 90, "公用事业": 70},
        }
        return table.get(category, {}).get(industry, 100)

    def admin_inject(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = self.key(str(payload.get("market", "CN")), str(payload.get("stock", "AAA")))
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        scope = str(payload.get("scope", "stock"))
        market_key = str(payload.get("market", "CN"))
        if market_key not in self.markets:
            market_key = "CN"
        if scope == "all":
            worlds = [market.worlds[stock] for market in self.markets.values() for stock in market.worlds]
        elif scope == "market":
            worlds = list(self.markets[market_key].worlds.values())
        else:
            worlds = [self.multi.markets[key].market]
        world = worlds[0]
        prototype_key = str(payload.get("prototype", "supply_shock"))
        prototype = world.events.prototypes.get(prototype_key)
        # 幅度按原型区间分档推导；手填数值会被钳制在原型范围内，避免凭空造冲击。
        low, high = (prototype.effect_bps if prototype else (-200, -50))
        severity = str(payload.get("severity", "medium"))
        fraction = {"light": 0.25, "medium": 0.55, "heavy": 0.85, "extreme": 1.0}.get(severity, 0.55)
        if high <= 0:      # 负向区间：越重越接近低端
            derived = int(high + (low - high) * fraction)
        elif low >= 0:     # 正向区间：越重越接近高端
            derived = int(low + (high - low) * fraction)
        else:              # 跨零：按绝对值大的那一端判方向
            derived = int(low + (high - low) * fraction)
        if "effect_bps" in payload:
            requested = int(payload["effect_bps"])
            effect = max(low, min(high, requested))
            clamped = effect != requested
        else:
            effect = derived
            clamped = False
        days = max(1, int(payload.get("days", prototype.duration_days[1] if prototype else 2)))
        facts = {"halted": bool(world.halted), "delisted": world.delisted}
        if prototype is not None:
            reasons = world.events.validate(prototype, facts)
            if reasons and not bool(payload.get("force")):
                return {"ok": False, "message": "一致性检查未通过：" + "；".join(reasons),
                        "reasons": reasons}
        forced = bool(payload.get("force"))
        instance = EventInstance(
            event_id=9_000 + len(self.audit),
            prototype_key=prototype_key,
            day_index=self.cursor,
            duration_days=days,
            effect_bps=effect,
            remaining_days=days,
            intervention=forced,
        )
        applied = 0
        for target in worlds:
            if target is not world and target.events.prototypes.get(prototype_key) is not None:
                target_reasons = target.events.validate(target.events.prototypes[prototype_key],
                                                        {"halted": target.halted, "delisted": target.delisted})
                if target_reasons and not forced:
                    continue
            market_of_target = self.markets.get(target.ruleset.key)
            industry = (market_of_target.industries.get(target.stock, "")
                        if market_of_target is not None else "")
            factor = self._industry_sensitivity(prototype.category if prototype else "", industry)
            scaled = effect * factor // 100
            target.events.active.append(EventInstance(
                event_id=instance.event_id + applied,
                prototype_key=prototype_key,
                day_index=self.cursor,
                duration_days=days,
                effect_bps=scaled,
                remaining_days=days,
                intervention=forced,
                priced_in=True,
            ))
            target.apply_event_now(scaled, tag="news")
            if forced:
                target.intervention_count += 1
            applied += 1
        self._audit({
            "kind": "inject",
            "market": key,
            "event_id": instance.event_id,
            "effect_bps": effect,
            "days": days,
            "day": self.cursor,
            "intervention": True,
        })
        scope_label = {"stock": "当前股票", "market": f"{market_key} 全市场", "all": "所有市场"}.get(scope, scope)
        message = (f"已向{scope_label}注入「{prototype_key}」，幅度 {effect} 个基点"
                   f"（原型区间 {low}~{high}），持续 {days} 天，共 {applied} 只股票")
        if clamped:
            message += "；手填数值超出原型区间，已按区间钳制"
        return {"ok": True, "message": message, "effect_bps": effect,
                "range": [low, high], "severity": severity}

    # ---------- 交易 ----------

    def _ts(self, key: str) -> int:
        return max(1, self.multi.markets[key].market.clock.now_ms) + 1

    def _risk_hints(self, world: MarketWorld, side: Side, qty: int, price: int) -> list[str]:
        hints: list[str] = []
        agent = world.agent(PLAYER)
        last = world.book.last_price() or price
        equity = world.ledger.balance(agent.cash_available) + world.ledger.balance(agent.sec_available) * last
        value = qty * price
        if equity > 0 and value * 100 > equity * 30:
            hints.append(f"这笔订单约占总权益的 {value * 100 // equity}%，仓位偏集中")
        closes = [v for v in world.closes if v]
        if len(closes) >= 6:
            moves = [
                abs(closes[i] - closes[i - 1]) * 10_000 // max(1, closes[i - 1])
                for i in range(len(closes) - 5, len(closes))
            ]
            average = sum(moves) // len(moves)
            if average > 100:
                hints.append(f"近五日平均波动 {average / 100:.2f}%，波动偏高")
        if side is Side.BUY:
            cash = world.ledger.balance(agent.cash_available)
            if cash > 0 and value * 100 > cash * 80:
                hints.append("成交后可用资金将所剩无几")
        return hints

    def place(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = self.key(str(payload.get("market", "CN")), str(payload.get("stock", "AAA")))
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        try:
            side = Side(str(payload.get("side", "")))
            qty = int(payload.get("qty", 0))
            price = int(payload.get("price", 0))
            order_type = str(payload.get("order_type", "limit"))
        except (ValueError, TypeError):
            return {"ok": False, "message": "参数不合法"}
        if order_type not in ("limit", "market", "ioc", "fok", "stop"):
            return {"ok": False, "message": "终端暂不支持这个订单类型"}

        ruleset = world.ruleset
        if qty % ruleset.lot_size:
            return {"ok": False, "message": f"下单数量必须是 {ruleset.lot_size} 股的整数倍"}
        if order_type != "market":
            if price % ruleset.tick_size:
                return {"ok": False, "message": f"报价必须是最小变动单位 {ruleset.tick_size} 的整数倍"}
            reference = world.book.last_price() or 10_000
            low, high = ruleset.price_band(reference)
            if not low <= price <= high:
                return {"ok": False, "message": f"价格超出涨跌幅限制：允许 {low / 100:.2f} 到 {high / 100:.2f}"}
        agent = world.agent(PLAYER)
        if side is Side.BUY and order_type != "stop":
            required = qty * price + ruleset.fees.commission(qty * price)
            if world.ledger.balance(agent.cash_available) < required:
                return {"ok": False, "message": "可用资金不足"}
        if side is Side.SELL:
            if world.ledger.balance(agent.sec_available) < qty:
                return {"ok": False, "message": "可用证券不足（T+1 的股份当天不能卖）"}

        idem = payload.get("idempotency_key")
        if idem and idem in self.seen:
            return self.seen[idem]
        self._log("order", payload)
        client_id = f"ui:{key}:{self.cursor}:{world.book.next_order_id}"
        if order_type == "market":
            last = world.book.last_price() or price
            protection = last * 102 // 100 if side is Side.BUY else max(1, last * 98 // 100)
            events = world.place_order(PLAYER, side, qty, price=None, protection_price=protection,
                                       client_order_id=client_id, ts=self._ts(key))
        else:
            events = world.place_order(PLAYER, side, qty, price=price, client_order_id=client_id,
                                       ts=self._ts(key), order_type=order_type)
        if order_type == "stop" and any(isinstance(e, Accepted) for e in events):
            return {"ok": True, "message": "止损单已挂上，价格触及后自动转市价卖出"}
        if any(isinstance(e, Rejected) for e in events):
            reason = next(e.reason for e in events if isinstance(e, Rejected))
            reasons = {
                RejectReason.INSUFFICIENT_LIQUIDITY: ("无法全部成交，委托已按规则撤销（盘口流动性不足）"
                                                      if order_type in ("fok", "ioc")
                                                      else "盘口流动性不足，本次未能成交"),
                RejectReason.DUPLICATE_CLIENT_ID: "重复的委托编号，已拒绝",
                RejectReason.CIRCUIT_BREAKER: "触发熔断，暂停撮合",
                RejectReason.NOT_MARKETABLE: "价格不在可成交范围，委托未成交",
                RejectReason.INVALID: "委托参数不合法：检查整手、报价单位与涨跌幅限制",
            }
            return {"ok": False, "message": reasons.get(reason, "订单被拒绝")}
        filled = sum(e.qty for e in events if isinstance(e, Trade))
        hints = self._risk_hints(world, side, qty, price)
        message = f"已受理{'，成交 %d 股' % filled if filled else ''}"
        if hints:
            message += "｜风险提示：" + "；".join(hints)
        result = {"ok": True, "message": message, "hints": hints}
        if idem:
            self.seen[idem] = result
        return result

    def cancel(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = self.key(str(payload.get("market", "CN")), str(payload.get("stock", "AAA")))
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        self._log("cancel", payload)
        order_id = int(payload.get("order_id", 0))
        order = world.book.order(order_id)
        if order is None or order.account != PLAYER:
            return {"ok": False, "message": "只能撤自己的挂单"}
        events = world.cancel_order(order_id, self._ts(key))
        ok = any(isinstance(e, Cancelled) for e in events)
        return {"ok": ok, "message": "已撤销" if ok else "撤单失败"}

    def bond(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = self.key(str(payload.get("market", "CN")), str(payload.get("stock", "AAA")))
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        try:
            qty = int(payload.get("qty", 0))
        except (TypeError, ValueError):
            return {"ok": False, "message": "数量不合法"}
        if qty == 0:
            return {"ok": False, "message": "数量不能为零"}
        ok = world.trade_bond(world.agent(PLAYER), qty, self._ts(key), f"ui:bond:{self.cursor}:{qty}")
        if not ok:
            return {"ok": False, "message": "债券交易失败：检查现金或持仓"}
        side = "买入" if qty > 0 else "卖出"
        return {"ok": True, "message": f"债券{side}成交（模型价 {world.bond.price() / 100:.2f}）"}

    def convert(self, payload: dict[str, Any]) -> dict[str, Any]:
        direction = str(payload.get("direction", "CN2US"))
        amount = int(payload.get("amount", 0))
        if amount <= 0:
            return {"ok": False, "message": "金额必须为正"}
        self._log("convert", payload)
        try:
            if direction == "CN2US":
                received = self.multi.convert(
                    "CN:AAA", "US:USX", PLAYER, PLAYER, amount, 50, self._ts("CN:AAA"), f"fx:{self.cursor}:{amount}"
                )
                return {"ok": True, "message": f"换汇成功，到账 {received / 100:.2f} 美元"}
            received = self.multi.convert(
                "US:USX", "CN:AAA", PLAYER, PLAYER, amount, 50, self._ts("US:USX"), f"fx:{self.cursor}:{amount}"
            )
            return {"ok": True, "message": f"换汇成功，到账 {received / 100:.2f} 元"}
        except (ValueError, KeyError) as exc:
            return {"ok": False, "message": f"换汇失败：{exc}"}

    def _intraday_in_progress(self) -> bool:
        return any(link.market._day_state is not None for link in self.multi.markets.values())

    def advance_boundary(self, payload: dict[str, Any]) -> dict[str, Any]:
        """盘中分段推进：上午收盘 / 下午开盘 / 收盘。"""
        boundary = str(payload.get("boundary", ""))
        labels = {"morning": "上午收盘", "afternoon": "下午开盘", "close": "收盘"}
        if boundary not in labels:
            return {"ok": False, "message": "未知会话边界"}
        if self.paused:
            return {"ok": False, "message": "时间已暂停"}
        if self.cursor >= len(self.days):
            return {"ok": False, "message": "已经到最后一个交易日", "finished": True}
        day = self.days[self.cursor]
        self._log("boundary", {"day": day.isoformat(), "boundary": boundary})
        result = self.multi.advance(boundary, day)
        if result["finished"]:
            self.cursor += 1
            self.check_alerts()
            if self.store is not None:
                world = self.cn.worlds["AAA"]
                self.store.save_snapshot(self.world_id, self.cursor, dumps(world), world.chain.head)
            return {"ok": True, "message": f"{day.isoformat()} 已收盘", "finished": True,
                    "boundary": boundary}
        return {"ok": True, "message": f"{day.isoformat()} {labels[boundary]}", "finished": False,
                "boundary": boundary}

    def step(self) -> dict[str, Any]:
        if self.paused:
            return {"ok": False, "message": "时间已暂停，请先继续"}
        if self.cursor >= len(self.days):
            return {"ok": False, "message": "已经到最后一个交易日"}
        if self._intraday_in_progress():
            return {"ok": False, "message": "当天还在盘中，请先推进到收盘"}
        day = self.days[self.cursor]
        self._log("step", {"day": day.isoformat()})
        self.multi.run_day(day)
        self.cursor += 1
        self.check_alerts()
        if self.store is not None:
            world = self.cn.worlds["AAA"]
            self.store.save_snapshot(self.world_id, self.cursor, dumps(world), world.chain.head)
        return {"ok": True, "message": f"{day.isoformat()} 已收盘"}




TEACHER_PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>GFMS 教师控制台</title>
<style>body{background:#0b1220;color:#e2e8f0;font-family:"Microsoft YaHei",system-ui;margin:0;padding:20px}
.card{background:#121a2b;border:1px solid #1f2b42;border-radius:10px;padding:14px;margin-bottom:12px}
button,input,select{background:#0e1728;color:#e2e8f0;border:1px solid #1f2b42;border-radius:6px;padding:6px 10px;margin:2px}
table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:6px;border-bottom:1px dashed #1b2438;font-size:13px}
.muted{color:#94a3b8;font-size:12px}</style></head><body>
<h2>GFMS 教师控制台 <span class="muted">模拟世界 · 课堂模式</span></h2>
<div class="card"><b>情景库</b><div id="scenarios" class="muted">加载中…</div></div>
<div class="card">开课：
种子 <input id="seed" type="number" value="20261202" style="width:130px">
天数 <input id="days" type="number" value="60" style="width:70px">
学生 <input id="students" type="text" value="学生甲,学生乙" style="width:220px">
<button onclick="runClass()">运行课堂</button>
<button onclick="exportScores()">导出评分 CSV</button><span id="msg" class="muted"></span></div>
<div class="card"><b>评分</b>（风险调整后表现，含运气百分位）
<table><thead><tr><th>学生</th><th>收益</th><th>波动</th><th>风险调整</th><th>成交笔数</th><th>运气百分位</th></tr></thead>
<tbody id="rows"></tbody></table></div>
<script>
async function get(path){const r=await fetch(path);return r.json();}
async function post(path,body){const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});return r.json();}
(async()=>{const d=await get('/api/classroom/scenarios');
 document.getElementById('scenarios').innerHTML=d.scenarios.map(s=>`<div>· <b>${s.name}</b> —— ${s.mechanism}<br><span class="muted">目标：${s.goal}｜问题：${s.questions.join(' / ')}</span></div>`).join('');})();
async function exportScores(){
 const seed=+document.getElementById('seed').value, days=+document.getElementById('days').value;
 const students=document.getElementById('students').value.split(',').map(x=>x.trim()).filter(Boolean);
 const d=await post('/api/classroom/export',{seed,days,students});
 if(!d.ok){ document.getElementById('msg').textContent=d.message; return; }
 const blob=new Blob([d.content],{type:'text/csv;charset=utf-8'});
 const a=document.createElement('a'); a.href=URL.createObjectURL(blob); a.download=d.filename; a.click();
}
async function runClass(){
 const seed=+document.getElementById('seed').value, days=+document.getElementById('days').value;
 const students=document.getElementById('students').value.split(',').map(x=>x.trim()).filter(Boolean);
 const d=await post('/api/classroom/run',{seed,days,students});
 document.getElementById('msg').textContent=d.ok?'完成':d.message;
 document.getElementById('rows').innerHTML=(d.students||[]).map(s=>`<tr><td>${s.name}</td><td>${(s.return*100).toFixed(2)}%</td><td>${(s.volatility*100).toFixed(2)}%</td><td>${s.risk_adjusted.toFixed(3)}</td><td>${s.trades}</td><td>${s.luck_percentile}%</td></tr>`).join('');
}
</script></body></html>"""

ADMIN_PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>GFMS 管理控制台</title>
<style>body{background:#0b1220;color:#e2e8f0;font-family:"Microsoft YaHei",system-ui;margin:0;padding:20px}
.card{background:#121a2b;border:1px solid #1f2b42;border-radius:10px;padding:14px;margin-bottom:12px}
button,input,select{background:#0e1728;color:#e2e8f0;border:1px solid #1f2b42;border-radius:6px;padding:6px 10px;margin:2px}
table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:4px;border-bottom:1px dashed #1b2438;font-size:13px}
.ok{color:#22c55e}.warn{color:#f59e0b}</style></head><body>
<h2>GFMS 管理控制台 <span style="font-size:12px;color:#f59e0b">模拟世界</span></h2>
<div class="card">时间：
<button onclick="act('pause')">暂停</button><button onclick="act('resume')">继续</button>
<button onclick="act('halt')">临时停牌</button>
<button onclick="act('resume_trading')">恢复交易</button>
<button onclick="stepDay()">推进一天</button>
<button onclick="stepBoundary('morning')">上午收盘</button>
<button onclick="stepBoundary('afternoon')">下午开盘</button>
<button onclick="stepBoundary('close')">到收盘</button>
跳转 <input id="jdays" type="number" value="5" style="width:60px"> 天
<button onclick="jumpDays()">向前跳转</button>
<span id="clock"></span></div>
<div class="card">政策操作（只改政策利率，其余按模型传导）：
<select id="pmk">__STOCK_OPTIONS__</select>
<button onclick="policy('raise',25)">加息 25bp</button>
<button onclick="policy('raise',50)">加息 50bp</button>
<button onclick="policy('cut',25)">降息 25bp</button>
<button onclick="policy('cut',50)">降息 50bp</button>
<span id="pmsg"></span></div>
<div class="card">事件注入（幅度按原型区间分档，不能凭空填）：
<select id="mk">__STOCK_OPTIONS__</select>
<select id="proto">
<option value="supply_shock">供给冲击</option>
<option value="demand_slump">需求走弱</option>
<option value="policy_tightening">政策收紧</option>
<option value="energy_spike">能源价格</option>
<option value="port_closure">港口停运</option>
<option value="sector_boom">行业景气</option>
<option value="factory_fire">厂区事故</option>
<option value="credit_downgrade">信用下调</option>
</select>
<select id="sev">
<option value="light">轻</option><option value="medium" selected>中</option>
<option value="heavy">重</option><option value="extreme">极端</option>
</select>
<input id="days" type="number" value="3" style="width:60px" title="持续天数">
<button onclick="inject()">注入事件</button><span id="msg"></span></div>
<div class="card">传闻实验：
<input id="rumor-eff" type="number" value="-150" style="width:80px">
<button onclick="rumor('spread')">放出传闻</button>
<button onclick="rumor('clarify')">官方澄清</button><span id="rumor-msg"></span></div>
<div class="card">区域冲击：
<select id="region"><option value="port">港口停运</option><option value="flood">区域洪涝</option></select>
<input id="reff" type="number" value="-300" style="width:90px">
<button onclick="regionShock()">注入</button><span id="rmsg"></span></div>
<div class="card">世界线分叉：
第 <input id="fday" type="number" value="0" style="width:60px"> 天，
<select id="fpreset"><option value="">不扰动</option><option value="calm">平静</option>
<option value="standard">标准</option><option value="turbulent">动荡</option><option value="stress">极端压力</option></select>
<button onclick="forkLine()">分叉</button><span id="fmsg"></span></div>
<div class="card">混沌预设：
<select id="preset"><option value="calm">平静课堂</option><option value="standard" selected>标准</option>
<option value="turbulent">动荡</option><option value="stress">极端压力</option></select>
<button onclick="usePreset()">切换</button><span id="psmsg"></span></div>
<div class="card">参数旋钮：
风险偏移 <input id="rb" type="number" value="0" style="width:60px">
维持金加成 <input id="mb" type="number" value="0" style="width:60px">
事件频率% <input id="er" type="number" value="100" style="width:70px">
做市价差% <input id="ms" type="number" value="100" style="width:70px">
<button onclick="applyParams()">应用</button><span id="pmsg"></span></div>
<div class="card">管理视图：
<button onclick="loadEconomy()">经济体</button>
<button onclick="loadCompanies()">公司</button>
<button onclick="loadUsers()">用户</button>
<button onclick="loadFlows()">六部门与资金流</button>
<div id="admin-extra" class="muted" style="margin-top:8px"></div></div>
<div class="card">批量种子实验：
<input id="seeds" type="number" value="10" style="width:70px">
<input id="bdays" type="number" value="60" style="width:70px">
<button onclick="batch()">运行</button><span id="bmsg"></span></div>
<div class="card" id="markets"></div>
<div class="card"><h3>审计日志</h3><div id="audit"></div></div>
<script>
let NAME_ADMIN = {};
const nameOfAdmin = code => NAME_ADMIN[code] || code;
(async () => {
  try {
    const data = await (await fetch('/api/names')).json();
    NAME_ADMIN = data.names || {};
  } catch(e) {}
})();
async function refresh(){
 const s = await (await fetch('/api/admin/status')).json();
 document.getElementById('clock').textContent = `第 ${s.day} 个交易日 · ${s.paused?'已暂停':'运行中'} · 速度 ${s.speed}`;
 const rows = Object.entries(s.markets).map(([k,m]) =>
  `<tr><td>${nameOfAdmin(k.split(':')[1] || k)}<small style="opacity:.55;margin-left:4px">${k}</small></td><td>${m.last_price??'-'}</td><td>${m.trades}</td>`+
  `<td class="${m.invariants.currency===0?'ok':'warn'}">${m.invariants.currency}</td>`+
  `<td class="${m.invariants.securities===0?'ok':'warn'}">${m.invariants.securities}</td>`+
  `<td>${m.events.length}</td><td>${m.digest}…</td></tr>`).join('');
 document.getElementById('markets').innerHTML =
  `<h3>市场状态</h3><table><tr><th>市场</th><th>最新价</th><th>成交</th><th>本币总额</th><th>证券总额</th><th>活跃事件</th><th>摘要</th></tr>${rows}</table>`;
 document.getElementById('audit').innerHTML = s.audit.map(a => `<div>${JSON.stringify(a)}</div>`).join('') || '没有记录';
}
async function post(url, body){ const r = await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}); const d = await r.json(); document.getElementById('msg').textContent = d.message||''; refresh(); return d; }

async function get(path){const r=await fetch(path);return r.json();}
async function loadEconomy(){
 const mk = (document.getElementById('mk').value || 'CN:AAA').split(':')[0];
 const d = await get('/api/admin/economy?market=' + mk);
 const rows = Object.entries(d.latent || {}).map(([k,v]) => `<tr><td>${k}</td><td>${(v/100).toFixed(2)}</td></tr>`).join('');
 const pub = Object.entries(d.published || {}).map(([k,v]) => `<tr><td>${k}</td><td>${v === null ? '未公布' : (v/100).toFixed(2)}</td></tr>`).join('');
 document.getElementById('admin-extra').innerHTML = `<h3>经济体：${d.market}</h3><table><tr><th>潜变量</th><th>值</th></tr>${rows}</table><h3>已公布</h3><table><tr><th>指标</th><th>值</th></tr>${pub}</table>`;
}
async function loadCompanies(){
 const mk = (document.getElementById('mk').value || 'CN:AAA').split(':')[0];
 const d = await get('/api/admin/companies?market=' + mk);
 const rows = (d.companies || []).map(c => `<tr><td>${c.stock}</td><td>${c.industry}</td><td>${c.price === null ? '-' : (c.price/100).toFixed(2)}</td><td>${c.trades}</td><td>${c.delisted ? '已退市' : '正常'}</td><td>${c.interventions}</td></tr>`).join('');
 document.getElementById('admin-extra').innerHTML = `<h3>公司：${d.market}</h3><table><tr><th>代码</th><th>行业</th><th>最新价</th><th>成交</th><th>状态</th><th>干预</th></tr>${rows}</table>`;
}
async function loadUsers(){
 const d = await get('/api/admin/users');
 const rows = (d.users || []).map(u => `<tr><td>${u.name}</td><td>${u.role}</td></tr>`).join('');
 document.getElementById('admin-extra').innerHTML = `<h3>用户</h3><p class="muted">${d.note}</p><table><tr><th>账号</th><th>角色</th></tr>${rows || '<tr><td colspan="2">无</td></tr>'}</table>`;
}
async function loadFlows(){
 const d = await get('/api/sfc');
 const sectors = (d.sectors || []).map(s => `<tr><td>${s.label}</td><td>${s.net_worth}</td></tr>`).join('');
 const flows = (d.flows || []).map(f => `<tr><td>${f.from}</td><td>${f.to}</td><td>${f.amount}</td></tr>`).join('');
 document.getElementById('admin-extra').innerHTML = `<h3>六部门净资产</h3><table><tr><th>部门</th><th>净资产</th></tr>${sectors}</table><h3>资金流</h3><table><tr><th>从</th><th>到</th><th>金额</th></tr>${flows}</table>`;
}

function act(action){ post('/api/admin/time', {action}); }
function stepDay(){ post('/api/step', {}); }
function stepBoundary(boundary){ post('/api/admin/boundary', {boundary}); }
function jumpDays(){ post('/api/admin/time', {action:'jump', days:+document.getElementById('jdays').value}); }
async function rumor(action){
 const body = {market:'CN', stock:'AAA'};
 if(action === 'clarify') body.action = 'clarify';
 else body.effect_bps = Number(document.getElementById('rumor-eff').value);
 const r = await fetch('/api/admin/rumor',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 const d = await r.json();
 document.getElementById('rumor-msg').textContent = d.message || '';
 refresh();
}
async function regionShock(){
 const r = await fetch('/api/admin/region',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({region:document.getElementById('region').value, effect_bps:Number(document.getElementById('reff').value)})});
 const d = await r.json();
 document.getElementById('rmsg').textContent = d.ok ? d.message : d.message;
 refresh();
}
async function forkLine(){
 const r = await fetch('/api/admin/fork',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({market:'CN', stock:'AAA', day:Number(document.getElementById('fday').value), preset:document.getElementById('fpreset').value || null})});
 const d = await r.json();
 document.getElementById('fmsg').textContent = d.ok
   ? `#${d.fork.id} 父线 ${(d.fork.parent_price/100).toFixed(2)} / 子线 ${(d.fork.child_price/100).toFixed(2)}`
   : d.message;
 refresh();
}
async function usePreset(){
 const r = await fetch('/api/admin/preset',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({market:'CN', stock:'AAA', preset:document.getElementById('preset').value})});
 const d = await r.json();
 document.getElementById('psmsg').textContent = d.message || '';
 refresh();
}
async function applyParams(){
 const r = await fetch('/api/admin/params',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
  market:'CN', stock:'AAA', action:'set',
  risk_bias:Number(document.getElementById('rb').value),
  maintenance_bonus:Number(document.getElementById('mb').value),
  event_rate_pct:Number(document.getElementById('er').value),
  mm_spread_pct:Number(document.getElementById('ms').value)})});
 const d = await r.json();
 document.getElementById('pmsg').textContent = d.ok ? `已应用：事件${d.params.event_rate_pct}% 价差${d.params.mm_spread_pct}%` : d.message;
 refresh();
}
async function batch(){
 const r = await fetch('/api/admin/batch',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({seeds:Number(document.getElementById('seeds').value), days:Number(document.getElementById('bdays').value)})});
 const d = await r.json();
 document.getElementById('bmsg').textContent = d.ok ? `均值 ${(d.mean*100).toFixed(2)}%，区间 ${(d.min*100).toFixed(2)}% ~ ${(d.max*100).toFixed(2)}%` : d.message;
 refresh();
}
async function inject(){
 const [market, stock] = document.getElementById('mk').value.split(':');
 const d = await post('/api/admin/inject', {
   market, stock,
   prototype: document.getElementById('proto').value,
   severity: document.getElementById('sev').value,
   days: Number(document.getElementById('days').value)
 });
 document.getElementById('msg').textContent = d.message || '';
 refresh();
}
async function policy(action, bps){
 const [market, stock] = document.getElementById('pmk').value.split(':');
 const d = await post('/api/admin/policy', {market, stock, action, bps});
 document.getElementById('pmsg').textContent = d.message || '';
 refresh();
}
refresh();
</script></body></html>"""

class Handler(BaseHTTPRequestHandler):
    terminal: Terminal
    page: bytes

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if content_type.startswith("text/html"):
            # 页面与代码一起更新，禁止浏览器缓存旧界面
            self.send_header("Cache-Control", "no-store, must-revalidate")
        self.end_headers()
        self.wfile.write(body)


    def _token(self) -> str | None:
        header = self.headers.get("X-Auth-Token")
        if header:
            return header
        query = parse_qs(urlparse(self.path).query)
        return query.get("token", [None])[0]

    def _require(self, roles: set[Role]) -> bool:
        if not self.terminal.auth_enabled:
            return True
        if self.terminal.users.allowed(self._token(), roles):
            return True
        self._json({"ok": False, "message": "需要登录且角色不足"}, 403)
        return False

    def _json(self, payload: Any, status: int = 200) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if self.terminal.auth_enabled:
            if parsed.path == "/admin" or parsed.path.startswith("/api/admin/"):
                if not self._require(ADMIN_ROLES):
                    return
            elif parsed.path in ("/teacher", "/api/reveal", "/api/classroom/scenarios"):
                if not self._require(TEACHER_ROLES):
                    return
        self._do_GET(parsed)
        return

    def _do_GET(self, parsed) -> None:  # noqa: N802
        if parsed.path in ("/", "/index.html"):
            return self._send(200, self.page, "text/html; charset=utf-8")
        if parsed.path == "/admin":
            page = ADMIN_PAGE.replace("__STOCK_OPTIONS__", STOCK_OPTIONS)
            return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
        if parsed.path == "/teacher":
            return self._send(200, TEACHER_PAGE.encode("utf-8"), "text/html; charset=utf-8")
        if parsed.path == "/api/events/stats":
            query = parse_qs(parsed.query)
            return self._json(
                self.terminal.event_stats(query.get("market", ["CN"])[0], query.get("stock", ["AAA"])[0])
            )
        if parsed.path == "/api/news/stats":
            query = parse_qs(parsed.query)
            return self._json(
                self.terminal.news_stats(query.get("market", ["CN"])[0], query.get("stock", ["AAA"])[0])
            )
        if parsed.path == "/api/news":
            query = parse_qs(parsed.query)
            return self._json(
                self.terminal.news_for(
                    query.get("market", ["CN"])[0],
                    query.get("stock", ["AAA"])[0],
                    query.get("date", [self.terminal.days[0].isoformat()])[0],
                )
            )
        if parsed.path == "/api/scenario":
            query = parse_qs(parsed.query)
            return self._json(
                self.terminal.scenario(query.get("key", ["rate_hike"])[0], int(query.get("seed", ["1"])[0]))
            )
        if parsed.path == "/api/facts":
            query = parse_qs(parsed.query)
            return self._json(
                self.terminal.facts(query.get("market", ["CN"])[0], query.get("stock", ["AAA"])[0])
            )
        if parsed.path == "/api/reveal":
            query = parse_qs(parsed.query)
            return self._json(
                self.terminal.reveal(query.get("market", ["CN"])[0], query.get("stock", ["AAA"])[0])
            )
        if parsed.path == "/api/sfc":
            world = self.terminal.multi.markets["CN:AAA"].market
            self._json({"ok": True, **world.sfc.summary()})
            return
        if parsed.path == "/api/admin/overview":
            query = parse_qs(parsed.query)
            self._json(self.terminal.admin_overview(query.get("market", ["CN"])[0]))
            return
        if parsed.path == "/api/admin/economy":
            query = parse_qs(parsed.query)
            self._json(self.terminal.admin_economy(query.get("market", ["CN"])[0]))
            return
        if parsed.path == "/api/admin/companies":
            query = parse_qs(parsed.query)
            self._json(self.terminal.admin_companies(query.get("market", ["CN"])[0]))
            return
        if parsed.path == "/api/admin/users":
            self._json(self.terminal.admin_users())
            return
        if parsed.path == "/api/portfolio":
            self._json(self.terminal.portfolio())
            return
        if parsed.path == "/api/ledger":
            self._json(self.terminal.ledger_detail())
            return
        if parsed.path == "/api/fees":
            self._json(self.terminal.fees_detail())
            return
        if parsed.path == "/api/health":
            self._json(self.terminal.health())
            return
        if parsed.path == "/api/export/trades":
            query = parse_qs(parsed.query)
            self._json(self.terminal.export_trades(query.get("market", ["CN"])[0],
                                                   query.get("stock", ["AAA"])[0]))
            return
        if parsed.path == "/api/company":
            query = parse_qs(parsed.query)
            self._json(self.terminal.company_detail(query.get("market", ["CN"])[0],
                                                    query.get("stock", ["AAA"])[0]))
            return
        if parsed.path == "/api/version":
            self._json({"ok": True, "version": APP_VERSION, "started_at": _APP_START})
            return
        if parsed.path == "/api/model":
            self._json(self.terminal.model_relations())
            return
        if parsed.path == "/api/names":
            self._json(self.terminal.names())
            return
        if parsed.path == "/api/search":
            query = parse_qs(parsed.query)
            self._json(self.terminal.search(query.get("q", [""])[0]))
            return
        if parsed.path == "/api/calendar":
            query = parse_qs(parsed.query)
            self._json(self.terminal.economic_calendar(query.get("market", ["CN"])[0],
                                                       int(query.get("days", ["10"])[0])))
            return
        if parsed.path == "/api/classroom/scenarios":
            self._json(self.terminal.classroom_scenarios())
            return
        if parsed.path == "/api/gold":
            world = self.terminal.multi.markets["CN:AAA"].market
            self._json({"ok": True, **world.gold.explain()})
            return
        if parsed.path == "/api/risk":
            query = parse_qs(parsed.query)
            return self._json(self.terminal.risk(int(query.get("window", ["20"])[0])))
        if parsed.path == "/api/breadth":
            query = parse_qs(parsed.query)
            return self._json(self.terminal.breadth(query.get("market", ["CN"])[0]))
        if parsed.path == "/api/index":
            return self._json(self.terminal.index())
        if parsed.path == "/api/industry":
            query = parse_qs(parsed.query)
            default_industry = INDUSTRIES[0]
            return self._json(self.terminal.industry(query.get("name", [default_industry])[0]))
        if parsed.path == "/api/report":
            query = parse_qs(parsed.query)
            html_doc = self.terminal.report(query.get("market", ["CN"])[0], query.get("stock", ["AAA"])[0])
            return self._send(200, html_doc.encode("utf-8"), "text/html; charset=utf-8")
        if parsed.path == "/api/summary":
            query = parse_qs(parsed.query)
            return self._json(
                self.terminal.summary(query.get("market", ["CN"])[0], query.get("stock", ["AAA"])[0])
            )
        if parsed.path == "/api/review":
            query = parse_qs(parsed.query)
            return self._json(
                self.terminal.review(query.get("market", ["CN"])[0], query.get("stock", ["AAA"])[0])
            )
        if parsed.path == "/api/history":
            query = parse_qs(parsed.query)
            return self._json(
                self.terminal.history(query.get("market", ["CN"])[0], query.get("stock", ["AAA"])[0])
            )
        if parsed.path == "/api/limitations":
            return self._json({"ok": True, "disclaimer": DISCLAIMER, "limitations": list(LIMITATIONS)})
        if parsed.path == "/api/watchlist":
            return self._json(self.terminal.watchlist_state())
        if parsed.path == "/api/bars":
            query = parse_qs(parsed.query)
            return self._json(
                self.terminal.bars(
                    query.get("market", ["CN"])[0],
                    query.get("stock", ["AAA"])[0],
                    query.get("period", ["day"])[0],
                )
            )
        if parsed.path == "/api/explain":
            query = parse_qs(parsed.query)
            return self._json(
                self.terminal.explain(
                    query.get("market", ["CN"])[0],
                    query.get("stock", ["AAA"])[0],
                    int(query.get("trade_id", ["0"])[0] or 0),
                )
            )
        if parsed.path == "/api/admin/sessions":
            return self._json(self.terminal.admin_sessions())
        if parsed.path == "/api/admin/status":
            return self._json(self.terminal.admin_state())
        if parsed.path == "/api/state":
            query = parse_qs(parsed.query)
            market = query.get("market", ["CN"])[0]
            stock = query.get("stock", [MARKETS.get(market, ("AAA",))[0]])[0]
            return self._json(self.terminal.state(market, stock))
        self._json({"ok": False, "message": "not found"}, 404)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/login":
            self._handle_login()
            return
        if self.terminal.auth_enabled and path.startswith("/api/admin/"):
            if not self._require(ADMIN_ROLES):
                return
        if self.terminal.auth_enabled and path in ("/api/classroom/run", "/api/reveal"):
            if not self._require(TEACHER_ROLES):
                return
        self._do_POST()
        return

    def _handle_login(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return self._json({"ok": False, "message": "请求体不是合法 JSON"}, 400)
        token = self.terminal.users.login(str(payload.get("name", "")), str(payload.get("password", "")))
        if token is None:
            self._json({"ok": False, "message": "用户名或口令错误"}, 401)
            return
        role = self.terminal.users.role_of(token)
        self._json({"ok": True, "token": token, "role": role.value if role else ""})

    def _do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return self._json({"ok": False, "message": "请求体不是合法 JSON"}, 400)
        routes = {
            "/api/watchlist": self.terminal.watch,
            "/api/alert": self.terminal.set_alert,
            "/api/admin/time": self.terminal.admin_time,
            "/api/admin/boundary": self.terminal.advance_boundary,
            "/api/classroom/run": self.terminal.classroom_run,
            "/api/classroom/export": self.terminal.classroom_export,
            "/api/admin/inject": self.terminal.admin_inject,
            "/api/admin/policy": self.terminal.admin_policy,
            "/api/admin/batch": self.terminal.admin_batch,
            "/api/admin/region": self.terminal.admin_region,
            "/api/admin/rumor": self.terminal.admin_rumor,
            "/api/admin/params": self.terminal.admin_params,
            "/api/admin/preset": self.terminal.admin_preset,
            "/api/admin/fork": self.terminal.admin_fork,
            "/api/order": self.terminal.place,
            "/api/cancel": self.terminal.cancel,
            "/api/convert": self.terminal.convert,
            "/api/bond": self.terminal.bond,
            "/api/step": lambda _payload: self.terminal.step(),
            "/api/tick": lambda payload: self.terminal.tick(
                int(payload.get("minutes", 15)),
                payload.get("seconds")),
            "/api/admin/capital": self.terminal.admin_capital,
        }
        handler = routes.get(self.path)
        if handler is None:
            return self._json({"ok": False, "message": "not found"}, 404)
        try:
            self._json(handler(payload))
        except (ValueError, KeyError, TypeError) as exc:
            self._json({"ok": False, "message": f"参数错误：{exc}"}, 400)


def create_server(port: int = DEFAULT_PORT, seed: int = 20_261_202, db: str | None = None,
                  auth: bool = False, crowd_size: int = 2_000) -> HTTPServer:
    page = (Path(__file__).with_name("static") / "index.html").read_bytes()
    store = Store(db) if db else None
    terminal = Terminal(seed=seed, store=store, crowd_size=crowd_size)
    terminal.auth_enabled = bool(auth)
    handler = type("BoundHandler", (Handler,), {"terminal": terminal, "page": page})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.request_queue_size = 64
    server.daemon_threads = True
    return server


def main() -> None:
    import argparse
    import webbrowser

    parser = argparse.ArgumentParser(description="GFMS 最小交易终端")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--seed", type=int, default=20_261_202)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--db", type=str, default=None)
    args = parser.parse_args()
    server = create_server(port=args.port, seed=args.seed, db=args.db)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"GFMS 终端已启动：{url}")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("已停止")


if __name__ == "__main__":
    main()
