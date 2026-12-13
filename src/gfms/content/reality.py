"""现实对齐推演：拿现实世界的参数快照，让模拟器推演一只股票往后怎么走。

设计意图（修修的原话："从模拟中来，到实践中去"）：
  你在实盘看到的是一只股票现在的价格。你想知道的是"往后可能怎么走"。
  这台推演器让你把现实里的东西录进来——政策利率、通胀、GDP、失业率、油价、
  这家公司自己的股价、每股收益、每股净资产、总股本、营收增速、所在行业——
  然后用模拟器在这套初始条件上跑很多遍（不同随机种子），
  得到一条中位路径、一条乐观路径、一条悲观路径，以及最大回撤和波动率。

为什么跑很多遍而不是一遍：
  一遍只能给你一条线，那条线是运气。跑几十遍看分布，
  才能回答"大概率在哪个区间"这个问题——这才是能拿去做判断的东西。

为什么不动主盘面：
  这是一台独立的推演装置，用自己的账本和世界，不碰你正在跑的那 4 个市场，
  所以你的持仓、任务进度、时光机存档都不受影响。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from statistics import median

from ..core import ruleset as rs
from ..core.calendar import TradingCalendar
from ..core.macro import MacroBook, MacroState
from .holidays import HOLIDAYS_2026
from .universe import INDUSTRIES, MARKET_META
from ..lab.market import MarketWorld


@dataclass
class RealityProfile:
    """一只股票在现实世界里的参数快照。

    人类单位（百分比、元），进引擎时再换算成基点、分，避免到处手算。
    """

    name: str = "现实对齐样本"
    code: str = "REL001"
    industry: str = "科技"
    market: str = "CN"          # 用哪个市场的交易规则和日历
    as_of: str = "2026-12-10"   # 这些数据是哪天的
    note: str = ""              # 一句话备注：这是谁、为什么看它

    # ---- 宏观（现实值） ----
    policy_rate_pct: float = 3.00     # 政策利率 / 一年期 LPR
    inflation_pct: float = 2.00       # CPI 同比
    gdp_growth_pct: float = 5.00      # GDP 同比增速
    unemployment_pct: float = 5.00    # 失业率
    oil_price: float = 78.0           # 国际油价，美元/桶

    # ---- 公司（现实值） ----
    price: float = 100.00             # 当前股价，元
    eps: float = 2.00                 # 每股收益（近十二个月），元
    book_value_per_share: float = 20.00  # 每股净资产，元
    total_shares: int = 1_000_000_000  # 总股本，股
    revenue_growth_pct: float = 10.00  # 营收同比增速
    free_float_pct: float = 60.0      # 自由流通比例

    # ---- 推演设置 ----
    days: int = 60                    # 推演多少个交易日
    seeds: int = 24                   # 跑多少个随机种子
    agents: int = 8                   # 每遍多少机构代理
    crowd: int = 400                  # 每遍多少散户

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "RealityProfile":
        known = {k: v for k, v in (data or {}).items() if k in cls.__dataclass_fields__}
        return cls(**known)

    # ---- 派生量：给界面看，也用来校验输入合不合理 ----
    @property
    def pe(self) -> float:
        return round(self.price / self.eps, 2) if self.eps else 0.0

    @property
    def pb(self) -> float:
        return round(self.price / self.book_value_per_share, 2) if self.book_value_per_share else 0.0

    @property
    def market_cap(self) -> float:
        """总市值，亿元。"""
        return self.price * self.total_shares / 1e8

    def warnings(self) -> list[str]:
        """输入体检：不合理的参数先指出来，别让它悄悄跑出一个荒唐结果。"""
        out: list[str] = []
        if self.industry not in INDUSTRIES:
            out.append(f"行业「{self.industry}」不在预设的八个行业里，传导规则会按默认处理")
        if self.market not in MARKET_META:
            out.append(f"市场「{self.market}」不认识，会按 A 股规则跑")
        if self.price <= 0:
            out.append("股价必须大于零")
        if self.total_shares <= 0:
            out.append("总股本必须大于零")
        if self.eps < 0:
            out.append("每股收益为负（公司在亏损），市盈率没有意义，推演仍然可以跑")
        if self.eps > 0 and self.pe > 200:
            out.append(f"市盈率 {self.pe} 倍偏高，模拟里的价值锚会很松，波动会大")
        if self.book_value_per_share > 0 and self.pb > 20:
            out.append(f"市净率 {self.pb} 倍偏高，说明价格远远脱离净资产")
        if not 0 < self.free_float_pct <= 100:
            out.append("自由流通比例要在 0 到 100 之间")
        if self.days < 5:
            out.append("推演天数太短，至少 5 个交易日才有意义")
        return out


def _macro_for(profile: RealityProfile) -> MacroBook:
    """把现实宏观参数装进引擎的宏观状态。

    为什么这么映射：
      · 政策利率、CPI、失业率是一一对应的现成字段，直接换算成基点。
      · GDP 增速没有单列字段，拆成"潜在增速 + 产出缺口"两部分：
        长期增速进潜在增速，比潜在高出的部分进产出缺口，这样泰勒规则会
        自动推出"该不该加息"，方向就不会拍脑袋。
      · 油价按指数化处理，78 美元/桶对应基准一万。
    """
    state = MacroState()
    state.policy_rate_bps = int(round(profile.policy_rate_pct * 100))
    state.inflation_bps = int(round(profile.inflation_pct * 100))
    state.target_inflation_bps = 200
    state.core_inflation_bps = int(round(profile.inflation_pct * 100))
    state.inflation_expectation_bps = int(round(profile.inflation_pct * 100))
    state.unemployment_bps = int(round(profile.unemployment_pct * 100))
    state.natural_unemployment_bps = 500
    state.neutral_rate_bps = max(0, int(round(profile.policy_rate_pct * 100)) - 100)
    # GDP 增速拆成"潜在增速"和"产出缺口"：高于 3% 的部分当作景气缺口，
    # 低于 3% 的当作收缩。3% 是这套模型里中性增速的经验位置。
    growth_bps = int(round(profile.gdp_growth_pct * 100))
    state.potential_growth_bps = 300
    state.output_gap_bps = max(-500, min(500, growth_bps - 300))
    state.business_cycle_bps = max(-500, min(500, (growth_bps - 300) * 2 // 3))
    # 油价：78 美元/桶 = 一万基准
    state.oil_price_bps = max(1_000, int(round(profile.oil_price / 78.0 * 10_000)))
    # 信心按增长和失业推：经济好、失业低，信心就高
    confidence = 100 + state.output_gap_bps // 4 - (state.unemployment_bps - 500) // 3
    state.consumer_confidence = max(40, min(160, confidence))
    state.business_confidence = max(40, min(160, confidence))
    state.risk_premium_bps = 100
    return MacroBook(state=state)


# 行业久期：利率变动对估值的杀伤力。成长股现金流更远，对贴现率最敏感；
# 银行、能源这种当期现金流占比高的，反而没那么怕加息。
INDUSTRY_DURATION = {
    "科技": 14, "医疗": 11, "消费": 8, "工业": 6,
    "材料": 5, "能源": 5, "金融": 3, "公用事业": 8,
}


def _evolve_macro(world, profile: RealityProfile, day_index: int, seed: int) -> None:
    """推演器自己的宏观演化：以你填的现实值为锚，在上面叠周期和扰动。

    为什么不直接让引擎的 MacroState.step 跑：那套是给长跑统计用的，
    产出缺口长期为正时通胀会自我强化（实测 60 天推到 9% 通胀、9.6% 利率），
    那是模型跑飞，不是推演现实。这里改成"现实值 + 可控波动"：
      · 通胀围绕你填的 CPI，随景气上下浮动；
      · 政策利率按泰勒规则的思路跟随通胀，但每天最多动 5 个基点；
      · 景气周期用一条正弦波，相位由种子决定——不同种子代表"未来宏观走的
        是另一条可能的路"，这才有分化可看。
    """
    import math
    import random

    st = world.macro.state
    rng = random.Random(seed * 7919 + day_index)
    # 相位由种子决定：24 个种子摊在一条周期上，各自处于不同的宏观时点。
    phase = (seed % 97) / 97.0 * 6.283
    # 一个完整景气周期约 80 个交易日（四个月），60 天推演正好走过大半段。
    wave = math.sin(day_index / 12.7 + phase)
    cycle_bps = int(wave * 70)          # 景气摆动幅度 ±70bp

    st.business_cycle_bps = cycle_bps
    st.output_gap_bps = cycle_bps * 3   # 景气直接体现在产出缺口上
    st.inflation_bps = max(
        0, int(profile.inflation_pct * 100 + cycle_bps // 2 + rng.randint(-6, 6)))
    st.core_inflation_bps = int(st.inflation_bps * 9 // 10)
    st.inflation_expectation_bps = st.inflation_bps
    st.unemployment_bps = max(
        250, int(profile.unemployment_pct * 100 - cycle_bps // 2 + rng.randint(-5, 5)))
    st.risk_premium_bps = max(20, int(100 - cycle_bps // 2 + rng.randint(-8, 8)))

    # 政策利率：现实利率为锚，通胀高于目标就往上抬，景气差就往下压，每天最多 5bp
    target = (int(profile.policy_rate_pct * 100)
              + (st.inflation_bps - 200) * 6 // 10
              + st.output_gap_bps // 6)
    target = max(25, min(1_000, target))
    move = max(-5, min(5, target - st.policy_rate_bps))
    st.policy_rate_bps = max(25, min(1_000, st.policy_rate_bps + move))

    st.consumer_confidence = max(40, min(160, 100 + cycle_bps // 2))
    st.business_confidence = max(40, min(160, 100 + cycle_bps // 2))
    st.oil_price_bps = max(1_000, int(profile.oil_price / 78.0 * 10_000))


def _macro_snapshot(world) -> tuple[int, int, int, int]:
    """只取推力计算要用的四个量，别复制整个宏观状态（那个类带 slots，不好浅拷）。"""
    st = world.macro.state
    return (st.policy_rate_bps, st.output_gap_bps,
            st.unemployment_bps, st.risk_premium_bps)


def _fair_price(profile: RealityProfile, world) -> int:
    """按当前宏观算出这只股票"应该值多少钱"（分）。

    三个乘数，每个都对应一条经济学常识：
      1. 贴现率：利率每高出中性利率 1 个百分点，估值按久期打折。
         成长股久期 14 → 高 1 个点就便宜 14%；银行久期 3 → 只便宜 3%。
         这就是为什么加息时科技股跌得比银行惨。
      2. 盈利：产出缺口每改善 100 个基点，盈利预期上调约 3%。
      3. 风险：风险溢价每高 10 个基点，市场要多要 1% 的补偿。
    """
    st = world.macro.state
    base = max(1, int(round(profile.price * 100)))
    duration = INDUSTRY_DURATION.get(profile.industry, 8)

    # 1) 贴现率：政策利率相对 2% 中性利率的偏离（百分点）
    rate_dev = (st.policy_rate_bps - 200) / 100.0
    rate_factor = 1.0 - rate_dev * duration / 100.0
    rate_factor = max(0.25, min(2.5, rate_factor))

    # 2) 盈利：产出缺口
    growth_factor = 1.0 + st.output_gap_bps / 10_000.0 * 3.0
    growth_factor = max(0.7, min(1.4, growth_factor))

    # 3) 风险：风险溢价相对 100bp 基准的偏离
    risk_factor = 1.0 - (st.risk_premium_bps - 100) / 10_000.0
    risk_factor = max(0.7, min(1.4, risk_factor))

    return max(1, int(base * rate_factor * growth_factor * risk_factor))


def _apply_macro(world, profile: RealityProfile, prev) -> None:
    """把宏观的合理估值落到这只股票上：移动估值锚和每个代理的基本面。

    做法是"算出目标价位，然后温和地走过去"，而不是每天推一点点：
      · 目标价位由 _fair_price 按当前利率、景气、风险算出来；
      · 现状每次只走八分之一，避免估值一天跳变（真实的估值重估需要时间）；
      · 基本面跟着锚一起走，否则代理心里的参考价和做市商的报价中心会脱节。
    """
    target = _fair_price(profile, world)
    current = world.fundamental_anchor
    step = (target - current) // 8
    if step == 0 and target != current:
        step = 1 if target > current else -1
    world.fundamental_anchor = max(1, current + step)
    for agent in world.agents():
        agent.fundamental = max(1, agent.fundamental + (world.fundamental_anchor - agent.fundamental) // 4)


def _apply_reversion(world, profile: RealityProfile) -> None:
    """价格离估值锚太远时，往回收一点。

    为什么必须有这一条：引擎里的散户"持股少、现金多"，天生偏买，
    实测十天上冲 40%；反过来现金给少了就九天砸 20%。
    单靠调初始资金永远调不平，所以加一道价值回归：价格偏离合理估值超过 4%
    就产生反方向的漂移，偏离越大拉得越狠，单日上限 4%。
    这既符合"价格长期围绕价值"的常识，也保证推演不会单边跑飞。
    """
    price = world.book.last_price()
    anchor = world.fundamental_anchor
    if not price or not anchor:
        world.exogenous_drift_bps = 0
        return
    deviation = (price - anchor) * 10_000 // anchor
    if abs(deviation) <= 400:
        world.exogenous_drift_bps = 0
        return
    world.exogenous_drift_bps = max(-40, min(40, -deviation // 10))


def _build_world(profile: RealityProfile, seed: int, start: date) -> MarketWorld:
    """按现实参数造一个独立世界，价格和基本面都对齐到现实值。"""
    market_key = profile.market if profile.market in MARKET_META else "CN"
    meta = MARKET_META[market_key]
    ruleset = getattr(rs, market_key)
    calendar = TradingCalendar(
        meta["timezone"], ruleset.sessions,
        HOLIDAYS_2026[meta["holidays"]], frozenset({2026}),
        infer_uncovered=True,
    )

    real_price = max(1, int(round(profile.price * 100)))   # 元 -> 分
    agents = max(2, profile.agents)

    # 股本要缩放到引擎能吃饱的量级。
    # 引擎的分红逻辑是按"总股本的四分之一分给散户"来的（默认股本才十万股），
    # 直接把二十亿股塞进去，每个散户会分到八十多万股、现金却只有几百万，
    # 结果是全员只能砸盘——实测开局九天跌 20% 就是这么来的。
    # 这里保持每股价格不变，只缩股数：推演看的是涨跌幅，不是总市值。
    engine_shares = max(200_000, min(4_000_000, int(profile.total_shares) // 1_000))
    # 机构手里的货要够卖：散户天生偏买，机构要是没筹码，盘口就只有买没有卖。
    # 让机构拿六成，散户按引擎规则拿四分之一，两边力量才拉得平。
    shares_per_agent = max(10_000, engine_shares * 6 // 10 // agents)

    world = MarketWorld(
        seed,
        ruleset=ruleset,
        calendar=calendar,
        start_date=start,
        stock=profile.code,
        agent_count=agents,
        total_shares=engine_shares,
        shares_per_agent=shares_per_agent,
        crowd_size=max(0, profile.crowd),
        crowd_activation_bps=900,
        opening_auction=True,
        macro=_macro_for(profile),
        # 关键：把价值锚从默认的 100.00 元改成现实股价。
        # 引擎默认所有股票都围绕 100 元回归、并夹在 65~150 元之间，
        # 不改这个锚，25 元的股票会被硬拽回 100 元，推演结果毫无意义。
        fundamental_anchor=real_price,
        # 现金给到市值的三倍：够买、但不至于把价格一路推飞。
        cash_per_agent=max(200_000_000, engine_shares * real_price * 3 // agents),
    )

    # 把价格和基本面从默认值挪到现实价位，让世界第一天就站在真实价位上。
    for agent in world.agents():
        agent.fundamental = real_price
    world.book._last_price = real_price
    return world


def run_scenario(profile: RealityProfile, start: date | None = None) -> dict:
    """跑一次完整推演：多个种子各跑一遍，汇总成三档路径。

    返回的东西分三块：
      · paths：逐日价格路径（中位/乐观/悲观），能直接画折线；
      · summary：最终收益、最大回撤、波动率的分布；
      · seeds：每个种子的明细，想深挖就点开看。
    """
    start = start or date(2026, 3, 2)
    seed_count = max(1, min(120, int(profile.seeds)))
    days = max(5, min(500, int(profile.days)))
    base_seed = 900_000

    finals: list[dict] = []
    daily_closes: list[list[int]] = []

    for index in range(seed_count):
        world = _build_world(profile, base_seed + index * 37, start)
        # 一次性把日期表取出来，逐个推进。不能对着同一个 world 反复 trading_dates(1)，
        # 那每次都从起点返回，会把同一天跑很多遍。
        dates = world.trading_dates(days)
        closes: list[int] = []
        peak = world.book.last_price() or 1
        max_drawdown = 0
        prev_state = None
        for day_index, day in enumerate(dates):
            # 顺序很重要：先把宏观推到当天、把估值锚和回归力都准备好，
            # 再让世界跑这一天。反过来的话，调整要晚一天才生效。
            _evolve_macro(world, profile, day_index, base_seed + index * 37)
            _apply_macro(world, profile, prev_state)
            _apply_reversion(world, profile)
            prev_state = _macro_snapshot(world)
            world.run_day(day)
            price = world.book.last_price() or 0
            if not price:
                continue
            closes.append(price)
            peak = max(peak, price)
            drawdown = (peak - price) * 10_000 // max(1, peak)
            max_drawdown = max(max_drawdown, drawdown)
        if not closes:
            continue
        entry = closes[0] or real_entry(profile)
        final = closes[-1]
        ret_bps = (final - entry) * 10_000 // max(1, entry)
        moves = [abs(closes[i] - closes[i - 1]) * 10_000 // max(1, closes[i - 1])
                 for i in range(1, len(closes))]
        finals.append({
            "seed": base_seed + index * 37,
            "entry": entry,
            "final": final,
            "return_pct": ret_bps / 100,
            "max_drawdown_pct": max_drawdown / 100,
            "volatility_bps": (sum(moves) // len(moves)) if moves else 0,
            "last_trade_id": world.trades[-1].trade_id if world.trades else 0,
        })
        daily_closes.append(closes)

    if not finals:
        return {"ok": False, "message": "推演没有产生任何价格，检查输入参数"}

    # 三档路径：逐日取分位。路径长度不齐时按最短对齐（市场休市天数不同）。
    width = min(len(c) for c in daily_closes)
    median_path, optimistic_path, pessimistic_path = [], [], []
    for day_index in range(width):
        column = sorted(c[day_index] for c in daily_closes)
        low = column[max(0, int(len(column) * 0.1) - 1)]
        high = column[min(len(column) - 1, int(len(column) * 0.9))]
        median_path.append(median(column))
        pessimistic_path.append(low)
        optimistic_path.append(high)

    returns = sorted(f["return_pct"] for f in finals)
    drawdowns = sorted(f["max_drawdown_pct"] for f in finals)
    vols = sorted(f["volatility_bps"] for f in finals)

    def pick(values: list[float], q: float) -> float:
        if not values:
            return 0.0
        return round(values[min(len(values) - 1, max(0, int(len(values) * q)))], 2)

    up = sum(1 for r in returns if r > 0)
    return {
        "ok": True,
        "profile": profile.to_dict(),
        "derived": {"pe": profile.pe, "pb": profile.pb,
                    "market_cap_yi": round(profile.market_cap, 2),
                    "warnings": profile.warnings()},
        "days": width,
        "runs": len(finals),
        "paths": {
            "median": [p / 100 for p in median_path],
            "optimistic": [p / 100 for p in optimistic_path],
            "pessimistic": [p / 100 for p in pessimistic_path],
        },
        "summary": {
            "entry_price": round((median_path[0] if median_path else 0) / 100, 2),
            "median_return_pct": pick(returns, 0.5),
            "optimistic_return_pct": pick(returns, 0.9),
            "pessimistic_return_pct": pick(returns, 0.1),
            "best_return_pct": round(returns[-1], 2),
            "worst_return_pct": round(returns[0], 2),
            "up_probability_pct": round(up * 100 / len(returns), 1),
            "median_drawdown_pct": pick(drawdowns, 0.5),
            "worst_drawdown_pct": round(drawdowns[-1], 2),
            "median_volatility_bps": int(median(vols)) if vols else 0,
        },
        "seeds": finals,
        "how_to_read": (
            "跑了几十遍，每遍用不同的随机种子，得到几十条可能的走势。"
            "「中位」是排在正中间那条，一半的走势比它好、一半比它差；"
            "「乐观」是第九成那个位置（比九成的走势都好）；"
            "「悲观」是第一个十分位（只比一成的走势好）。"
            "上涨概率是把几十遍里最终赚钱的次数占比算出来的——"
            "它不是预言，是这套模型在给定初始条件下的倾向。"
        ),
    }


def real_entry(profile: RealityProfile) -> int:
    """兜底入场价：推演没能产生成交时，至少用现实股价当基准。"""
    return max(1, int(round(profile.price * 100)))


# ---------- 配置文件读写：让参数能存下来，下次接着用 ----------

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "data" / "reality_profile.json"


def load_profile(path: Path | str | None = None) -> RealityProfile:
    """读配置；文件不存在或坏了就返回默认值，不让界面打不开。"""
    target = Path(path) if path else DEFAULT_PATH
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return RealityProfile.from_dict(data)
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return RealityProfile()


def save_profile(profile: RealityProfile, path: Path | str | None = None) -> Path:
    """存配置，返回实际写入的路径。"""
    target = Path(path) if path else DEFAULT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(profile.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return target
