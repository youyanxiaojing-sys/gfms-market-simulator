"""最小交易终端：中国三只股票 + 美式一只，可换汇，单线程 HTTP 服务。

I8 单写者：所有世界状态修改都发生在服务线程里，HTTP 请求排队执行。
"""

from __future__ import annotations

import hashlib
import json
import pickle
import threading
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from gfms.core import ruleset as rs
from gfms.core.bars import Bar, aggregate, daily_bars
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
from gfms.content.reality import (
    RealityProfile,
    load_profile,
    run_scenario,
    save_profile,
)
from gfms.core.ledger import AccountType
from gfms.core.store import Store
from gfms.lab.snapshot import dumps, loads
from gfms.lab.journal import (
    JOURNAL_COLUMNS,
    SimpleTrade,
    build_journal,
    build_roster,
    build_timeline,
    to_csv,
    to_jsonl,
)
from gfms.lab.worldline import compare_lines  # noqa: F401  （fork_line 已被时光机存档取代，保留模块给测试用）
import lzma
import threading as _threading

# 时光机存档要瘦身：裁掉不参与决策的历史流水，否则一天几十 MB。
# __getstate__ 只在序列化那一刻临时挂上，序列化完立刻摘掉，不影响活对象和主存档逻辑。
_SLIM_LOCK = _threading.Lock()
_ORIG_GETSTATE: dict[type, object] = {}


def _slim_ledger_getstate(self):
    d = self.__dict__.copy()
    journal = d.get("_journal") or []
    if len(journal) > 2_000:
        d["_journal"] = journal[-2_000:]
        d["_by_key"] = {txn.idempotency_key: txn for txn in d["_journal"]}
    return d


def _keep_last_session(world_dict: dict, key: str, cap: int) -> None:
    """把成交流水裁到「最后一个交易日的全部 + 更早的少量」，而不是只留最后 N 条。

    为什么要按整天裁：分时图是拿成交流水按分钟聚合出来的。只留最后 300 条的话，
    300 条可能只够覆盖当天十几分钟，画出来就是一片死平线（实测 240 根里 235 根
    是一字线）。按整天保留，分时图永远画得完整。
    为什么不清空更早的：定盘价、涨跌幅这些要看最近几笔，留一点当参考。
    体积：一天成交几千笔、每笔几十字节，也就几百 KB，比一天一个完整快照便宜得多。
    """
    seq = world_dict.get(key)
    if not isinstance(seq, list) or not seq:
        return
    if len(seq) <= cap:
        return
    calendar = world_dict.get("calendar")
    last_day = None
    try:
        last_day = calendar.local_date(seq[-1].ts)
    except Exception:
        last_day = None
    if last_day is None:
        world_dict[key] = seq[-cap:]
        return
    # 从尾部往前找：同一天的全部留住，再多留一点前一天尾巴
    cut = len(seq)
    kept_days = 0
    for index in range(len(seq) - 1, -1, -1):
        try:
            day = calendar.local_date(seq[index].ts)
        except Exception:
            break
        if day != last_day:
            if kept_days > 0:
                cut = index + 1
                break
            kept_days += 1
        cut = index
    tail = seq[cut:]
    if len(tail) > cap * 8:          # 极端情况兜底，别让存档爆掉
        world_dict[key] = tail[-cap * 8:]
    else:
        world_dict[key] = tail


def _slim_world_getstate(self):
    d = self.__dict__.copy()
    # 成交流水按「最后一个交易日整天」保留：分时图靠它聚合，
    # 只留 N 条会画出一片死平线（详见 _keep_last_session 的说明）。
    _keep_last_session(d, "trades", 300)
    for attr, keep in (("causal_log", 150), ("event_history", 300)):
        seq = d.get(attr)
        if isinstance(seq, list) and len(seq) > keep:
            d[attr] = seq[-keep:]
    # 挂单的 client 映射只留还挂在盘口上的：裁光了恢复后就没法撤单。
    book = d.get("book")
    try:
        active = set(book._orders) | set(book._stops)
    except Exception:
        active = set()
    frozen = d.get("_frozen_client")
    if isinstance(frozen, dict):
        kept = {oid: cid for oid, cid in frozen.items() if oid in active}
        d["_frozen_client"] = kept
        d["_frozen_by_client"] = {cid: oid for oid, cid in kept.items()}
    return d


def slim_dumps(state) -> bytes:
    """序列化完整终端状态，但把纯展示用的历史流水裁掉，体积约降到四成。"""
    from gfms.core.ledger import Ledger
    from gfms.lab.market import MarketWorld

    with _SLIM_LOCK:
        patched = []
        for cls, fn in ((Ledger, _slim_ledger_getstate), (MarketWorld, _slim_world_getstate)):
            had = cls.__dict__.get("__getstate__")
            _ORIG_GETSTATE[cls] = had
            cls.__getstate__ = fn
            patched.append(cls)
        try:
            return pickle.dumps(state, protocol=pickle.HIGHEST_PROTOCOL)
        finally:
            for cls in patched:
                had = _ORIG_GETSTATE.pop(cls, None)
                if had is None:
                    try:
                        delattr(cls, "__getstate__")
                    except AttributeError:
                        pass
                else:
                    cls.__getstate__ = had
from gfms.content.crowd_names import crowd_alias, role_of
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

# 落盘和「彻底重置」必须互斥。
# 踩过的坑：重置时先把库清空、再装上第 0 天的新世界，可这个请求之前那个请求
# 还卡在 _do_POST 收尾的那句 _save_state()，它拿着旧世界（第 188 天）往刚清空的
# 库里又写了一份——清了个寂寞。用一把模块级锁把「写盘」和「清库」串起来，
# 再给旧世界打上死亡标记，让它后面的写盘直接作废。
_STATE_LOCK = threading.RLock()
STOCK_OPTIONS = "".join(
    f'<option value="{market}:{stock}">{COMPANY_NAMES.get(stock, stock)}（{stock}）</option>'
    for market, stocks in MARKETS.items() for stock in stocks
)

# 复盘包里的说明书：学生拿到一堆 CSV，第一眼得知道每列是干什么的。
_README = """GFMS 模拟世界复盘包
市场：{market}　股票：{stock}（{name}）
这一局：{days} 个交易日、{trades} 笔成交、{crowd} 个散户

包里四张表：

1) {market}-{stock}-成交明细.csv
   一行一笔成交。谁卖给谁、什么价、多少量、成交金额，
   买卖双方当时的身份和画像，成交后各自还剩多少股、多少钱，
   那天的涨跌幅、当天的新闻和事件，以及如果这一笔是玩家做的，
   玩家当时的持股、现金和累计收益。
   —— 想看"某个散户为什么这么干、干完赚没赚"，在这张表里筛他的编号，按时间往下读。

2) {market}-{stock}-散户名录.csv
   每个散户一行：编号、画像、风格、风险档位、行业信心、
   初始持股、当前持股、当前现金、累计买卖、加权买入成本、已实现盈亏、成交笔数。
   —— 想知道"这个市场里谁是真高手、谁是韭菜"，按已实现盈亏排序。

3) {market}-{stock}-逐日时间线.csv
   每个交易日一行：开高低收、涨跌幅、成交量、振幅，以及那天出了什么新闻、什么事件。
   —— 想复盘"这天为什么跌"，先看这张表，再回成交明细里查那天的成交。

4) {market}-{stock}-成交明细.jsonl
   和第 1 张表内容一样，但是 JSON Lines 格式，一行一个完整对象。
   —— 直接读进程序做统计，或者当训练数据用。

散户编号规则：
   每 26 个一组，A1…A26，然后 B1…B26，以此类推。
   同一个种子下，编号永远对应同一批人，所以这次复盘里 A7 是"激进·追涨杀跌"，
   下次同一个种子他还是他。

关于「数据完整」这一列：
   逐日时间线里有一个「数据完整」列。写「完整」的天，成交明细是全的；
   写「缺成交明细」的天，只有收盘价（从 K 线补的），没有逐笔成交。
   出现这种情况只有一个原因：这个功能加上之前跑过的日子，成交没有被记下来，
   补不回来了。以后跑的每一天都会是完整的。

几个提醒：
   · 金额单位是元，价格两位小数，数量是股。
   · "画像"里的三个词是：风险档位（保守/成长/激进）、交易风格（追涨杀跌/逆势抄底/
     看基本面/跟风从众/随机乱打/一惊一乍/逆跌加仓）、对行业的了解程度（懂这行/略懂/外行）。
   · 当日新闻里的正负号是这条新闻对市场的真实影响，学生在界面上看不到这个数，
     事后复盘才有，专门给事后分析用。
"""


class Terminal:
    def __init__(self, seed: int = 20_261_202, days: int = 120, store: Store | None = None,
                 crowd_size: int = 2_000) -> None:
        self._tick_lock = threading.Lock()
        self.store = store
        self.world_id = 1
        # 记下构造参数：彻底重置时要照原样重建一个全新世界。
        self.seed = seed
        self.crowd_size = crowd_size
        self._days_arg = days
        # 时光倒流后的回放标记：为真时推进直接装下一天的存档（逐位重现原来的走势）；
        # 玩家一旦下单、加息、丢事件，就清掉标记，改为从当下重新计算。
        self._rewinding = False
        self._trade_marks: dict[tuple[str, str], int] = {}
        self.seen: dict[str, dict[str, Any]] = {}
        # 恢复上次会话：学习者关掉再打开，世界、持仓、任务、挑战进度接着跑，
        # 而不是从头开始（P0 教学连续性——否则跨多次的学习和一学期比赛会被清零）。
        if store is not None:
            store.create_world(self.world_id, seed, "CN", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
            saved = store.load_terminal_state()
            if saved is not None:
                try:
                    self._restore_state(saved, days)
                    self.auth_enabled = False
                    self.users = UserStore()
                    self.seen_teacher = False
                    return
                except Exception as exc:
                    # 恢复失败绝不能静默回退——那样下一次保存就会把好存档覆盖掉，
                    # 玩家的全部进度彻底蒸发（这个坑真踩过一次）。
                    # 这里先把装不回来的存档另存一份，再退回全新启动。
                    self._rescue_note = ""
                    try:
                        import time as _time

                        keep = Path(store.path).parent / "backups" / (
                            "装不回来的存档-" + _time.strftime("%Y%m%d-%H%M%S") + ".bin")
                        keep.parent.mkdir(parents=True, exist_ok=True)
                        keep.write_bytes(saved)
                        self._rescue_note = f"旧存档已另存为 data\\backups\\{keep.name}"
                    except Exception:
                        self._rescue_note = "旧存档另存也失败了"
                    print(f"[GFMS] 从存档恢复失败（{type(exc).__name__}: {exc}），"
                          f"{self._rescue_note}，改为全新启动。")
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
                # 初始现金与持仓价值大致匹配（约 2 倍），代理有钱抄底、有货可卖，
                # 否则现金很快耗尽、交易枯竭、价格钉死，空仓看盘就是“整天平盘 + 一路阴跌”。
                cash_per_agent=2_000_000_000,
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
        # 挑战模式：开始后清空持仓、重置资金，记录目标收益/天数，逐日判定。
        self.challenge: dict[str, Any] | None = None

        # 开局也存一份「第 0 天」存档。
        # 少了这一份，就永远倒不回"什么都没发生"的那一刻；
        # 有了它，时光倒流才真正覆盖「从开天辟地到现在」每一天。
        # （恢复成功的分支已经在上面 return 了，走到这里一定是新开的世界。）
        if self.store is not None:
            try:
                self._save_state()
            except Exception:
                pass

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
            {"id": t.trade_id, "price": t.price, "qty": t.qty, "ts": t.ts,
             # 买卖双方用编号露出来（散户显示成 A1、B12 这种），
             # 学生才能在"最近成交"里跟着某个散户往下看。
             "buyer": crowd_alias(t.buyer), "buyer_role": role_of(t.buyer),
             "seller": crowd_alias(t.seller), "seller_role": role_of(t.seller)}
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
                {"day": d.publish_day, "text": d.text, "source": d.source.value, "credibility": d.credibility_bps,
                 # 事件新闻(event_id>0)暴露对市场的影响基点，让学习者看到"这条新闻砸了多少"；
                 # 宏观数据/财报(event_id<0)的 effect 语义是"数据绝对值/意外"，不当作市场影响展示。
                 "effect_bps": d.true_effect_bps if d.event_id > 0 else None}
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
            # 世界观经济数据：让学习者随时有"这个架空世界现在是什么经济状况"的概念，
            # 就像现实世界查到的 CPI、利率、失业率。published 用公布值（I6 信息不穿越，
            # 玩家只能看到已公布的），market 是随时可查的市场价格。
            "economy": {
                "published": {
                    "policy_rate": world.macro.visible("policy_rate", world._day_index),
                    "cpi": world.macro.visible("cpi", world._day_index),
                    "gdp": world.macro.visible("gdp", world._day_index),
                    "unemployment": world.macro.visible("unemployment", world._day_index),
                    # PMI 底层用 business_confidence（100 中性），映射到现实的 50 荣枯线语义。
                    "pmi": self._pmi_index(world),
                },
                "market": {
                    "bond_yield": world.bond.yield_bps,
                    "gold": world.gold.price_cents,
                    "fx_index": world.macro.state.fx_index,
                    "oil_price": getattr(world.macro.state, "oil_price_bps", 10_000),
                },
            },
        }

    @staticmethod
    def _pmi_index(world) -> int | None:
        """把 business_confidence 公布值（100 中性、20–180）映射到 PMI 的 50 荣枯线语义。"""
        raw = world.macro.visible("pmi", world._day_index)
        if raw is None:
            return None
        return 50 + (raw - 100) // 2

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
            {"text": item.text, "source": item.source.value, "credibility": item.credibility_bps,
             "effect_bps": item.true_effect_bps if item.event_id > 0 else None}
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

    def bars(self, market: str, stock: str, period: str = "day", adjust: str = "none",
             legacy: bool = False) -> dict[str, Any]:
        key = self.key(market, stock)
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        periods = {"1s": 1_000, "5s": 5_000, "1m": 60_000, "minute": 60_000,
                   "5m": 300_000, "15m": 900_000, "60m": 3_600_000}
        if period in periods:
            step = periods[period]
            # 分时图只画最近这一个交易日的成交。
            # 以前是拿整份成交流水聚合再截最后 240 根，倒流装回来的世界只剩
            # 几百笔旧成交，于是从几天前一路填平线到今天——图上 240 根里 235 根
            # 是一字线，看着就是"走势卡死了"。只取当天，图才对得上今天的盘中。
            today = None
            try:
                today = world.calendar.local_date(world.clock.now_ms)
            except Exception:
                today = None
            session_trades = world.trades
            if today is not None:
                trimmed = []
                for trade in reversed(world.trades):
                    try:
                        if world.calendar.local_date(trade.ts) != today:
                            break
                    except Exception:
                        break
                    trimmed.append(trade)
                if trimmed:
                    trimmed.reverse()
                    session_trades = trimmed
            raw = aggregate(session_trades, step)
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
            # 日线优先用 world 自己记的 daily_ohlcv。

            # 为什么不用 world.trades 现场聚合：内存成交流水在存档里会被裁到 300 条，
            # 倒流装回来的世界成交不全，重建出来就只剩最近几根柱子——早期 K 线凭空消失。
            # daily_ohlcv 是每天收盘固定追加一行，一天都不丢，倒流装回来照样完整。
            ohlcv = None if legacy else getattr(world, "daily_ohlcv", None)
            if isinstance(ohlcv, list) and ohlcv:
                daily = []
                for row in ohlcv:
                    try:
                        day_str, o, h, l, c, v, cnt = row
                        start_ms = world.calendar.open_ms(date.fromisoformat(str(day_str)))
                    except Exception:
                        continue
                    daily.append(Bar(start_ms, int(o), int(h), int(l), int(c), int(v), int(cnt)))
            else:
                # 老存档（这份日线还没上线之前存的）没有 daily_ohlcv。
                # 不能直接退回按成交聚合——存档里成交被裁到 300 条，
                # 聚合出来只剩最近几根，早期柱子凭空消失，看着就像"倒流后 K 线变样"。
                # 所以用 world.closes 一天一根兜底：柱数、收盘价都是真的，
                # 内存成交还能算出来的那几天，再把影线换成真实值。
                real = {world.calendar.local_date(b.start_ms).isoformat(): b
                        for b in daily_bars(world.trades, world.calendar)}
                closes_all = getattr(world, "closes", None)
                daily = []
                if isinstance(closes_all, list) and closes_all:
                    for index, close_px in enumerate(closes_all):
                        if index >= len(self.days):
                            break
                        today = self.days[index]
                        found = real.get(today.isoformat())
                        if found is not None:
                            daily.append(found)
                        else:
                            start_ms = world.calendar.open_ms(today)
                            daily.append(Bar(start_ms, int(close_px), int(close_px),
                                             int(close_px), int(close_px), 0, 0))
                else:
                    daily = list(real.values())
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

    def _world_at_day(self, key: str, day: int):
        """取某个市场/股票在"第 day 个交易日收盘"那一刻的世界对象。

        两条来源：
          1. 历史快照（snapshots 表）——老机制，只有最近几天才有；
          2. 时光机存档（history 表）——每个交易日都有，存的是整个终端状态。
        第 2 种是主力：快照裁到只剩三天后，不靠它就回不到早期。
        """
        market, stock = key.split(":", 1)
        if self.store is not None and day < self.cursor:
            try:
                _, payload, _ = self.store.load_snapshot(1, day)
                return loads(payload)
            except KeyError:
                pass
            raw = self.store.load_history(day)
            if raw is not None:
                data = self._unpack_history(raw)
                if data is not None:
                    import pickle as _pickle
                    state = _pickle.loads(data)
                    return state["markets"][market].worlds[stock]
        return None

    def admin_fork(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = self.key(str(payload.get("market", "CN")), str(payload.get("stock", "AAA")))
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        day = int(payload.get("day", self.cursor))
        preset = payload.get("preset") or None
        world = self.multi.markets[key].market
        if day < self.cursor:
            source = self._world_at_day(key, day)
            if source is None:
                return {"ok": False,
                        "message": f"第 {day} 天没有存档，换一个有的日子（可以在「时光倒流」里看有哪些天）"}
            child = loads(dumps(source))
            if preset:
                apply_preset(child, str(preset))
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

    def history_list(self) -> dict[str, Any]:
        """时光机的"可回退日期"清单：哪些天有存档、各占多大、总共多少。

        每个交易日都留一份，跑到第 1 万天也不会删任何一天——
        只有「彻底重置」才清空。所以这里顺带把磁盘余量报出来，
        免得跑着跑着盘满了才发现。
        """
        if self.store is None:
            return {"ok": True, "days": [], "count": 0, "bytes": 0,
                    "note": "这个模式没有存档，用不了时光倒流。"}
        rows = self.store.list_history()
        days = [{"day": d, "kb": round(n / 1024), "saved_at": t} for d, n, t in rows]
        count, total = self.store.history_stats()
        # 平均每天占多少 → 还能装多少天
        per_day = int(total / count) if count else 0
        free_bytes = None
        days_left = None
        try:
            import shutil

            free_bytes = shutil.disk_usage(str(self.store.path)).free
            if per_day > 0:
                days_left = int(free_bytes * 0.8 // per_day)   # 只用八成，留余量
        except Exception:
            pass
        return {"ok": True, "current": self.cursor, "days": days,
                "count": count, "bytes": total, "per_day": per_day,
                "free_bytes": free_bytes, "days_left": days_left,
                "note": "每个交易日收盘都会自动存一份，一天都不删；"
                        "只有彻底重置才会清空。点某一天就倒流回去，"
                        "不插手就是原来的走势，一动手后面就分叉。"}

    def build_rewind(self, payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """时光倒流：把整个世界退回过去某个交易日，从那一刻重新开始。

        为什么"不做任何改变，走势还一模一样"：每个交易日收盘都会把整个世界的
        状态存一份（账本余额、订单簿、随机流、事件、K 线全在里面）。
        退回去有两个阶段：
          1. 把那份存档原样装回来——K 线、盘口、持仓和当时逐位相同；
          2. 之后每往前推一天，直接装上那一天原来的存档，所以走势一模一样，
             不靠重新计算（重算会因为引擎内部的延迟队列而出现细微偏差）。
        玩家一旦下单、加息、丢事件，回放标记立刻取消，后面就按新状态重算——
        这正是"你一动手，后面就另走一条路"。

        返回 (结果消息, 是否成功)。
        """
        try:
            day = int(payload.get("day", -1))
        except (TypeError, ValueError):
            return {"ok": False, "message": "要指定回到第几个交易日"}, False
        if day < 0:
            return {"ok": False, "message": "要指定回到第几个交易日"}, False
        if self.store is None:
            return {"ok": False, "message": "这个模式没有存档，倒流用不了"}, False
        if self._intraday_in_progress():
            return {"ok": False, "message": "当天还在盘中，先推进到收盘再倒流"}, False

        # 走过的历史里任何一天都能去，不只是"往回"。
        # 因为每天的存档都留着，从第 200 天回到第 5 天看完，再跳回第 200 天
        # 应该也行——只要没跨过"走到过的最远那天"。
        # 绝不允许跳到还没走过的未来：存档里没有，跳过去就是凭空捏造。
        rows = self.store.list_history()
        if not rows:
            return {"ok": False, "message": "这个模式还没有任何存档"}, False
        farthest = max(int(r[0]) for r in rows)
        if day > farthest:
            return {"ok": False,
                    "message": f"第 {day} 天还没走过，跳不过去。"
                               f"最远只到第 {farthest} 个交易日。"}, False
        if day == self.cursor:
            return {"ok": False,
                    "message": f"现在就在第 {self.cursor} 个交易日，不用跳。"}, False
        raw = self.store.load_history(day)
        if raw is None:
            return {"ok": False, "message": f"第 {day} 天没有存档，换一个有的日子"}, False

        data = self._unpack_history(raw)
        if data is None:
            return {"ok": False, "message": f"第 {day} 天的存档读不出来"}, False

        before = self.cursor
        try:
            self._restore_state(data, self._days_arg)
        except Exception as exc:
            return {"ok": False, "message": f"第 {day} 天的存档装不回来：{exc}"}, False
        self._rewinding = True
        direction = "倒流到" if day < before else "跳到"
        return {"ok": True, "day": self.cursor, "from_day": before, "replaying": True,
                "message": f"已{direction}第 {day} 个交易日（从第 {before} 天）。"
                           f"往后推进就是原来那条路，看到的一模一样；"
                           f"你一下单或者一动政策，就从那一刻另走一条。"}, True

    @staticmethod
    def _unpack_history(raw: bytes) -> bytes | None:
        try:
            return lzma.decompress(raw)
        except lzma.LZMAError:
            return raw            # 兼容没压缩过的旧存档
        except Exception:
            return None

    def _replay_next_day(self) -> bool:
        """回放模式下往前一天：直接装那一天的原存档，逐位重现。"""
        if not getattr(self, "_rewinding", False) or self.store is None:
            return False
        raw = self.store.load_history(self.cursor + 1)
        if raw is None:
            # 回放到存档末尾了，剩下的只能真算
            self._rewinding = False
            return False
        data = self._unpack_history(raw)
        if data is None:
            self._rewinding = False
            return False
        try:
            self._restore_state(data, self._days_arg)
        except Exception:
            self._rewinding = False
            return False
        self._rewinding = True
        return True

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
            # 市场规模：散户总数与活跃度，运行时调整立即生效（下次开盘按新规模激活）。
            if "crowd_size" in payload:
                world.crowd_size = max(0, min(10_000, int(payload["crowd_size"])))
                world.crowd_account_cap = max(200, min(500, world.crowd_size))
            if "crowd_activation_bps" in payload:
                world.crowd_activation_bps = max(0, min(5_000, int(payload["crowd_activation_bps"])))
            self._audit({"kind": "params", "market": key, "day": self.cursor})
        return {
            "ok": True,
            "market": key,
            "params": {
                "risk_bias": world.risk_bias,
                "maintenance_bonus": world.maintenance_bonus,
                "event_rate_pct": world.event_rate_pct,
                "mm_spread_pct": world.mm_spread_pct,
                "crowd_size": world.crowd_size,
                "crowd_activation_bps": world.crowd_activation_bps,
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

    def tasks(self) -> dict[str, Any]:
        """任务进度：收集玩家行为（买卖/持仓/行业/收益/天数），判定每个任务状态。

        主线按 order 顺序解锁（前置任务完成才解锁），挑战/支线独立判定。
        状态：locked 未解锁 / active 进行中 / done 已完成。
        """
        from gfms.content.tasks import TASKS
        cursor = self.cursor
        buy_count = 0
        sell_count = 0
        holdings: dict[str, int] = {}
        # 主动买入过的行业（不算初始种子持仓——玩家开局自带一点仓位，
        # 若按"当前持仓"判分散度，开局就满仓 8 个行业，"学会分散"直接完成）。
        bought_industries: set[str] = set()
        us_active = False  # 在 US 市场主动交易过（买或卖）
        has_news = False
        for market_key, market in self.markets.items():
            for stock, world in market.worlds.items():
                holder = world.agent(PLAYER)
                shares = (world.ledger.balance(holder.sec_available)
                          + world.ledger.balance(holder.sec_pending)
                          + world.ledger.balance(holder.sec_frozen))
                if shares > 0:
                    holdings[stock] = shares
                for trade in world.trades:
                    if trade.buyer == PLAYER:
                        buy_count += 1
                        bought_industries.add(market.industries.get(stock, "综合"))
                        if market_key == "US":
                            us_active = True
                    if trade.seller == PLAYER:
                        sell_count += 1
                        if market_key == "US":
                            us_active = True
                if len(world.news) > 0:
                    has_news = True
        # 收益：用 CN 主市场（玩家默认交易场）的累计收益率。
        cn_world = self.cn.worlds[MARKETS["CN"][0]]
        pnl_bps = self._metrics(cn_world)["pnl_bps"]

        conditions = {
            "observe_kline": cursor >= 3,
            "first_buy": buy_count >= 1,
            "watch_pnl": buy_count >= 1 and cursor >= 5,
            "first_sell": sell_count >= 1,
            "meet_event": cursor >= 10 and has_news,
            "read_macro": cursor >= 20,
            "diversify": len(bought_industries) >= 2,
            "profit_5": pnl_bps >= 500,
            "profit_10": pnl_bps >= 1000,
            "active_trader": buy_count + sell_count >= 5,
            "read_volume": cursor >= 10,
            "multi_market": us_active,
            "observe_event_chain": cursor >= 15 and has_news,
        }
        done = {task.key for task in TASKS if conditions.get(task.key, False)}
        kind_order = {"main": 0, "challenge": 1, "side": 2}
        tasks_out = []
        for task in sorted(TASKS, key=lambda t: (kind_order[t.kind], t.order)):
            unlocked = all(req in done for req in task.requires)
            status = "done" if task.key in done else ("active" if unlocked else "locked")
            tasks_out.append({
                "key": task.key, "kind": task.kind, "name": task.name,
                "desc": task.desc, "goal": task.goal, "tip": task.tip,
                "order": task.order, "requires": list(task.requires), "status": status,
            })
        return {
            "ok": True,
            "cursor": cursor,
            "progress": {
                "buy": buy_count, "sell": sell_count,
                "holdings": len(holdings), "industries": len(bought_industries),
                "pnl_bps": pnl_bps,
            },
            "tasks": tasks_out,
        }

    def challenge_start(self, payload: dict[str, Any]) -> dict[str, Any]:
        """挑战模式：清空玩家所有持仓、把现金重置到指定初始资金，设定收益目标与天数。

        判定口径与 pnl 一致：只算 CN 主市场（玩家默认交易场）的现金 + 持仓市值。
        目标收益在 N 个交易日内达成即成功，超时未达即失败。
        """
        target_pct = float(payload.get("target_return_pct", 10.0))
        days = int(payload.get("days", 20))
        capital = int(payload.get("capital", 100_000_000))  # 默认 100 万（本币最小单位）
        if days < 1:
            return {"ok": False, "message": "目标天数必须大于零"}
        if capital < 1_000_000:
            return {"ok": False, "message": "初始资金至少 1 万元"}
        # 1. 归零所有市场所有股票的持仓（含待交收与冻结），转回发行账户。
        for market_key, market in self.markets.items():
            for stock, world in market.worlds.items():
                agent = world.agent(PLAYER)
                for acct in (agent.sec_available, agent.sec_pending, agent.sec_frozen):
                    bal = world.ledger.balance(acct)
                    if bal > 0:
                        world.ledger.post(
                            "challenge_reset",
                            [(acct, -bal), (world._issuer, bal)],
                            sim_ms=max(1, world.clock.now_ms),
                            cause="挑战模式：清空持仓",
                            idempotency_key=f"challenge:{market_key}:{stock}:sec:{self.cursor}:{len(self.audit)}",
                        )
        # 2. 重置现金：CN 主市场 = capital，其余市场归零（挑战聚焦单一市场，目标清晰）。
        for market_key, market in self.markets.items():
            first_world = market.worlds[MARKETS[market_key][0]]
            agent = first_world.agent(PLAYER)
            cur = first_world.ledger.balance(agent.cash_available)
            target_cash = capital if market_key == "CN" else 0
            delta = target_cash - cur
            if delta != 0:
                first_world.ledger.post(
                    "challenge_cash",
                    [(first_world._central, -delta), (agent.cash_available, delta)],
                    sim_ms=max(1, first_world.clock.now_ms),
                    cause="挑战模式：重置现金",
                    idempotency_key=f"challenge:{market_key}:cash:{self.cursor}:{len(self.audit)}",
                )
        # 3. 重置收益基准（initial_equity），让 pnl 从挑战资金算起。
        for key in self.multi.keys():
            self.initial_equity[key] = capital if key.startswith("CN:") else 0
        self.challenge = {
            "target_return_pct": target_pct,
            "days": days,
            "capital": capital,
            "start_cursor": self.cursor,
            "start_date": self.days[min(self.cursor, len(self.days) - 1)].isoformat(),
        }
        self._audit({"kind": "challenge_start", "target": target_pct, "days": days,
                     "capital": capital, "day": self.cursor})
        return {"ok": True, "message": f"挑战开始：{capital / 100:.0f} 元本金，{days} 个交易日内收益达到 {target_pct:+.1f}%",
                "challenge": self.challenge}

    def challenge_status(self) -> dict[str, Any]:
        """挑战进度：已过天数、当前收益、是否达成/失败。

        equity = CN 主市场玩家现金 + CN 全部股票的持仓市值（不只 AAA），
        否则玩家买 BBB~HHH 时收益被漏算。
        """
        if not self.challenge:
            return {"ok": True, "active": False}
        ch = self.challenge
        elapsed = self.cursor - ch["start_cursor"]
        # CN 市场全部持仓市值 + 共享现金
        total_value = 0
        for stock, world in self.cn.worlds.items():
            agent = world.agent(PLAYER)
            price = world.book.last_price() or 10_000
            shares = (world.ledger.balance(agent.sec_available)
                      + world.ledger.balance(agent.sec_pending)
                      + world.ledger.balance(agent.sec_frozen))
            total_value += shares * price
        first_world = self.cn.worlds[MARKETS["CN"][0]]
        cash = first_world.ledger.balance(first_world.agent(PLAYER).cash_available)
        equity = total_value + cash
        ret_pct = round((equity - ch["capital"]) * 10000 / ch["capital"] / 100, 2)
        if ret_pct >= ch["target_return_pct"]:
            status = "success"
        elif elapsed >= ch["days"]:
            status = "failed"
        else:
            status = "in_progress"
        return {
            "ok": True, "active": True,
            "challenge": {**ch, "elapsed": elapsed, "remaining": max(0, ch["days"] - elapsed),
                          "current_return_pct": ret_pct, "status": status},
            "progress": {"elapsed": elapsed, "days": ch["days"], "current_return_pct": ret_pct,
                         "target_return_pct": ch["target_return_pct"], "status": status},
        }

    def challenge_reset(self, payload: dict[str, Any]) -> dict[str, Any]:
        """退出/中止当前挑战：清除挑战状态，保留玩家当前持仓与资金（不清仓、不重置资金）。

        与 challenge_start 不同——start 是"清仓+重置资金"进入挑战，reset 是"中途退出"，
        只移除挑战标记，玩家账户原样保留，回到自由交易状态。
        """
        if not self.challenge:
            return {"ok": True, "message": "当前没有进行中的挑战"}
        self.challenge = None
        self._audit({"kind": "challenge_reset", "day": self.cursor})
        return {"ok": True, "message": "已退出挑战模式，账户保留当前持仓与资金，可自由交易"}

    # ---------- 持久化（P0：重启进度清零） ----------

    def _state_payload(self) -> dict[str, Any]:
        """可 pickle 的完整终端状态：4 个市场（含随机流/账本/订单簿/事件簿）+ 玩家侧状态。"""
        return {
            "markets": self.markets,
            "cursor": self.cursor,
            "challenge": self.challenge,
            "watchlist": self.watchlist,
            "alerts": self.alerts,
            "triggered": self.triggered,
            "audit": self.audit,
            "initial_equity": self.initial_equity,
            "forks": self.forks,
            "next_fork_id": self.next_fork_id,
            "paused": self.paused,
            "speed": self.speed,
            "classroom_mode": self.classroom_mode,
            "_adjust_accounts": getattr(self, "_adjust_accounts", {}),
            "teacher_key": getattr(self, "teacher_key", "teacher"),
            "_rewinding": getattr(self, "_rewinding", False),
        }

    def _compact_ledgers(self) -> int:
        """裁剪各市场共享账本的早期分录，防止状态快照无限变大。

        4 个市场各有一本共享账本（CN 的 8 只股票共用一本），按对象去重后裁一次。
        余额与单元合计不受影响，账本自检照常。
        """
        seen: set[int] = set()
        dropped = 0
        for market in getattr(self, "markets", {}).values():
            for world in getattr(market, "worlds", {}).values():
                ledger = getattr(world, "ledger", None)
                if ledger is None or id(ledger) in seen:
                    continue
                seen.add(id(ledger))
                try:
                    dropped += ledger.compact(8_000)
                except Exception:
                    pass
        return dropped

    def _flush_trades(self) -> None:
        """把内存里新增的成交追加进成交总账，供完整复盘用。

        内存里的 world.trades 会被状态快照的瘦身裁掉（只留最近几百笔），
        所以复盘要读全量，必须靠这张只增不改的表。
        """
        if self.store is None:
            return
        for market_key, market in self.markets.items():
            for stock, world in market.worlds.items():
                done = self._trade_marks.get((market_key, stock), 0)
                pending = [t for t in world.trades if t.trade_id > done]
                if not pending:
                    continue
                rows = [(t.trade_id, t.ts, t.price, t.qty, t.buyer, t.seller) for t in pending]
                self.store.append_trades(self.world_id, market_key, stock,
                                         self.cursor, rows)
                self._trade_marks[(market_key, stock)] = pending[-1].trade_id

    def _load_trade_marks(self) -> None:
        """启动时把"已经落库到哪一笔"接上，避免重复写或漏写。"""
        self._trade_marks = {}
        if self.store is None:
            return
        for market_key, market in self.markets.items():
            for stock in market.worlds:
                try:
                    self._trade_marks[(market_key, stock)] = self.store.max_trade_id(
                        self.world_id, market_key, stock)
                except Exception:
                    self._trade_marks[(market_key, stock)] = 0

    def _save_state(self) -> None:
        """收盘后落盘完整状态；保存失败不打断交易主流程。"""
        if self.store is None:
            return
        # 已被彻底重置换掉的老世界不许再写盘——否则它会把刚清空的库重新写满。
        if getattr(self, "_retired", False):
            return
        with _STATE_LOCK:
            if getattr(self, "_retired", False):
                return
            try:
                self._compact_ledgers()
                self._flush_trades()
                payload = slim_dumps(self._state_payload())
                self.store.save_terminal_state(payload)
                # 历史快照只留最近几天，否则每天 80 MB 无限堆积。
                self.store.trim_snapshots(self.world_id, 3)
                # 时光机：每个交易日一份，一天都不删。
                # 修修的要求是「跑到 1 万天也得每天都能倒回去」，所以这里不做滚动清理，
                # 只有「彻底重置」才会清空。压缩用 preset 4：16 MB 压到约 2.2 MB，
                # 比 preset 0 省 15%（1 万天 21.6 GB vs 25.3 GB），代价是每天多花约 1.7 秒。
                self.store.save_history(self.cursor, lzma.compress(payload, preset=4))
            except Exception:
                pass

    def _restore_state(self, data: bytes, days: int) -> None:
        """从快照恢复完整状态，并重建派生引用（cn/us/multi/days）。"""
        state = pickle.loads(data)
        self.markets = state["markets"]
        self.cursor = state["cursor"]
        self.challenge = state.get("challenge")
        self.watchlist = state.get("watchlist", ["CN:AAA", "CN:BBB"])
        self.alerts = state.get("alerts", [])
        self.triggered = state.get("triggered", [])
        self.audit = state.get("audit", [])
        self.initial_equity = state.get("initial_equity", {})
        self.forks = state.get("forks", [])
        self.next_fork_id = state.get("next_fork_id", 2)
        self.paused = state.get("paused", False)
        self.speed = state.get("speed", 60)
        self.classroom_mode = state.get("classroom_mode", False)
        self._adjust_accounts = state.get("_adjust_accounts", {})
        self.teacher_key = state.get("teacher_key", "teacher")
        self._rewinding = bool(state.get("_rewinding", False))
        self._trade_marks = {}
        self._load_trade_marks()
        # 重建派生引用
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
        # 交易日列表从头生成（纯日历数据，由 seed 决定），但 cursor 停在恢复的位置，
        # tick 继续用 self.days[cursor] 往后推进；留足后续余量。
        self.days = self.cn.worlds["AAA"].trading_dates(max(days, self.cursor + 30))
        # 恢复后立刻裁一次历史分录，避免旧快照里的膨胀账本继续拖慢每天的保存。
        self._compact_ledgers()
        # 老存档没有 K 线用的每日 OHLCV，趁现在补上（补不到的那天用收盘价兜底）。
        self._backfill_daily_ohlcv()

    def _backfill_daily_ohlcv(self) -> int:
        """给没有 daily_ohlcv 的老存档补上每日开高低收量，返回补了几个世界。

        数据来源是成交总账（只增不改的全量流水），但它可能混进了倒流后
        另起一条路的成交，所以逐天跟存档里的收盘价比对：
        收盘价对得上才用真实影线，对不上就用收盘价画一根横线。
        宁可画成横线，也不能画出跟当时不一样的价格。
        """
        if self.store is None:
            return 0
        filled = 0
        for market_key, market in self.markets.items():
            for stock, world in market.worlds.items():
                existing = getattr(world, "daily_ohlcv", None)
                if isinstance(existing, list) and existing:
                    continue          # 已经有完整日线，不动
                closes = list(getattr(world, "closes", None) or [])
                if not closes:
                    world.daily_ohlcv = []
                    continue
                try:
                    by_day = self.store.trade_log_by_day(self.world_id, market_key, stock)
                except Exception:
                    by_day = {}
                rows: list[tuple[str, int, int, int, int, int, int]] = []
                for index, close_px in enumerate(closes):
                    if index >= len(self.days):
                        break
                    today = self.days[index]
                    got = by_day.get(index + 1)
                    if got and int(got["close"]) == int(close_px):
                        rows.append((today.isoformat(), int(got["open"]), int(got["high"]),
                                     int(got["low"]), int(close_px),
                                     int(got["volume"]), int(got["count"])))
                    else:
                        rows.append((today.isoformat(), int(close_px), int(close_px),
                                     int(close_px), int(close_px), 0, 0))
                world.daily_ohlcv = rows
                filled += 1
        return filled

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

    def crowd_roster(self, market: str = "CN", stock: str = "AAA") -> dict[str, Any]:
        """散户名录：每个散户的编号、人设、钱和股、累计买卖、已实现盈亏。"""
        key = self.key(market, stock)
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        rows = build_roster(world)
        return {"ok": True, "market": market, "stock": stock,
                "name": name_of(stock), "rows": rows, "count": len(rows),
                "note": "编号规则：每 26 个一组，A1…A26 之后是 B1…B26。同一个种子下编号永远对应同一批人。"}

    def export_review_pack(self, market: str = "CN", stock: str = "AAA") -> dict[str, Any]:
        """打包整局复盘：成交明细 + 散户名录 + 逐日时间线 + 机器可读 JSONL。"""
        import io as _io
        import zipfile

        key = self.key(market, stock)
        if key is None:
            return {"ok": False, "message": "没有这个市场或股票"}
        world = self.multi.markets[key].market
        stock_name = name_of(stock)

        # 成交优先从总账读（内存里的 trades 会被状态快照瘦身裁掉，只能看到最近几百笔）。
        records = None
        if self.store is not None:
            try:
                raw = self.store.load_trades(self.world_id, market, stock)
                if raw:
                    records = [
                        SimpleTrade(trade_id=a, ts=b, price=c, qty=d, buyer=e, seller=f)
                        for a, b, c, d, e, f in raw
                    ]
            except Exception:
                records = None
        if not records:
            records = list(world.trades)
        source = "成交总账" if self.store is not None and records is not world.trades else "内存"

        journal = build_journal(world, market, stock, stock_name, records=records)
        roster = build_roster(world, records=records)
        timeline = build_timeline(world, records=records)

        roster_cols = list(roster[0].keys()) if roster else ["编号"]
        timeline_cols = list(timeline[0].keys()) if timeline else ["日期"]

        buf = _io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as pack:
            pack.writestr(f"{market}-{stock}-成交明细.csv",
                          to_csv(journal, JOURNAL_COLUMNS))
            pack.writestr(f"{market}-{stock}-成交明细.jsonl",
                          to_jsonl(journal, JOURNAL_COLUMNS))
            pack.writestr(f"{market}-{stock}-散户名录.csv", to_csv(roster, roster_cols))
            pack.writestr(f"{market}-{stock}-逐日时间线.csv", to_csv(timeline, timeline_cols))
            pack.writestr("怎么读这几张表.txt", _README.format(
                market=market, stock=stock, name=stock_name,
                days=len(timeline), trades=len(journal), crowd=len(roster)))

        import base64
        return {"ok": True,
                "filename": f"GFMS复盘-{market}-{stock}-{len(timeline)}个交易日.zip",
                "content_b64": base64.b64encode(buf.getvalue()).decode("ascii"),
                "bytes": len(buf.getvalue()), "source": source,
                "days": len(timeline), "trades": len(journal), "crowd": len(roster),
                "message": f"打包完成：{len(timeline)} 个交易日、{len(journal)} 笔成交、{len(roster)} 个散户。"}

    def reality_profile(self) -> dict[str, Any]:
        """读现实对齐的配置：界面打开时用它填表单。"""
        profile = load_profile()
        return {"ok": True, "profile": profile.to_dict(),
                "derived": {"pe": profile.pe, "pb": profile.pb,
                            "market_cap_yi": round(profile.market_cap, 2)},
                "warnings": profile.warnings(),
                "industries": list(INDUSTRIES),
                "markets": {"CN": "A股", "US": "美股", "JP": "日本", "EU": "欧洲"},
                "note": "把这几个数填成现实里的真实值，就能推演这只股票往后怎么走。"}

    def reality_save(self, payload: dict[str, Any]) -> dict[str, Any]:
        """存配置，下次打开还在。"""
        profile = RealityProfile.from_dict(dict(payload or {}))
        path = save_profile(profile)
        return {"ok": True, "message": f"已保存到 {path.name}",
                "profile": profile.to_dict(), "warnings": profile.warnings()}

    def reality_run(self, payload: dict[str, Any]) -> dict[str, Any]:
        """跑一次现实对齐推演。"""
        profile = RealityProfile.from_dict(dict(payload or {}))
        result = run_scenario(profile)
        if result.get("ok"):
            save_profile(profile)      # 跑完顺手存下来，下次接着用
        return result

    def export_reality_pack(self, payload: dict[str, Any]) -> dict[str, Any]:
        """把推演结果导成 CSV，方便拿去对照、写报告。"""
        import base64
        import io as _io
        import zipfile

        profile = RealityProfile.from_dict(dict(payload or {}))
        result = run_scenario(profile)
        if not result.get("ok"):
            return result

        rows = ["交易日序号,悲观,中位,乐观"]
        paths = result["paths"]
        for index in range(len(paths["median"])):
            rows.append(f"{index + 1},{paths['pessimistic'][index]:.2f},"
                        f"{paths['median'][index]:.2f},{paths['optimistic'][index]:.2f}")
        path_csv = "\n".join(rows) + "\n"

        seed_rows = ["种子,入场价,期末价,收益率%,最大回撤%,日均波动bp"]
        for row in result["seeds"]:
            seed_rows.append(f"{row['seed']},{row['entry']/100:.2f},{row['final']/100:.2f},"
                             f"{row['return_pct']:.2f},{row['max_drawdown_pct']:.2f},"
                             f"{row['volatility_bps']}")
        seed_csv = "\n".join(seed_rows) + "\n"

        s = result["summary"]
        readme = f"""现实对齐推演报告
股票：{profile.name}（{profile.code}）　行业：{profile.industry}　数据日期：{profile.as_of}
推演：{result['runs']} 遍，每遍 {result['days']} 个交易日

输入参数
  股价 {profile.price} 元　每股收益 {profile.eps} 元　每股净资产 {profile.book_value_per_share} 元
  市盈率 {profile.pe} 倍　市净率 {profile.pb} 倍　总股本 {profile.total_shares:,} 股
  政策利率 {profile.policy_rate_pct}%　CPI {profile.inflation_pct}%
  GDP 增速 {profile.gdp_growth_pct}%　失业率 {profile.unemployment_pct}%

推演结果
  入场价        {s['entry_price']} 元
  中位收益      {s['median_return_pct']:+.2f}%
  乐观（九成位置）{s['optimistic_return_pct']:+.2f}%
  悲观（一成位置）{s['pessimistic_return_pct']:+.2f}%
  最好 / 最差   {s['best_return_pct']:+.2f}% / {s['worst_return_pct']:+.2f}%
  上涨概率      {s['up_probability_pct']}%
  中位最大回撤  {s['median_drawdown_pct']:.2f}%

三张表
  逐日路径.csv      每一天的悲观/中位/乐观价格，可以直接画图
  各种子明细.csv    每一遍推演的入场价、期末价、收益、回撤、波动
  本文件            参数和结果摘要

怎么读
  「中位」是几十遍里排在正中间那条；「乐观」比九成的走势都好；「悲观」只比一成好。
  上涨概率 = 几十遍里最终赚钱的比例。它不是预言，是这套模型在给定条件下的倾向。
"""
        buf = _io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as pack:
            pack.writestr("逐日路径.csv", path_csv)
            pack.writestr("各种子明细.csv", seed_csv)
            pack.writestr("推演报告.txt", readme)
        return {"ok": True,
                "filename": f"推演-{profile.name}-{result['days']}天.zip",
                "content_b64": base64.b64encode(buf.getvalue()).decode("ascii"),
                "message": f"打包完成：{result['runs']} 遍推演。"}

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
        # 倒流后的回放模式：不重算，直接装下一天的原存档，保证走势逐位相同。
        if getattr(self, "_rewinding", False) and self._replay_next_day():
            return {"ok": True, "finished": False, "closed_day": True,
                    "day": self.cursor, "date": self.days[self.cursor - 1].isoformat(),
                    "replayed": True}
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
                # 完整状态落盘：让"关掉再打开"能接着跑（含全部市场/持仓/任务/挑战进度）。
                self._save_state()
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
        # 档位统一为绝对价格冲击（基点），方向跟随原型主方向，不再用原型区间比例。
        # 这样用户选"轻微/中等/严重/极端"就有清晰、可预期的语义：
        #   轻微 ≈ ±0.5%、中等 ≈ ±1.5%、严重 ≈ ±3%、极端 ≈ ±5%
        # 不会因事件种类不同而"极端"一会儿 -2% 一会儿 -10%，让人摸不着头脑。
        # 事件种类（原型）决定的是传导路径（油价涨打化工、加息打科技），冲击幅度由档位决定。
        low, high = (prototype.effect_bps if prototype else (-200, -50))
        severity = str(payload.get("severity", "medium"))
        severity_mag = {"light": 50, "medium": 150, "heavy": 300, "extreme": 500}.get(severity, 150)
        if high <= 0:      # 负向事件（利空）
            derived = -severity_mag
        elif low >= 0:     # 正向事件（利好）
            derived = severity_mag
        else:              # 跨零（如加息降息）：跟随绝对值大的一端
            derived = severity_mag if abs(high) >= abs(low) else -severity_mag
        if "effect_bps" in payload:
            requested = int(payload["effect_bps"])
            effect = max(low, min(high, requested))
            clamped = effect != requested
        else:
            effect = derived
            clamped = False
        # 注入事件的默认持续天数用原型区间中位数，而非最大值——最大 80 天会让
        # "每日漂移"累计成股灾级跌幅，中位数（约 3-15 天）落在真实事件的时间尺度。
        if "days" in payload:
            days = max(1, int(payload["days"]))
        else:
            lo_d, hi_d = prototype.duration_days if prototype else (2, 5)
            days = max(1, (lo_d + hi_d) // 2)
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
                intervention=True,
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

    def admin_scenario(self, payload: dict[str, Any]) -> dict[str, Any]:
        """经济场景预设：一键设置宏观状态 + 注入标志性事件，教学用。

        学生先点场景（经济上行/下行/滞胀），再点开始，就能看到不同宏观环境下
        盘面如何演化——这是"宏观环境决定市场底色"的最直观教学。宏观状态是背景
        设定（后续经宏观→行业滞后传导持续生效），标志性事件产生即时可观察的盘面反应。
        """
        scenario = str(payload.get("scenario", "boom"))
        presets = {
            "boom": {
                "name": "经济上行（复苏繁荣）",
                "desc": "降息+高增长+低失业，利好事件频出，盘面偏多",
                "macro": {"policy_rate_bps": 150, "output_gap_bps": 300, "unemployment_bps": 350,
                          "business_cycle_bps": 300, "consumer_confidence": 130,
                          "business_confidence": 130, "risk_premium_bps": 60},
                "events": [("rate_cut_cycle", 100), ("gdp_beat", 90), ("jobs_strong", 70)],
            },
            "recession": {
                "name": "经济下行（衰退）",
                "desc": "加息+负增长+高失业，利空事件频出，盘面偏空",
                "macro": {"policy_rate_bps": 450, "output_gap_bps": -300, "unemployment_bps": 700,
                          "business_cycle_bps": -300, "consumer_confidence": 70,
                          "business_confidence": 70, "risk_premium_bps": 180},
                "events": [("rate_move", -120), ("demand_slump", -160), ("unemployment_jump", -80)],
            },
            "stagflation": {
                "name": "滞胀（通胀+衰退）",
                "desc": "高通胀+负增长，央行进退两难，股债双杀",
                "macro": {"policy_rate_bps": 500, "output_gap_bps": -200, "unemployment_bps": 650,
                          "inflation_bps": 600, "business_cycle_bps": -200, "consumer_confidence": 60,
                          "business_confidence": 60, "risk_premium_bps": 200},
                "events": [("inflation_surprise", -100), ("energy_crisis", -180), ("demand_slump", -120)],
            },
        }
        cfg = presets.get(scenario)
        if cfg is None:
            return {"ok": False, "message": "未知场景：可选 boom / recession / stagflation"}
        # 1. 设置 CN 主教学市场的宏观状态（背景设定，后续经宏观→行业传导持续生效）
        state = self.cn.macro.state
        for field, value in cfg["macro"].items():
            setattr(state, field, value)
        # 2. 注入标志性事件到 CN 市场所有股票，产生即时可观察的盘面反应
        injected = []
        for idx, (prototype_key, effect) in enumerate(cfg["events"]):
            for stock, world in self.cn.worlds.items():
                prototype = world.events.prototypes.get(prototype_key)
                if prototype is None:
                    continue
                days = max(1, (prototype.duration_days[0] + prototype.duration_days[1]) // 2)
                world.events.active.append(EventInstance(
                    event_id=90_000 + len(self.audit) * 10 + idx,
                    prototype_key=prototype_key,
                    day_index=self.cursor,
                    duration_days=days,
                    effect_bps=effect,
                    remaining_days=days,
                    intervention=True,
                    priced_in=True,
                ))
                world.apply_event_now(effect, tag="scenario")
            injected.append(prototype_key)
        self._audit({"kind": "scenario", "scenario": scenario, "day": self.cursor})
        return {"ok": True,
                "message": f"已切换到「{cfg['name']}」场景：{cfg['desc']}，注入事件 {injected}",
                "scenario": scenario, "macro": cfg["macro"], "events": injected}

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
        if filled:
            left = qty - filled
            message = f"成交 {filled} 股"
            if left > 0:
                message += f"，剩余 {left} 股挂单待撮合（点「推进交易日」或「▶ 开始」继续）"
        elif order_type == "market":
            message = "盘口暂无对手报价，市价单未成交。先点「▶ 开始」让市场跑起来、盘口出现报价后再买，或改用限价单挂单等待。"
        else:
            side_txt = "买入" if side is Side.BUY else "卖出"
            message = f"已挂单：{side_txt} {qty} 股待撮合（点「推进交易日」或「▶ 开始」让市场走起来才会成交）"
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
                self._save_state()
            return {"ok": True, "message": f"{day.isoformat()} 已收盘", "finished": True,
                    "boundary": boundary}
        return {"ok": True, "message": f"{day.isoformat()} {labels[boundary]}", "finished": False,
                "boundary": boundary}

    def step(self) -> dict[str, Any]:
        if self.paused:
            return {"ok": False, "message": "时间已暂停，请先继续"}
        # 倒流后的回放模式：直接装下一天的原存档，走势和原来逐位相同。
        if getattr(self, "_rewinding", False) and self._replay_next_day():
            return {"ok": True, "message": f"{self.days[self.cursor - 1].isoformat()} 已收盘（按原存档回放）",
                    "replayed": True, "day": self.cursor}
        if self.cursor >= len(self.days):
            return {"ok": False, "message": "已经到最后一个交易日"}
        day = self.days[self.cursor]
        self._log("step", {"day": day.isoformat()})
        if self._intraday_in_progress():
            # 当天已经开过盘（刚动过政策、注入过事件会先推一分钟让盘口存在）。
            # 用户点"推进交易日"就是要往前走一天，这里把它按正常节拍走到收盘，
            # 而不是甩一个"请先推进到收盘"让他自己再点一次。
            guard = 0
            while self._intraday_in_progress() and guard < 500:
                self.multi.tick(day, 30)
                guard += 1
            self.cursor += 1
            self.check_alerts()
            if self.store is not None:
                world = self.cn.worlds["AAA"]
                self.store.save_snapshot(self.world_id, self.cursor, dumps(world), world.chain.head)
                # 状态也要落盘：以前这里只存快照不存状态，
                # 结果用「推进交易日」跑出来的进度，一重启就回到起点。
                self._save_state()
            return {"ok": True, "message": f"{day.isoformat()} 已收盘", "day": self.cursor,
                    "finished": self.cursor >= len(self.days)}
        self.multi.run_day(day)
        self.cursor += 1
        self.check_alerts()
        if self.store is not None:
            world = self.cn.worlds["AAA"]
            self.store.save_snapshot(self.world_id, self.cursor, dumps(world), world.chain.head)
            self._save_state()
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

    def admin_full_reset(self, payload: dict[str, Any]) -> dict[str, Any]:
        """彻底重置：清空存档，按原来的种子重建一个全新的世界（第 0 天）。

        分清三件容易混的事：
        - 挑战模式的「退出」只清除挑战标记，持仓和资金原样保留；
        - 挑战模式「开始」只清玩家自己的持仓、重置本金，世界还在原地；
        - 这个「彻底重置」是把世界本身倒回第 0 天：K 线、新闻、事件、
          任务进度、挑战记录、玩家持仓全部清零，等于第一次打开这个软件。
        """
        old = self.terminal
        store = old.store
        seed = getattr(old, "seed", 20_261_202)
        crowd_size = getattr(old, "crowd_size", 2_000)
        days = getattr(old, "_days_arg", 120)

        # 整个「备份 → 清库 → 建新世界 → 装上新世界」必须是一口气做完的，
        # 中途被别的请求插进来写盘，清空就等于白清。
        with _STATE_LOCK:
            # 重置前必须自动备份：这一步不可撤销，而且「彻底重置」按钮就在控制台里，
            # 手一滑就点了。备份文件带时间戳存到 data\backups\，出事能捞回来。
            backup_note = ""
            if store is not None:
                try:
                    import time as _time

                    stamp = _time.strftime("%Y%m%d-%H%M%S")
                    target = Path(store.path).parent / "backups" / f"gfms-重置前-{stamp}.db"
                    store.backup_to(target)
                    backup_note = f" 重置前的存档已备份到 data\\backups\\{target.name}。"
                except Exception as exc:
                    # 备份失败就不要重置了——宁可不重置，也不能把进度弄没
                    return {"ok": False,
                            "message": f"备份失败，为安全起见没有执行重置（{type(exc).__name__}）。"
                                       f"请检查 data 目录是否被占用。"}
                # 先让旧世界闭嘴，再清库：它后面再调 _save_state 一律作废
                old._retired = True
                store.wipe()

            fresh = Terminal(seed=seed, days=days, store=store, crowd_size=crowd_size)
            fresh.auth_enabled = False
            fresh._save_state()
            old._retired = True
            type(self).terminal = fresh
        return {"ok": True, "day": 0, "backup": backup_note.strip(),
                "message": "已彻底重置：世界回到第 0 天，持仓、新闻、事件、任务进度全部清零。"
                           + backup_note}

    def admin_rewind(self, payload: dict[str, Any]) -> dict[str, Any]:
        """时光倒流入口：终端原地把世界退回去，这里负责立刻落盘。"""
        result, ok = self.terminal.build_rewind(payload)
        if ok:
            self.terminal._save_state()
        return result

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if content_type.startswith("text/html"):
                # 页面与代码一起更新，禁止浏览器缓存旧界面
                self.send_header("Cache-Control", "no-store, must-revalidate")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            # 客户端在响应写回前断开（刷新 / 关标签页 / 强杀进程）：吞掉即可。
            # 这是 ThreadingHTTPServer 的常规噪声，多线程下不会拖垮服务，
            # 但不兜住会往 stderr 刷一串吓人的 traceback。
            pass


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
            data = self.terminal.reveal(query.get("market", ["CN"])[0], query.get("stock", ["AAA"])[0])
            if not self.terminal.auth_enabled:
                # 默认单机模式：学习者只见公布值，潜变量真值与事件真实影响不泄露；
                # 真值揭示仅限鉴权模式下的教师/研究者（do_GET 已按 TEACHER_ROLES 放行）。
                data["latent"] = None
                data["rumors"] = [
                    {"text": r["text"], "publish_day": r["publish_day"], "credibility": r["credibility"]}
                    for r in data.get("rumors", [])
                ]
                data["events"] = [
                    {"prototype": e["prototype"], "days_left": e["days_left"]}
                    for e in data.get("events", [])
                ]
                data["note"] = "默认单机模式不揭示潜变量真值；启用鉴权（--auth）后教师/研究者可看真值。"
            return self._json(data)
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
        if parsed.path == "/api/reality/profile":
            return self._json(self.terminal.reality_profile())
        if parsed.path == "/api/crowd/roster":
            query = parse_qs(parsed.query)
            return self._json(self.terminal.crowd_roster(
                query.get("market", ["CN"])[0], query.get("stock", ["AAA"])[0]))
        if parsed.path == "/api/export/review_pack":
            query = parse_qs(parsed.query)
            return self._json(self.terminal.export_review_pack(
                query.get("market", ["CN"])[0], query.get("stock", ["AAA"])[0]))
        if parsed.path == "/api/timemachine":
            return self._json(self.terminal.history_list())
        if parsed.path == "/api/tasks":
            self._json(self.terminal.tasks())
            return
        if parsed.path == "/api/challenge":
            self._json(self.terminal.challenge_status())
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
                    query.get("adjust", ["none"])[0],
                    query.get("legacy", ["0"])[0] in ("1", "true"),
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
            "/api/admin/reset": self.admin_full_reset,
            "/api/admin/rewind": self.admin_rewind,
            "/api/reality/save": self.terminal.reality_save,
            "/api/reality/run": self.terminal.reality_run,
            "/api/reality/export": self.terminal.export_reality_pack,
            "/api/watchlist": self.terminal.watch,
            "/api/alert": self.terminal.set_alert,
            "/api/admin/time": self.terminal.admin_time,
            "/api/admin/boundary": self.terminal.advance_boundary,
            "/api/classroom/run": self.terminal.classroom_run,
            "/api/classroom/export": self.terminal.classroom_export,
            "/api/admin/inject": self.terminal.admin_inject,
            "/api/admin/scenario": self.terminal.admin_scenario,
            "/api/admin/policy": self.terminal.admin_policy,
            "/api/admin/batch": self.terminal.admin_batch,
            "/api/admin/region": self.terminal.admin_region,
            "/api/admin/rumor": self.terminal.admin_rumor,
            "/api/admin/params": self.terminal.admin_params,
            "/api/admin/preset": self.terminal.admin_preset,
            "/api/admin/fork": self.terminal.admin_fork,
            "/api/order": self.terminal.place,
            "/api/challenge/start": self.terminal.challenge_start,
            "/api/challenge/reset": self.terminal.challenge_reset,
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
        # 玩家一动手（下单、撤单、动政策、丢事件、改资金、跑挑战……），
        # 就退出"按原存档回放"，改成从当下这个新状态继续算——后面自然走上另一条路。
        # 推进时间本身（step/tick/boundary）和只读查询不算干预。
        _PASSIVE = {"/api/step", "/api/tick", "/api/admin/boundary", "/api/admin/rewind"}
        if self.path not in _PASSIVE:
            self.terminal._rewinding = False
        try:
            self._json(handler(payload))
        except (ValueError, KeyError, TypeError) as exc:
            self._json({"ok": False, "message": f"参数错误：{exc}"}, 400)
        # 写操作后落盘完整状态（tick 除外——tick 收盘时自己会存，盘中高频存会拖慢）。
        # 这样玩家下单/注入/挑战/资金后直接关窗口，下次打开也不会丢。
        if self.path != "/api/tick":
            self.terminal._save_state()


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
    # 启动时把当前这一天存进时光机：保证"现在"永远是个能回去的点，
    # 也避免刚打开时时光机面板一片空白。
    try:
        server.RequestHandlerClass.terminal._save_state()
    except Exception:
        pass
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("已停止")


if __name__ == "__main__":
    main()
