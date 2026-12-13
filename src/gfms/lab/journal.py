"""复盘数据打包：把一局里发生的一切摊平成能学、能拿来训练的表。

产出四张表（打包成一个 zip 交给前端下载）：
  1. 成交明细 journal.csv —— 每一笔成交：谁卖给谁、什么价、多少量、双方当时的画像、
     成交后各自的持仓和现金、那天出了什么新闻、什么事件、当天涨跌。
  2. 散户名录 roster.csv —— 每个散户的编号、风格、风险档位、行业信心、初始资金、
     现在还有多少钱和股、累计买卖、已实现盈亏、交易次数。
  3. 逐日时间线 timeline.csv —— 每个交易日的开高低收、涨跌幅、成交量、当天新闻和事件。
  4. 机器可读 journal.jsonl —— 和成交明细同内容的 JSON Lines，一行一条，直接喂模型。

为什么这么设计：学生复盘要能追一个散户看完一整条线（编号稳定），
研究者要能统计（列全、可聚合），训练要用（JSONL + 明确字段）。
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from ..content.crowd_names import (
    RISK_NAMES,
    SOURCE_NAMES,
    STYLE_NAMES,
    crowd_alias,
    crowd_label,
    role_of,
)


@dataclass(frozen=True, slots=True)
class SimpleTrade:
    """只带复盘需要的字段的成交记录：既能由内存里的 Trade 转来，
    也能从成交总账（数据库）直接造出来，两者在复盘里等价。"""
    trade_id: int
    ts: int
    price: int
    qty: int
    buyer: str
    seller: str


def _stamp(calendar, ts: int) -> tuple[str, str]:
    """毫秒时间戳 -> (交易日日期, 当地市场的时分秒)。

    必须用市场自己的时区：之前按 UTC 取，A 股 09:30 开盘会显示成 01:30。
    """
    try:
        local = calendar.local_datetime(ts)
        return local.date().isoformat(), local.strftime("%H:%M:%S")
    except Exception:
        from datetime import datetime, timezone

        moment = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
        return moment.date().isoformat(), moment.strftime("%H:%M:%S")


def _agent_state(world, key: str) -> dict[str, int]:
    agent = world._agents.get(key)
    if agent is None:
        return {"cash": 0, "shares": 0}
    return {
        "cash": world.ledger.balance(agent.cash_available),
        "shares": (world.ledger.balance(agent.sec_available)
                   + world.ledger.balance(agent.sec_pending)),
    }


def _profile(world, key: str) -> dict[str, Any]:
    agent = world._agents.get(key)
    if agent is None:
        return {"alias": key, "role": role_of(key), "label": role_of(key),
                "style": "", "risk": "", "affinity": ""}
    role = role_of(key)
    if role == "玩家":
        # 玩家是人，不是策略；别给他编一个"看基本面"的机器标签。
        return {"alias": "玩家", "role": "玩家", "label": "玩家（就是你）",
                "style": "", "risk": "", "affinity": ""}
    style = STYLE_NAMES.get(agent.style, agent.style)
    risk = RISK_NAMES.get(agent.risk_profile, agent.risk_profile)
    if key.startswith("crowd:"):
        return {
            "alias": crowd_alias(key),
            "role": role,
            "label": crowd_label(agent),
            "style": style,
            "risk": risk,
            "affinity": agent.industry_affinity,
        }
    # 机构和做市商也各有风格，别只写"机构"两个字，复盘时看不出它在干什么。
    return {
        "alias": key,
        "role": role,
        "label": f"{role}（{style}）" if style else role,
        "style": style,
        "risk": risk,
        "affinity": agent.industry_affinity,
    }


def _news_by_day(world) -> dict[int, list[str]]:
    """按天归集新闻，重的排前面：复盘时第一眼看到的是那天真正推动市场的那条。"""
    buckets: dict[int, list[tuple[int, str]]] = defaultdict(list)
    for item in world.news:
        source = SOURCE_NAMES.get(getattr(item, "source", ""), "")
        tone = item.true_effect_bps
        sign = "利好" if tone > 0 else ("利空" if tone < 0 else "中性")
        buckets[int(item.publish_day)].append(
            (abs(tone), f"[{source}·{sign}{tone / 100:+.2f}%] {item.text}")
        )
    return {day: [text for _, text in sorted(items, key=lambda x: -x[0])]
            for day, items in buckets.items()}


def _events_by_day(world) -> dict[int, list[str]]:
    out: dict[int, list[str]] = defaultdict(list)
    for event in getattr(world.events, "active", []):
        out[int(event.day_index)].append(
            f"{event.prototype_key}（{event.effect_bps / 100:+.2f}%，持续 {event.duration_days} 天）"
        )
    for event in getattr(world, "event_history", []):
        day = int(getattr(event, "day_index", 0))
        key = getattr(event, "prototype_key", "")
        if key:
            text = f"{key}（{getattr(event, 'effect_bps', 0) / 100:+.2f}%）"
            if text not in out[day]:
                out[day].append(text)
    return out


def _daily_bars(world, records=None) -> dict[str, dict[str, Any]]:
    """按日历切出每日开高低收和成交量。"""
    out: dict[str, dict[str, Any]] = {}
    for trade in (records if records is not None else world.trades):
        day, _ = _stamp(world.calendar, trade.ts)
        bar = out.get(day)
        if bar is None:
            out[day] = {"open": trade.price, "high": trade.price, "low": trade.price,
                        "close": trade.price, "volume": trade.qty, "trades": 1}
        else:
            bar["high"] = max(bar["high"], trade.price)
            bar["low"] = min(bar["low"], trade.price)
            bar["close"] = trade.price
            bar["volume"] += trade.qty
            bar["trades"] += 1
    return out


JOURNAL_COLUMNS = [
    "序号", "成交编号", "交易日序号", "交易日期", "时间", "市场", "股票", "股票名",
    "买方编号", "买方身份", "买方画像", "买方风格", "买方风险档", "买方行业信心",
    "卖方编号", "卖方身份", "卖方画像", "卖方风格", "卖方风险档", "卖方行业信心",
    "成交价", "数量", "成交金额", "买方成交后持股", "买方成交后现金",
    "卖方成交后持股", "卖方成交后现金",
    "当日涨跌幅%", "当日新闻", "当日事件",
    "玩家这一笔方向", "玩家成交后持股", "玩家成交后现金", "玩家累计收益%",
]


def build_journal(world, market: str, stock: str, stock_name: str,
                  records=None) -> list[dict[str, Any]]:
    """逐笔成交摊平，同时重放每个参与者的持仓和现金，记下成交后的状态。

    records 传成交总账里的全量记录；不传就用内存里的 world.trades
    （那份会被状态快照瘦身裁掉，只适合临时看一眼）。
    """
    news = _news_by_day(world)
    events = _events_by_day(world)
    bars = _daily_bars(world, records)
    ordered = sorted(records if records is not None else world.trades,
                     key=lambda t: (t.ts, t.trade_id))

    # 重放：从终态往回推初始值，再顺着成交把每一刻的状态还原出来。
    delta_cash: dict[str, int] = defaultdict(int)
    delta_shares: dict[str, int] = defaultdict(int)
    for trade in ordered:
        delta_cash[trade.buyer] -= trade.price * trade.qty
        delta_shares[trade.buyer] += trade.qty
        delta_cash[trade.seller] += trade.price * trade.qty
        delta_shares[trade.seller] -= trade.qty

    running: dict[str, dict[str, int]] = {}
    for key in set(delta_cash) | set(delta_shares):
        state = _agent_state(world, key)
        running[key] = {
            "cash": state["cash"] - delta_cash.get(key, 0),
            "shares": state["shares"] - delta_shares.get(key, 0),
        }

    # 玩家初始总资产：用重放还原出的"开局那一刻"的钱和股来算，
    # 不能拿他第一笔成交那一刻当起点——那样第一笔永远是 0%，看着像没赚没亏。
    player_key = "agent:000"
    player_start = None
    if player_key in running:
        first_price = ordered[0].price if ordered else 10_000
        origin = running[player_key]
        player_start = origin["cash"] + origin["shares"] * first_price

    # 玩家初始总资产，用来算累计收益率
    rows: list[dict[str, Any]] = []
    day_return: dict[str, int] = {}
    previous_close: int | None = None
    for day in sorted(bars):
        close = bars[day]["close"]
        day_return[day] = ((close - previous_close) * 10_000 // previous_close
                           if previous_close else 0)
        previous_close = close
    day_order = {day: index for index, day in enumerate(sorted(bars), start=1)}

    for index, trade in enumerate(ordered, start=1):
        day, clock = _stamp(world.calendar, trade.ts)
        amount = trade.price * trade.qty
        buyer = running.setdefault(trade.buyer, {"cash": 0, "shares": 0})
        seller = running.setdefault(trade.seller, {"cash": 0, "shares": 0})
        buyer["cash"] -= amount
        buyer["shares"] += trade.qty
        seller["cash"] += amount
        seller["shares"] -= trade.qty

        bprof = _profile(world, trade.buyer)
        sprof = _profile(world, trade.seller)
        if player_key in (trade.buyer, trade.seller):
            side = "买入" if trade.buyer == player_key else "卖出"
            pstate = running.get(player_key, {"cash": 0, "shares": 0})
            equity = pstate["cash"] + pstate["shares"] * trade.price
            base = player_start if player_start else max(1, equity)
            pnl = (equity - base) * 10_000 // max(1, base)
            player_side, p_shares, p_cash, p_pnl = side, pstate["shares"], pstate["cash"], pnl / 100
        else:
            player_side, p_shares, p_cash, p_pnl = "", "", "", ""

        rows.append({
            "序号": index,
            "成交编号": trade.trade_id,
            "交易日序号": day_order.get(day, 1),
            "交易日期": day,
            "时间": clock,
            "市场": market,
            "股票": stock,
            "股票名": stock_name,
            "买方编号": bprof["alias"],
            "买方身份": bprof["role"],
            "买方画像": bprof["label"],
            "买方风格": bprof["style"],
            "买方风险档": bprof["risk"],
            "买方行业信心": bprof["affinity"],
            "卖方编号": sprof["alias"],
            "卖方身份": sprof["role"],
            "卖方画像": sprof["label"],
            "卖方风格": sprof["style"],
            "卖方风险档": sprof["risk"],
            "卖方行业信心": sprof["affinity"],
            "成交价": f"{trade.price / 100:.2f}",
            "数量": trade.qty,
            "成交金额": f"{amount / 100:.2f}",
            "买方成交后持股": buyer["shares"],
            "买方成交后现金": f"{buyer['cash'] / 100:.2f}",
            "卖方成交后持股": seller["shares"],
            "卖方成交后现金": f"{seller['cash'] / 100:.2f}",
            "当日涨跌幅%": f"{day_return.get(day, 0) / 100:.2f}",
            "当日新闻": " ｜ ".join(news.get(_day_index_of(world, day), [])),
            "当日事件": " ｜ ".join(events.get(_day_index_of(world, day), [])),
            "玩家这一笔方向": player_side,
            "玩家成交后持股": p_shares,
            "玩家成交后现金": f"{p_cash / 100:.2f}" if p_cash != "" else "",
            "玩家累计收益%": f"{p_pnl:.2f}" if p_pnl != "" else "",
        })
    return rows


def _day_index_of(world, day_text: str) -> int:
    """交易日期字符串 -> 第几个交易日（新闻和事件都按这个索引存）。"""
    cache = getattr(world, "_day_text_index", None)
    if cache is None:
        cache = {}
        for index, day in enumerate(world.trading_dates(max(1, world._day_index + 1))):
            cache[day.isoformat()] = index
        world._day_text_index = cache
    return cache.get(day_text, 0)


def build_roster(world, records=None) -> list[dict[str, Any]]:
    """散户名录：编号、画像、钱、股、交易次数、已实现盈亏。"""
    bought: dict[str, list[tuple[int, int]]] = defaultdict(list)
    bought_qty: dict[str, int] = defaultdict(int)
    sold_qty: dict[str, int] = defaultdict(int)
    sold_amount: dict[str, int] = defaultdict(int)
    trades_count: dict[str, int] = defaultdict(int)
    for trade in (records if records is not None else world.trades):
        if trade.buyer.startswith("crowd:"):
            bought[trade.buyer].append((trade.price, trade.qty))
            bought_qty[trade.buyer] += trade.qty
            trades_count[trade.buyer] += 1
        if trade.seller.startswith("crowd:"):
            sold_qty[trade.seller] += trade.qty
            sold_amount[trade.seller] += trade.price * trade.qty
            trades_count[trade.seller] += 1

    rows = []
    for key, agent in sorted(world._agents.items()):
        if not key.startswith("crowd:"):
            continue
        state = _agent_state(world, key)
        # 已实现盈亏：卖出的钱 - 卖出的股按加权买入成本算
        lots = bought.get(key, [])
        total_qty = sum(q for _, q in lots)
        total_cost = sum(p * q for p, q in lots)
        avg_cost = total_cost // max(1, total_qty)
        realized = sold_amount.get(key, 0) - avg_cost * sold_qty.get(key, 0)
        rows.append({
            "编号": crowd_alias(key),
            "身份": "散户",
            "画像": crowd_label(agent),
            "风格": STYLE_NAMES.get(agent.style, agent.style),
            "风险档位": RISK_NAMES.get(agent.risk_profile, agent.risk_profile),
            "行业信心": agent.industry_affinity,
            "初始持股": agent.initial_shares,
            "当前持股": state["shares"],
            "当前现金": f"{state['cash'] / 100:.2f}",
            "累计买入股数": bought_qty.get(key, 0),
            "累计卖出股数": sold_qty.get(key, 0),
            "加权买入成本": f"{avg_cost / 100:.2f}" if avg_cost else "",
            "已实现盈亏": f"{realized / 100:.2f}",
            "成交笔数": trades_count.get(key, 0),
        })
    return rows


def build_timeline(world, records=None) -> list[dict[str, Any]]:
    """逐日时间线：开高低收、涨跌幅、成交量，当天有哪些新闻和事件。

    成交明细可能不全（旧版本没把成交落库，内存里那份还会被快照瘦身裁掉），
    但每日收盘价一直在 world.closes 里。所以先用成交聚合出有开高低收的天，
    再用收盘价把缺的天补齐——宁可某些天只有收盘价，也不要整张时间线只剩两天。
    """
    news = _news_by_day(world)
    events = _events_by_day(world)
    bars = _daily_bars(world, records)

    # 用 K 线补齐：world.closes 是逐日收盘价，和 trading_dates 一一对应。
    try:
        dates = world.trading_dates(len(world.closes))
        for index, close in enumerate(world.closes):
            if not close or index >= len(dates):
                continue
            day = dates[index].isoformat()
            if day not in bars:
                bars[day] = {"open": close, "high": close, "low": close,
                             "close": close, "volume": 0, "trades": 0,
                             "estimated": True}
    except Exception:
        pass

    rows = []
    previous: int | None = None
    for index, day in enumerate(sorted(bars), start=1):
        bar = bars[day]
        change = ((bar["close"] - previous) * 10_000 // previous) if previous else 0
        previous = bar["close"]
        day_index = _day_index_of(world, day)
        rows.append({
            "交易日序号": index,
            "日期": day,
            "开盘": f"{bar['open'] / 100:.2f}",
            "最高": f"{bar['high'] / 100:.2f}",
            "最低": f"{bar['low'] / 100:.2f}",
            "收盘": f"{bar['close'] / 100:.2f}",
            "涨跌幅%": f"{change / 100:.2f}",
            "成交量": bar["volume"],
            "成交笔数": bar["trades"],
            "振幅%": f"{(bar['high'] - bar['low']) * 10_000 // max(1, bar['low']) / 100:.2f}",
            "数据完整": "缺成交明细" if bar.get("estimated") else "完整",
            "新闻": " ｜ ".join(news.get(day_index, [])),
            "事件": " ｜ ".join(events.get(day_index, [])),
        })
    return rows


def to_csv(rows: list[dict[str, Any]], columns: list[str]) -> str:
    """转 CSV。字段里可能有逗号换行，一律加引号转义。"""
    def esc(value: Any) -> str:
        text = str(value)
        if any(ch in text for ch in (",", '"', "\n", "\r")):
            return '"' + text.replace('"', '""') + '"'
        return text

    lines = [",".join(esc(col) for col in columns)]
    for row in rows:
        lines.append(",".join(esc(row.get(col, "")) for col in columns))
    return "\n".join(lines) + "\n"


def to_jsonl(rows: list[dict[str, Any]], columns: list[str]) -> str:
    """JSON Lines：一行一个对象，缺的列补空，方便直接读进训练脚本。"""
    lines = []
    for row in rows:
        lines.append(json.dumps({col: row.get(col, "") for col in columns},
                                ensure_ascii=False))
    return "\n".join(lines) + "\n"
