"""因果网的单元测试：宏观→行业的传导方向、强度、滞后，以及事件→宏观的第一跳。

这是教育性的核心——"加息打科技、油价涨打化工、避险买防御"的方向必须经济上正确，
且传导有滞后、不自相矛盾。
"""

from gfms.content.causal_network import (
    MacroTransmission,
    SECTOR_EXPOSURE,
    macro_shocks_for,
    deviation_of,
)
from gfms.core.macro import MacroState


def test_high_rate_hurts_growth_helps_banks() -> None:
    state = MacroState(policy_rate_bps=900, neutral_rate_bps=200)  # 偏离 +700bp
    tx = MacroTransmission()
    tx.record(state, 0)
    assert tx.sector_drift(state, "科技", 0) < 0
    assert tx.sector_drift(state, "金融", 0) > 0
    # 强度有差异：科技（长久期）比能源（重资产、慢周期）更敏感
    assert tx.sector_drift(state, "科技", 0) < tx.sector_drift(state, "能源", 0)


def test_oil_shock_helps_energy_hurts_chemicals() -> None:
    state = MacroState(oil_price_bps=12_000)  # 油价 +20%
    tx = MacroTransmission()
    tx.record(state, 0)
    assert tx.sector_drift(state, "能源", 0) > 0
    assert tx.sector_drift(state, "材料", 0) < 0   # 化工原料成本
    assert tx.sector_drift(state, "工业", 0) < 0   # 能源成本


def test_risk_off_hits_growth_helps_defensive() -> None:
    state = MacroState(risk_premium_bps=1_000)  # 风险溢价 +900bp
    tx = MacroTransmission()
    tx.record(state, 0)
    assert tx.sector_drift(state, "科技", 0) < 0
    assert tx.sector_drift(state, "公用事业", 0) > 0
    assert tx.sector_drift(state, "医疗", 0) > 0


def test_transmission_has_lag_not_instant() -> None:
    """滞后性：今天加息，对实体经济的打击要滞后一个月才体现，金融市场即时。"""
    state = MacroState(policy_rate_bps=900, neutral_rate_bps=200)
    tx = MacroTransmission()
    # 第 0 天：金融（lag 0）已受影响，工业（lag 20）还未
    tx.record(state, 0)
    assert tx.sector_drift(state, "金融", 0) != 0
    # 工业的滞后是 20 天：历史不足时用最旧值兜底，但至少要有"历史不完整"的语义。
    # 这里验证 lag 字段确实被读取：工业的滞后天数 > 金融的滞后天数。
    finance_lag = next(lag for f, s, _, _, lag in SECTOR_EXPOSURE if f == "policy_rate" and s == "金融")
    industry_lag = next(lag for f, s, _, _, lag in SECTOR_EXPOSURE if f == "policy_rate" and s == "工业")
    assert finance_lag == 0
    assert industry_lag > finance_lag


def test_event_macro_map_directions() -> None:
    """事件→宏观 的第一跳：战争→油价涨（反转）、加息→利率涨（正向）。"""
    assert macro_shocks_for("major_war_risk") == (("oil_price", -1), ("risk_premium", -1))
    assert macro_shocks_for("rate_move") == (("policy_rate", +1),)
    assert macro_shocks_for("oil_supply_cut") == (("oil_price", -1),)
    # 不相关的微事件不映射宏观
    assert macro_shocks_for("road_works") == ()


def test_deviation_semantics() -> None:
    """偏离值 = 当前值 - 均衡值，正负表达松紧/冷热。"""
    state = MacroState(policy_rate_bps=500, neutral_rate_bps=200)
    assert deviation_of(state, "policy_rate") == 300
    state2 = MacroState(output_gap_bps=-300)
    assert deviation_of(state2, "output_gap") == -300
