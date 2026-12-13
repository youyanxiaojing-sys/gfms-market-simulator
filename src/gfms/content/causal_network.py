"""因果网：宏观因子 → 行业 → 公司 → 价格 的传导矩阵（数据驱动）。

这是教育性的灵魂——让"美国加息打科技、中东战争抬油价、油价涨打化工"这类
一环扣一环、有强弱有快慢的因果链，真实地体现在盘面上。

与硬编码 if/else 的区别：这里把因果写成数据表。每条边带：
  - sign：方向（+1 同向、-1 反向）
  - strength：强度（因子每偏离均衡 100bp，行业当日漂移多少 bp）
  - lag_days：滞后（多少交易日后才开始生效，体现"有快有慢"）

真实市场依据（联网核实）：
  - 货币政策传导滞后平均 29 个月（4–29 个月区间）；对金融市场即时、对实体经济 6–18 个月。
  - 油价冲击：航空燃料占成本 34%（运输最痛）、化工/化肥/食品全被打、能源板块反而受益。

全部整数，单位基点。不引入任何网络依赖（I7）。
"""

from __future__ import annotations


# 宏观因子 → 行业 的传导矩阵。
# 每行：(宏观因子, 行业, 方向, 强度, 滞后天数)
# 强度语义：因子偏离均衡每 100bp，行业基本面每日漂移 strength bp。
# 方向语义：+1 因子涨则行业受益，-1 因子涨则行业受损。
SECTOR_EXPOSURE = (
    # —— 政策利率（加息/降息）——
    # 金融市场即时反应，实体经济滞后 1–6 个月
    ("policy_rate", "金融", +1, 8, 0),      # 银行净息差立竿见影（短期受益）
    ("policy_rate", "科技", -1, 12, 1),     # 成长股贴现率，长久期最痛
    ("policy_rate", "医疗", -1, 10, 1),     # 长久期，与科技同理
    ("policy_rate", "公用事业", -1, 10, 1), # 类债券，收益率竞争
    ("policy_rate", "工业", -1, 8, 20),     # 借贷成本，滞后约一个月
    ("policy_rate", "消费", -1, 7, 20),     # 按揭与消费信贷，滞后
    ("policy_rate", "材料", -1, 7, 25),     # 资本开支与库存融资
    ("policy_rate", "能源", -1, 5, 25),     # 项目融资成本，滞后

    # —— 通胀（物价上涨）——
    ("inflation", "能源", +1, 10, 0),       # 油价/商品价格传导
    ("inflation", "材料", +1, 9, 0),        # 大宗商品价格
    ("inflation", "金融", +1, 5, 0),        # 名义利率抬升
    ("inflation", "消费", -1, 6, 5),        # 成本压力，转嫁有限
    ("inflation", "公用事业", -1, 5, 5),    # 燃料成本
    ("inflation", "工业", -1, 4, 5),        # 原材料成本

    # —— 经济增长（产出缺口，景气/不景气）——
    ("output_gap", "工业", +1, 10, 0),      # 资本开支
    ("output_gap", "材料", +1, 10, 0),      # 需求拉动
    ("output_gap", "科技", +1, 9, 0),       # 订单
    ("output_gap", "消费", +1, 9, 0),       # 居民收入
    ("output_gap", "能源", +1, 7, 0),       # 能源需求
    ("output_gap", "金融", +1, 8, 5),       # 信贷需求滞后
    ("output_gap", "公用事业", +1, 3, 0),   # 防御性弱周期
    ("output_gap", "医疗", +1, 4, 0),       # 防御性弱周期

    # —— 失业率（反向）——
    ("unemployment", "消费", -1, 9, 5),     # 收入下降
    ("unemployment", "金融", -1, 7, 10),    # 坏账上升，滞后

    # —— 风险溢价（risk-off 恐慌）——
    ("risk_premium", "科技", -1, 12, 0),    # risk-off 打成长
    ("risk_premium", "金融", -1, 10, 0),    # 信用收缩
    ("risk_premium", "公用事业", +1, 6, 0), # 避险买防御
    ("risk_premium", "医疗", +1, 5, 0),     # 防御
    ("risk_premium", "消费", +1, 4, 0),     # 必需消费防御

    # —— 油价（中东战争/供给冲击）——
    ("oil_price", "能源", +1, 12, 0),       # 直接受益
    ("oil_price", "材料", -1, 7, 3),        # 化工原料成本
    ("oil_price", "工业", -1, 6, 5),        # 能源成本
    ("oil_price", "公用事业", -1, 5, 3),    # 燃料成本
    ("oil_price", "消费", -1, 5, 5),        # 可支配收入挤出
    ("oil_price", "金融", -1, 3, 10),       # 通胀→加息→坏账，长链

    # —— 汇率（本币走强 = 出口竞争力下降）——
    ("fx_index", "科技", -1, 5, 5),         # 出口
    ("fx_index", "工业", -1, 6, 5),         # 出口
    ("fx_index", "材料", -1, 5, 5),         # 出口
)


# 宏观因子偏离均衡的换算。key = 因子名，返回该因子的"偏离均衡"值（基点）。
# 用 (当前值 - 均衡值) 表达，均衡值就是各潜变量的中性水平。
def deviation_of(state, factor: str) -> int:
    if factor == "policy_rate":
        return state.policy_rate_bps - state.neutral_rate_bps
    if factor == "inflation":
        return state.inflation_bps - state.target_inflation_bps
    if factor == "output_gap":
        return state.output_gap_bps
    if factor == "unemployment":
        return state.unemployment_bps - state.natural_unemployment_bps
    if factor == "risk_premium":
        return state.risk_premium_bps - 100
    if factor == "oil_price":
        return getattr(state, "oil_price_bps", 10_000) - 10_000
    if factor == "fx_index":
        return state.fx_index - 10_000
    if factor == "credit_growth":
        return state.credit_growth_bps - 600
    raise KeyError(f"未知宏观因子：{factor}")


# 事件 → 宏观因子 的第一跳（按事件 key 精确映射）。
# 每行：(事件 key, 宏观因子, 方向)。
# 方向语义：effect_bps 乘这个方向加到宏观因子。
#   effect_bps 的语义是"对市场的影响"（负 = 坏消息）。对于"因子涨 = 坏消息"的因子
#   （油价、风险溢价、通胀、失业率），方向为 -1（反转：坏消息推高因子）；
#   对于"因子涨 = 好消息"的因子（产出缺口），方向为 +1（坏消息压低因子）。
# 这是"中东战争→油价涨、供给冲击→通胀涨、加息→利率涨"的因果第一跳，
# 之后的宏观→行业→公司 全部走 SECTOR_EXPOSURE 的滞后矩阵，保证单向、不重复计数。
EVENT_MACRO_MAP = (
    # —— 能源供给冲击 / 战争 → 油价涨（坏消息反转）——
    ("oil_supply_cut", "oil_price", -1),
    ("energy_crisis", "oil_price", -1),
    ("energy_embargo", "oil_price", -1),
    ("major_war_risk", "oil_price", -1),
    # —— 战争 / 金融动荡 → 风险溢价涨（坏消息反转）——
    ("major_war_risk", "risk_premium", -1),
    ("global_financial_crisis", "risk_premium", -1),
    ("bank_failure", "risk_premium", -1),
    ("credit_downgrade", "risk_premium", -1),
    ("sovereign_default", "risk_premium", -1),
    # —— 供给冲击 / 数据意外 → 通胀涨（成本推动，坏消息反转）——
    ("commodity_spike", "inflation", -1),
    ("inflation_surprise", "inflation", -1),
    # —— 货币政策 → 利率（rate_move 的 effect_bps 已含方向：加息正、降息负）——
    ("rate_move", "policy_rate", +1),
    ("global_rate_shock", "policy_rate", -1),   # 同步收紧 → 利率涨（坏消息反转）
    # —— 财政 / 需求 / 疫情 → 产出缺口（坏消息压低缺口，正向）——
    ("fiscal_stimulus", "output_gap", +1),
    ("world_recession", "output_gap", +1),
    ("pandemic_alert", "output_gap", +1),
    ("epidemic_wave", "output_gap", +1),
    ("supply_chain_rebuild", "output_gap", +1),
    # —— 贸易 / 汇率 / 失业 ——
    ("trade_dispute", "fx_index", -1),        # 贸易战 → 本币承压（坏消息反转）
    ("currency_peg_break", "fx_index", -1),   # 锚失守 → 本币贬值（坏消息反转）
    ("unemployment_jump", "unemployment", -1), # 失业恶化 → 失业率涨（坏消息反转）

    # —— 利好事件 → 宏观（2026-12-10 补充，方向语义同坏消息：effect 正=好消息）——
    # 好消息压"因子涨=坏消息"的因子（油价/风险溢价/通胀/利率），推"因子涨=好消息"的因子（产出缺口）。
    ("peace_deal", "oil_price", -1),          # 和平 → 油价跌（好消息压油价）
    ("peace_deal", "risk_premium", -1),       # 和平 → 风险溢价跌
    ("trade_deal", "fx_index", +1),           # 贸易协定 → 本币走强（好消息推汇率）
    ("global_recovery", "output_gap", +1),    # 全球复苏 → 产出缺口涨
    ("tax_cut", "output_gap", +1),            # 减税 → 产出缺口涨
    ("industry_support", "output_gap", +1),   # 产业扶持 → 产出缺口涨
    ("fiscal_stimulus", "output_gap", +1),    # 财政刺激 → 产出缺口涨（已有，保留）
    ("cpi_cool", "inflation", -1),            # 通胀降温 → 通胀跌（好消息压通胀）
    ("rate_cut_cycle", "policy_rate", -1),    # 降息 → 利率跌（好消息压利率）
    ("global_easing", "policy_rate", -1),     # 全球宽松 → 利率跌
    ("commodity_crash", "oil_price", -1),     # 大宗暴跌 → 油价跌
    ("raw_material_drop", "inflation", -1),   # 原料降价 → 通胀跌
    ("tech_revolution", "output_gap", +1),    # 技术革命 → 产出缺口涨
    ("energy_breakthrough", "oil_price", -1), # 能源革命 → 油价跌（替代能源）
    ("gdp_beat", "output_gap", +1),           # GDP超预期 → 产出缺口涨
)


def macro_shocks_for(event_key: str) -> tuple[tuple[str, int], ...]:
    """返回某事件 key 对应的 (宏观因子, 方向) 列表。多数事件不映射宏观（返回空）。"""
    return tuple((factor, sign) for key, factor, sign in EVENT_MACRO_MAP if key == event_key)


class MacroTransmission:
    """宏观→行业 的滞后传导引擎。

    维护每个宏观因子最近 N 天的偏离历史，按 SECTOR_EXPOSURE 里的滞后天数
    取"lag 天前"的偏离值来算行业漂移，让利率对实体经济的影响延迟 1 个月、
    对金融市场的影响即时，体现"有快有慢"。
    """

    MAX_HISTORY = 40  # 最长滞后 25 天，留余量

    def __init__(self) -> None:
        # 因子名 -> 列表，索引 0 是最近一天，索引 lag 是 lag 天前
        self.history: dict[str, list[int]] = {}

    def record(self, state, day_index: int) -> None:
        """每天收盘后记录当天各因子的偏离值（滚动保留最近 MAX_HISTORY 天）。"""
        for factor in self._factors():
            dev = deviation_of(state, factor)
            hist = self.history.setdefault(factor, [])
            hist.insert(0, dev)
            if len(hist) > self.MAX_HISTORY:
                hist.pop()

    def sector_drift(self, state, sector: str, day_index: int) -> int:
        """行业当日漂移 = 各因子在"滞后天数"前偏离值的加权和。

        滞后实现：取 history[lag_days] 的值（lag_days 天前），而不是当天值。
        历史不足时用当天值兜底（首日没有历史）。
        """
        drift = 0
        for factor, sec, sign, strength, lag in SECTOR_EXPOSURE:
            if sec != sector:
                continue
            hist = self.history.get(factor, [])
            if not hist:
                # 首日无历史，用当天偏离
                dev = deviation_of(state, factor)
            elif lag < len(hist):
                dev = hist[lag]
            else:
                dev = hist[-1]  # 历史不够长，用最旧的一条
            drift += sign * strength * dev // 100
        return drift

    @staticmethod
    def _factors() -> tuple[str, ...]:
        return tuple(dict.fromkeys(e[0] for e in SECTOR_EXPOSURE))
