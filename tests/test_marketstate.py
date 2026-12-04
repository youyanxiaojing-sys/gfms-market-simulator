from gfms.core.marketstate import classify


def test_uptrend_and_downtrend_labels() -> None:
    up = classify([10_000 + i * 100 for i in range(25)], book_depth=5_000)
    assert up["trend"] == "上涨"
    down = classify([10_000 - i * 100 for i in range(25)], book_depth=5_000)
    assert down["trend"] == "下跌"
    assert "深度回撤" in down["labels"]


def test_thin_book_is_flagged() -> None:
    result = classify([10_000] * 25, book_depth=500)
    assert "流动性偏薄" in result["labels"]


def test_short_series_is_unknown() -> None:
    assert classify([10_000, 10_100])["trend"] == "未知"
