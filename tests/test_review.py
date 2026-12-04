from gfms.core.review import PlayerTrade, review


def test_review_flags_chasing_buys() -> None:
    closes = [10_000] * 10 + [11_000]
    trades = [PlayerTrade(10, "buy", 11_000, 100)]
    result = review(trades, closes)
    assert result["chase_buys"] == 1
    assert any("追涨" in flag for flag in result["flags"])


def test_review_flags_panic_selling() -> None:
    closes = [10_000] * 10 + [9_000]
    trades = [PlayerTrade(10, "sell", 9_000, 100)]
    result = review(trades, closes)
    assert result["panic_sells"] == 1


def test_review_flags_overtrading() -> None:
    closes = [10_000] * 20
    trades = [PlayerTrade(i, "buy", 10_000, 100) for i in range(15)]
    result = review(trades, closes)
    assert any("过度交易" in flag for flag in result["flags"])


def test_empty_trades_is_handled() -> None:
    result = review([], [10_000])
    assert result["trades"] == 0
    assert result["flags"] == []


def test_review_flags_disposition_and_concentration() -> None:
    closes = [10_000] * 20
    trades = [
        PlayerTrade(0, "buy", 10_000, 100),
        PlayerTrade(1, "sell", 10_500, 100),
        PlayerTrade(2, "buy", 10_000, 100),
        PlayerTrade(3, "sell", 10_600, 100),
        PlayerTrade(4, "buy", 10_000, 100),
        PlayerTrade(5, "sell", 9_500, 100),
    ]
    result = review(trades, closes, capital=1_000_000)
    assert any("卖出盈利单" in flag for flag in result["flags"])
    assert any("仓位偏集中" in flag for flag in result["flags"])
