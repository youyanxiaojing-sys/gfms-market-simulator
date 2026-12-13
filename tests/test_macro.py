from gfms.core.macro import MacroBook, MacroState


def test_taylor_rule_moves_rate_toward_target_in_small_steps() -> None:
    state = MacroState(inflation_bps=800, output_gap_bps=200, policy_rate_bps=200)
    before = state.policy_rate_bps
    state.step(shock_bps=0)
    assert 0 < state.policy_rate_bps - before <= 25


def test_rate_is_bounded() -> None:
    state = MacroState()
    for _ in range(500):
        state.step(shock_bps=500)
    assert state.policy_rate_bps <= 1_500
    assert state.inflation_bps <= 1_500


def test_publication_lag_hides_future_values() -> None:
    book = MacroBook()
    record = book.publish("cpi", day_index=0, noise=5)
    assert record[0] == 1  # 公布日 = 第 1 天
    assert book.visible("cpi", 0) is None
    assert book.visible("cpi", 1) == record[1]


def test_revision_appends_without_overwriting() -> None:
    book = MacroBook()
    first = book.publish("gdp", 0, 10)
    second = book.revise("gdp", 5, -20)
    history = book.versions["gdp"]
    assert len(history) == 2
    assert history[0] == first
    assert second[2] == 2
    assert book.visible("gdp", 6) == second[1]
    assert book.visible("gdp", 0) is None


def test_latent_and_published_are_separate() -> None:
    book = MacroBook()
    book.state.inflation_bps = 350
    published = book.publish("cpi", 0, 40)
    assert book.state.inflation_bps == 350
    assert published[1] == 390


def test_world_publishes_indicators_with_lag() -> None:
    from datetime import date

    from gfms.core import ruleset as rs
    from gfms.core.calendar import TradingCalendar
    from gfms.lab.market import MarketWorld

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(
        61, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=2, agent_kinds=("noise", "noise"), extra_lev=0, extra_alloc=0,
    )
    world.run_days(25)
    assert world.macro.versions.get("cpi")
    assert any("公布" in item.text for item in world.news)


def test_policy_rate_drifts_fundamentals() -> None:
    from datetime import date

    from gfms.core import ruleset as rs
    from gfms.core.calendar import TradingCalendar
    from gfms.lab.stockmarket import StockMarket
    from gfms.content.universe import MARKETS, MARKET_META, industries_for, float_ratios_for
    from gfms.content.holidays import HOLIDAYS_2026

    mk = "CN"
    meta = MARKET_META[mk]
    ruleset = getattr(rs, mk)

    def run(rate: int, days: int = 10):
        cal = TradingCalendar(meta["timezone"], ruleset.sessions,
                              HOLIDAYS_2026[meta["holidays"]], frozenset({2026}), infer_uncovered=True)
        sm = StockMarket(71, ruleset=ruleset, calendar=cal, start_date=date(2026, 3, 2),
                         stocks=MARKETS[mk], agent_count=8, exclude_from_auto=("player",),
                         opening_auction=True, industries=industries_for(mk),
                         float_ratios=float_ratios_for(mk), crowd_size=2000,
                         crowd_activation_bps=1500, cash_per_agent=2_000_000_000)
        sm.macro.state.policy_rate_bps = rate
        for i in range(days):
            sm.run_day(sm.worlds["AAA"].trading_dates(i + 1)[-1])
        def avg(stock):
            world = sm.worlds[stock]
            vals = [a.fundamental for a in world.agents()
                    if a.key not in ("player",) and not a.key.startswith("crowd")]
            return sum(vals) // len(vals)
        return avg("AAA"), avg("BBB")  # 科技、金融

    tech_high, fin_high = run(900)
    tech_low, fin_low = run(100)
    # 高利率下科技相对金融更弱（科技跌更多、金融受益），低利率反之。
    # 用"科技-金融"相对差消除大盘/商业周期的共同噪声。
    assert (tech_high - fin_high) < (tech_low - fin_low)
