"""现实对齐推演的正式测试：守住"有涨有跌、行业有差别、利率方向正确"这几条底线。"""
import sys
from datetime import date

sys.path.insert(0, r"C:\Users\YouXiuXiu\Desktop\GFMS模拟股市\app\src")

from gfms.content.reality import RealityProfile, _build_world, run_scenario


def make(industry: str = "科技", **kw) -> RealityProfile:
    base = dict(
        name="测试样本", code="REL001", industry=industry, market="CN",
        policy_rate_pct=3.10, inflation_pct=0.30, gdp_growth_pct=5.00,
        unemployment_pct=5.10, oil_price=72.0,
        price=25.00, eps=1.00, book_value_per_share=8.30,
        total_shares=2_000_000_000, revenue_growth_pct=15.0,
        days=25, seeds=6, agents=6, crowd=150,
    )
    base.update(kw)
    return RealityProfile(**base)


def test_world_stands_at_real_price() -> None:
    """世界要站在你填的真实价位上，而不是引擎默认的 100 元。"""
    profile = make(price=25.00)
    world = _build_world(profile, 900_000, date(2026, 3, 2))
    assert world.fundamental_anchor == 2500, "估值锚应对齐 25.00 元"
    assert world.book._last_price == 2500
    for agent in world.agents():
        assert agent.fundamental == 2500


def test_different_prices_work() -> None:
    """低价股和高价股都要能跑，不能因为价格不同就崩。"""
    for price in (3.50, 25.00, 380.00):
        profile = make(price=price)
        world = _build_world(profile, 900_000, date(2026, 3, 2))
        assert world.fundamental_anchor == int(round(price * 100))
        dates = world.trading_dates(5)
        for day in dates:
            world.run_day(day)
        assert world.book.last_price() is not None


def test_scenario_has_ups_and_downs() -> None:
    """推演结果必须有涨有跌，不能所有种子都朝一个方向。

    这是最有价值的一条：如果几十遍全是跌，那推演就是个摆设，
    用户拿到的不是"可能性"，是"模型坏了"。
    """
    result = run_scenario(make(days=25, seeds=10, crowd=200))
    assert result["ok"] is True
    returns = [row["return_pct"] for row in result["seeds"]]
    assert len(returns) == 10
    ups = sum(1 for r in returns if r > 0)
    assert 0 < ups < len(returns), f"应该既有涨也有跌，实际涨的只有 {ups}/{len(returns)} 个"


def test_industry_makes_a_difference() -> None:
    """利率明显偏离中性时，不同久期的行业必须跑出差别。

    为什么不用默认利率测：利率在 2% 中性附近时，久期本来就该没影响
    （贴现率没偏离，谁的现金流都值差不多的钱）。久期效应要在利率
    明显偏离时才显现——所以这里用 6% 的高利率环境来测。
    """
    tech = run_scenario(make("科技", policy_rate_pct=6.0, days=25, seeds=6))
    utility = run_scenario(make("公用事业", policy_rate_pct=6.0, days=25, seeds=6))
    assert tech["ok"] and utility["ok"]
    gap = abs(tech["summary"]["median_return_pct"] - utility["summary"]["median_return_pct"])
    assert gap > 1.0, f"高利率下科技和公用事业几乎一样（差 {gap:.2f}%），久期没起作用"
    # 方向也要对：久期长的科技股应该更惨
    assert tech["summary"]["median_return_pct"] <= utility["summary"]["median_return_pct"], \
        "高利率下久期 14 的科技股不该好过久期 8 的公用事业"


def test_high_rate_hurts_growth_stocks() -> None:
    """高利率环境对成长股更不利，这是最基础的经济学常识。"""
    low = run_scenario(make("科技", policy_rate_pct=2.0, days=25, seeds=6))
    high = run_scenario(make("科技", policy_rate_pct=6.0, days=25, seeds=6))
    assert low["ok"] and high["ok"]
    assert high["summary"]["median_return_pct"] <= low["summary"]["median_return_pct"], \
        "利率 6% 的表现不该好过 2%"


def test_summary_fields_are_sane() -> None:
    """结果字段不能自相矛盾。"""
    s = run_scenario(make(days=20, seeds=6))["summary"]
    assert s["worst_return_pct"] <= s["median_return_pct"] <= s["best_return_pct"]
    assert s["pessimistic_return_pct"] <= s["optimistic_return_pct"]
    assert 0 <= s["up_probability_pct"] <= 100
    assert s["median_drawdown_pct"] >= 0


def test_warnings_catch_bad_input() -> None:
    """填了不合理的数要能提醒出来，不能默默跑一个荒唐结果。"""
    assert RealityProfile(price=0).warnings()
    assert RealityProfile(total_shares=0).warnings()
    assert RealityProfile(industry="不存在的行业").warnings()
    assert RealityProfile(days=2).warnings()
    assert not RealityProfile().warnings(), "默认参数应该是干净的"


def test_profile_roundtrip() -> None:
    """配置存成字典再读回来，值不能丢。"""
    profile = make(name="某某股份", price=88.88)
    again = RealityProfile.from_dict(profile.to_dict())
    assert again.name == "某某股份"
    assert again.price == 88.88
    assert again.days == profile.days
