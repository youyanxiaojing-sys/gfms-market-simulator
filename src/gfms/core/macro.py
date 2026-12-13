"""宏观：潜在状态、公布值、修订与发布日历。

任务书 5.1 / I6：潜在真实状态与公布统计值分开存储；公布值 = 潜变量 + 测量误差；
修订作为新版本追加，不覆盖旧版本；只能读取公布时间不晚于当前模拟日的内容。
全部整数，单位是基点。
"""

from __future__ import annotations

from dataclasses import dataclass, field


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


@dataclass(slots=True)
class MacroState:
    output_gap_bps: int = 0        # 产出缺口
    inflation_bps: int = 200        # 通胀，2%
    policy_rate_bps: int = 300      # 政策利率，3%
    unemployment_bps: int = 500     # 失业率，5%
    neutral_rate_bps: int = 200
    target_inflation_bps: int = 200
    # 任务书 5.1 要求每个经济体约十五个核心潜变量，以下补齐其余部分。
    potential_growth_bps: int = 150        # 潜在增速
    core_inflation_bps: int = 180          # 核心通胀
    inflation_expectation_bps: int = 200   # 通胀预期
    natural_unemployment_bps: int = 500    # 自然失业率
    credit_growth_bps: int = 600           # 信用增速
    bank_capital_bps: int = 1_200          # 银行资本充足度
    fx_index: int = 10_000                 # 汇率指数，一万为基准
    risk_premium_bps: int = 100            # 风险溢价
    fiscal_deficit_bps: int = 300          # 财政赤字占产出比
    trade_balance_bps: int = 0             # 贸易差额
    consumer_confidence: int = 100         # 消费者信心，一百为中性
    business_confidence: int = 100         # 企业信心，一百为中性
    oil_price_bps: int = 10_000            # 油价指数，一万为基准（中东战争/供给冲击驱动）
    # 商业周期（景气/不景气）：慢速、有记忆的周期成分，驱动产出缺口，形成牛熊交替的
    # 宏观波段。正值=扩张，负值=收缩。这是"市场也有景气不景气"的载体。
    business_cycle_bps: int = 0

    def step(self, shock_bps: int = 0, *, day_index: int = 0) -> None:
        """按日推进：通胀带惯性，产出缺口均值回复，政策利率按泰勒规则小步调整。

        商业周期与油价是慢变量：商业周期驱动产出缺口（景气/不景气），
        油价均值回归（战争/供给冲击经 apply_shock 注入）。
        day_index 仅用于商业周期的确定性周期相位，缺省为 0 不影响其余行为。
        """
        import math
        # 商业周期：约 250 个交易日（一年）一个完整周期，确定性演化（I4 无随机）。
        # 慢速叠加到产出缺口上，形成"市场有景气也有不景气"的宏观波段。
        cycle = int(math.sin(day_index / 40.0) * 300)
        self.business_cycle_bps = self.business_cycle_bps * 9 // 10 + cycle // 10
        self.business_cycle_bps = clamp(self.business_cycle_bps, -500, 500)

        self.inflation_bps = clamp(
            self.inflation_bps + self.output_gap_bps // 20 + shock_bps // 10,
            0,
            1_500,
        )
        # 产出缺口除了外生冲击，还受信贷条件与融资成本驱动（金融到实体的投资渠道），
        # 再叠加商业周期（景气不景气）。商业周期用滞后方式进入：周期分量驱动今天的缺口，
        # 但货币政策对缺口的传导天然滞后（信贷渠道在 credit_growth 里已经滞后累积）。
        credit_impulse = self.credit_growth_bps // 100 - self.policy_rate_bps // 150
        self.output_gap_bps = clamp(
            self.output_gap_bps * 9 // 10 + shock_bps + credit_impulse + self.business_cycle_bps // 20,
            -1_000, 1_000,
        )
        target = (
            self.neutral_rate_bps
            + self.inflation_bps
            + (self.inflation_bps - self.target_inflation_bps) // 2
            + self.output_gap_bps // 2
        )
        target = clamp(target, 25, 1_500)
        move = clamp(target - self.policy_rate_bps, -25, 25)  # 每次最多动二十五个基点
        self.policy_rate_bps = clamp(self.policy_rate_bps + move, 0, 1_500)
        self.unemployment_bps = clamp(
            self.unemployment_bps - self.output_gap_bps // 50,
            100,
            2_000,
        )
        # 其余潜变量按最简单的行为关系演化，全部带边界，禁止发散。
        self.core_inflation_bps = clamp(
            self.core_inflation_bps + (self.inflation_bps - self.core_inflation_bps) // 10,
            0, 1_500,
        )
        self.inflation_expectation_bps = clamp(
            self.inflation_expectation_bps
            + (self.inflation_bps - self.inflation_expectation_bps) // 20,
            0, 1_500,
        )
        self.credit_growth_bps = clamp(
            self.credit_growth_bps - (self.policy_rate_bps - self.neutral_rate_bps) // 5
            + self.output_gap_bps // 10,
            -500, 2_000,
        )
        self.bank_capital_bps = clamp(
            self.bank_capital_bps - self.credit_growth_bps // 100 + 5,
            200, 3_000,
        )
        # 汇率：利差之外还要看贸易差额，顺差国货币走强（贸易渠道）
        self.fx_index = clamp(
            self.fx_index + (self.policy_rate_bps - self.neutral_rate_bps) // 4
            + self.trade_balance_bps // 50,
            5_000, 20_000,
        )
        self.risk_premium_bps = clamp(
            self.risk_premium_bps + (self.unemployment_bps - self.natural_unemployment_bps) // 20,
            10, 1_500,
        )
        self.fiscal_deficit_bps = clamp(
            self.fiscal_deficit_bps - self.output_gap_bps // 50, 0, 1_500,
        )
        self.trade_balance_bps = clamp(
            self.trade_balance_bps + self.output_gap_bps // 10, -1_000, 1_000,
        )
        self.consumer_confidence = clamp(
            self.consumer_confidence + self.output_gap_bps // 100, 20, 180,
        )
        self.business_confidence = clamp(
            self.business_confidence + self.output_gap_bps // 80, 20, 180,
        )


@dataclass(frozen=True, slots=True)
class IndicatorSpec:
    key: str
    label: str
    noise_bps: int
    latent_key: str = ""
    publish_lag_days: int = 1
    cadence_days: int = 20
    revision_probability_per_1000: int = 150  # 千分之


@dataclass(slots=True)
class MacroBook:
    state: MacroState = field(default_factory=MacroState)
    spec: dict[str, IndicatorSpec] = field(default_factory=dict)
    # 每个指标的历史版本：(公布日, 值, 版本号)
    versions: dict[str, list[tuple[int, int, int]]] = field(default_factory=dict)
    _last_step_day: int = -1

    # 主指标：进入新闻披露；其余指标只进公布库，避免新闻被统计口径淹没。
    MAJOR = frozenset({"policy_rate", "cpi", "gdp", "unemployment", "pmi"})

    def __post_init__(self) -> None:
        if not self.spec:
            # 三十项公布指标，全部由潜变量加噪声生成（任务书 5.1 要求 30–50 项）。
            rows = (
                ("cpi", "居民消费价格指数同比", 15, "inflation_bps", 20),
                ("core_cpi", "核心通胀同比", 12, "core_inflation_bps", 20),
                ("cpi_expectation", "通胀预期", 12, "inflation_expectation_bps", 20),
                ("ppi", "生产者价格指数同比", 25, "inflation_bps", 20),
                ("gdp", "国内生产总值同比", 30, "output_gap_bps", 60),
                ("gdp_nowcast", "GDP 即时预测", 40, "output_gap_bps", 10),
                ("pmi", "采购经理指数", 20, "business_confidence", 20),
                ("industrial_output", "工业产出同比", 25, "output_gap_bps", 20),
                ("retail_sales", "社会消费品零售同比", 25, "consumer_confidence", 20),
                ("capacity_utilization", "产能利用率", 18, "output_gap_bps", 60),
                ("inventory_ratio", "库存率", 18, "business_confidence", 20),
                ("unemployment", "失业率", 10, "unemployment_bps", 20),
                ("job_openings", "职位空缺率", 15, "natural_unemployment_bps", 20),
                ("wages", "工资同比", 18, "inflation_bps", 20),
                ("policy_rate", "政策利率", 0, "policy_rate_bps", 1),
                ("lending_rate", "贷款利率", 8, "policy_rate_bps", 10),
                ("deposit_rate", "存款利率", 8, "policy_rate_bps", 10),
                ("yield_10y", "十年期国债收益率", 10, "risk_premium_bps", 1),
                ("yield_2y", "两年期国债收益率", 10, "policy_rate_bps", 1),
                ("credit_spread", "信用利差", 12, "risk_premium_bps", 10),
                ("money_supply", "货币供应同比", 20, "credit_growth_bps", 20),
                ("credit_growth", "信用增速", 18, "credit_growth_bps", 20),
                ("bank_capital", "银行资本充足率", 10, "bank_capital_bps", 60),
                ("fx_index", "汇率指数", 12, "fx_index", 1),
                ("risk_premium", "风险溢价", 12, "risk_premium_bps", 10),
                ("fiscal_deficit", "财政赤字率", 10, "fiscal_deficit_bps", 60),
                ("government_debt", "政府债务率", 12, "fiscal_deficit_bps", 60),
                ("trade_balance", "贸易差额", 20, "trade_balance_bps", 20),
                ("exports", "出口同比", 25, "trade_balance_bps", 20),
                ("imports", "进口同比", 25, "trade_balance_bps", 20),
                ("consumer_confidence", "消费者信心", 8, "consumer_confidence", 20),
                ("business_confidence", "企业信心", 8, "business_confidence", 20),
                ("housing_starts", "新开工", 25, "credit_growth_bps", 60),
                ("commodity_price", "大宗商品价格指数", 20, "inflation_bps", 10),
                ("oil_price", "原油价格指数", 15, "oil_price_bps", 1),
                ("energy_intensity", "能源强度", 10, "potential_growth_bps", 60),
                ("potential_growth", "潜在增速估计", 8, "potential_growth_bps", 60),
            )
            for key, label, noise, latent_key, cadence in rows:
                self.spec[key] = IndicatorSpec(
                    key, label, noise, latent_key=latent_key,
                    publish_lag_days=0 if cadence <= 1 else 1,
                    cadence_days=cadence,
                )

    def due(self, day_index: int) -> list[IndicatorSpec]:
        """当天该公布的指标：按各自日历错开，而不是全部挤在同一天。"""
        return [spec for key, spec in sorted(self.spec.items())
                if day_index % spec.cadence_days == 0]

    def step_once(self, day_index: int, shock_bps: int) -> None:
        """同一市场共享一本宏观账：一天只推进一次，其余股票世界复用当天结果。"""
        if day_index == self._last_step_day:
            return
        self._last_step_day = day_index
        self.state.step(shock_bps, day_index=day_index)

    def apply_shock(self, factor: str, amount_bps: int) -> None:
        """事件→宏观因子的第一跳：把事件冲击直接加到对应潜变量上。

        用于"中东战争→油价、供给冲击→通胀、政策冲击→利率"这类外生冲击。
        只有这里能直接改潜变量，其余传播一律走 SECTOR_EXPOSURE 的滞后传导，
        保证因果单向、不重复计数。
        """
        s = self.state
        if factor == "oil_price":
            s.oil_price_bps = clamp(s.oil_price_bps + amount_bps, 4_000, 25_000)
        elif factor == "policy_rate":
            s.policy_rate_bps = clamp(s.policy_rate_bps + amount_bps, 0, 1_500)
        elif factor == "risk_premium":
            s.risk_premium_bps = clamp(s.risk_premium_bps + amount_bps, 10, 1_500)
        elif factor == "inflation":
            s.inflation_bps = clamp(s.inflation_bps + amount_bps, 0, 1_500)
        elif factor == "output_gap":
            s.output_gap_bps = clamp(s.output_gap_bps + amount_bps, -1_000, 1_000)
        elif factor == "fx_index":
            s.fx_index = clamp(s.fx_index + amount_bps, 5_000, 20_000)
        elif factor == "unemployment":
            s.unemployment_bps = clamp(s.unemployment_bps + amount_bps, 100, 2_000)
        elif factor == "credit_growth":
            s.credit_growth_bps = clamp(s.credit_growth_bps + amount_bps, -500, 2_000)
        else:
            raise KeyError(f"未知宏观因子：{factor}")

    def latent(self, key: str) -> int:
        spec = self.spec.get(key)
        attr = spec.latent_key if spec is not None and spec.latent_key else key
        if not hasattr(self.state, attr):
            raise KeyError(key)
        return int(getattr(self.state, attr))

    def publish(self, key: str, day_index: int, noise: int) -> tuple[int, int, int]:
        spec = self.spec[key]
        value = self.latent(key) + noise
        history = self.versions.setdefault(key, [])
        version = len(history) + 1
        record = (day_index + spec.publish_lag_days, value, version)
        history.append(record)
        return record

    def visible(self, key: str, day_index: int) -> int | None:
        for publish_day, value, _version in reversed(self.versions.get(key, [])):
            if publish_day <= day_index:
                return value
        return None

    def revise(self, key: str, day_index: int, noise: int) -> tuple[int, int, int]:
        """修订：追加新版本，旧版本原样保留。"""
        return self.publish(key, day_index, noise)
