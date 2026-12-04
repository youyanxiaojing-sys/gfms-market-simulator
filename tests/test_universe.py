from gfms.content.universe import INDUSTRIES, INDUSTRY_OF, MARKETS, company_count


def test_universe_matches_taskbook_defaults() -> None:
    """任务书 5.4：六到十个行业、三十家公司、每个市场六到九家。"""
    assert len(INDUSTRIES) == 8
    assert company_count() == 30
    for market, stocks in MARKETS.items():
        assert 6 <= len(stocks) <= 9, market
    assert set(INDUSTRY_OF) == {stock for stocks in MARKETS.values() for stock in stocks}
    assert set(INDUSTRY_OF.values()) == set(INDUSTRIES)


def test_terminal_runs_four_markets_thirty_companies_without_violation() -> None:
    """三十家公司同跑三十天：账本守恒、无异常、行业指数可用。"""
    from gfms.server.app import Terminal

    terminal = Terminal(seed=20_261_202)
    assert len(terminal.multi.keys()) == 30
    for _ in range(30):
        terminal.multi.run_day(terminal.days[terminal.cursor])
        terminal.cursor += 1
    for market in terminal.markets.values():
        market.ledger.assert_invariants()
    for market_key in MARKETS:
        market = terminal.markets[market_key]
        for industry in INDUSTRIES:
            members = market.industry_members(industry)
            assert all(member in MARKETS[market_key] for member in members)
        assert market.industry_index(INDUSTRIES[0])
