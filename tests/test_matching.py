from gfms.core.matching import (
    Accepted,
    Cancelled,
    OrderBook,
    OrderRequest,
    RejectReason,
    Rejected,
    Side,
    Trade,
)


def limit(client_id: str, account: str, side: Side, qty: int, price: int) -> OrderRequest:
    return OrderRequest(client_id, account, side, qty, price, None)


def market(client_id: str, account: str, side: Side, qty: int, protection: int) -> OrderRequest:
    return OrderRequest(client_id, account, side, qty, None, protection)


def test_price_priority_beats_time_priority() -> None:
    book = OrderBook()
    book.submit(limit("s1", "a", Side.SELL, 100, 10_100), ts=1)
    book.submit(limit("s2", "b", Side.SELL, 100, 10_000), ts=2)
    events = book.submit(limit("b1", "c", Side.BUY, 100, 10_100), ts=3)
    trades = [e for e in events if isinstance(e, Trade)]
    assert len(trades) == 1
    assert trades[0].seller == "b"
    assert trades[0].price == 10_000


def test_time_priority_within_price_level() -> None:
    book = OrderBook()
    book.submit(limit("s1", "first", Side.SELL, 100, 10_000), ts=1)
    book.submit(limit("s2", "second", Side.SELL, 100, 10_000), ts=2)
    events = book.submit(limit("b1", "buyer", Side.BUY, 150, 10_000), ts=3)
    trades = [e for e in events if isinstance(e, Trade)]
    assert trades[0].seller == "first"
    assert trades[0].qty == 100
    assert trades[1].seller == "second"
    assert trades[1].qty == 50


def test_partial_fill_leaves_remainder_resting() -> None:
    book = OrderBook()
    book.submit(limit("s1", "a", Side.SELL, 50, 10_000), ts=1)
    events = book.submit(limit("b1", "b", Side.BUY, 200, 10_000), ts=2)
    assert sum(e.qty for e in events if isinstance(e, Trade)) == 50
    resting = book.open_orders()
    assert len(resting) == 1
    assert resting[0].qty == 150


def test_market_order_respects_protection_and_cancels_remainder() -> None:
    book = OrderBook()
    book.submit(limit("s1", "a", Side.SELL, 100, 10_020), ts=1)
    events = book.submit(market("m1", "b", Side.BUY, 300, protection=10_020), ts=2)
    trades = [e for e in events if isinstance(e, Trade)]
    cancels = [e for e in events if isinstance(e, Cancelled)]
    assert sum(t.qty for t in trades) == 100
    assert len(cancels) == 1 and cancels[0].reason == "market_remainder"
    assert cancels[0].remaining_qty == 200


def test_market_order_not_crossing_is_cancelled() -> None:
    book = OrderBook()
    book.submit(limit("s1", "a", Side.SELL, 100, 10_500), ts=1)
    events = book.submit(market("m1", "b", Side.BUY, 100, protection=10_000), ts=2)
    assert not [e for e in events if isinstance(e, Trade)]
    assert [e.reason for e in events if isinstance(e, Cancelled)] == ["market_remainder"]


def test_cancel_unknown_order_rejected() -> None:
    book = OrderBook()
    events = book.cancel(999, ts=1)
    assert isinstance(events[0], Rejected)
    assert events[0].reason == RejectReason.UNKNOWN_ORDER


def test_duplicate_client_order_id_rejected() -> None:
    book = OrderBook()
    book.submit(limit("x", "a", Side.BUY, 100, 9_900), ts=1)
    events = book.submit(limit("x", "a", Side.BUY, 100, 9_900), ts=2)
    assert isinstance(events[0], Rejected)
    assert events[0].reason == RejectReason.DUPLICATE_CLIENT_ID


def test_self_trade_prevention_cancels_maker() -> None:
    book = OrderBook()
    book.submit(limit("s1", "same", Side.SELL, 100, 10_000), ts=1)
    events = book.submit(limit("b1", "same", Side.BUY, 100, 10_000), ts=2)
    assert not [e for e in events if isinstance(e, Trade)]
    cancels = [e for e in events if isinstance(e, Cancelled)]
    assert len(cancels) == 1 and cancels[0].reason == "self_trade"
    # 挂单方被撤销，吃单方转为挂单，不会与自己成交。
    resting = book.open_orders()
    assert len(resting) == 1 and resting[0].side is Side.BUY and resting[0].qty == 100


def test_book_never_crosses() -> None:
    book = OrderBook()
    book.submit(limit("b1", "a", Side.BUY, 100, 10_000), ts=1)
    book.submit(limit("s1", "b", Side.SELL, 100, 10_001), ts=2)
    book.check_invariants()
    assert book.best_bid() == 10_000
    assert book.best_ask() == 10_001


def test_invalid_inputs_rejected() -> None:
    book = OrderBook()
    assert isinstance(book.submit(limit("z", "a", Side.BUY, 0, 10_000), ts=1)[0], Rejected)
    assert isinstance(book.submit(limit("y", "a", Side.BUY, 100, -1), ts=1)[0], Rejected)
    assert isinstance(book.submit(market("w", "a", Side.BUY, 100, 0), ts=1)[0], Rejected)


def test_crossing_order_fully_matches_and_leaves_clean_book() -> None:
    book = OrderBook()
    book.submit(limit("b1", "a", Side.BUY, 100, 10_000), ts=1)
    events = book.submit(limit("s1", "b", Side.SELL, 100, 10_000), ts=2)
    assert len([e for e in events if isinstance(e, Trade)]) == 1
    assert not book.open_orders()
    book.check_invariants()


def test_ioc_cancels_unfilled_remainder() -> None:
    book = OrderBook()
    book.submit(limit("s1", "a", Side.SELL, 100, 10_000), ts=1)
    events = book.submit(OrderRequest("i1", "b", Side.BUY, 300, 10_000, None, "ioc"), ts=2)
    assert sum(e.qty for e in events if isinstance(e, Trade)) == 100
    assert any(isinstance(e, Cancelled) and e.remaining_qty == 200 for e in events)
    assert not book.open_orders()


def test_fok_rejected_when_liquidity_insufficient() -> None:
    book = OrderBook()
    book.submit(limit("s1", "a", Side.SELL, 100, 10_000), ts=1)
    events = book.submit(OrderRequest("f1", "b", Side.BUY, 300, 10_000, None, "fok"), ts=2)
    assert isinstance(events[0], Rejected)
    assert events[0].reason is RejectReason.INSUFFICIENT_LIQUIDITY
    assert book.open_orders()[0].qty == 100


def test_fok_fills_completely_when_liquidity_sufficient() -> None:
    book = OrderBook()
    book.submit(limit("s1", "a", Side.SELL, 100, 10_000), ts=1)
    book.submit(limit("s2", "a", Side.SELL, 200, 10_000), ts=2)
    events = book.submit(OrderRequest("f2", "b", Side.BUY, 300, 10_000, None, "fok"), ts=3)
    assert sum(e.qty for e in events if isinstance(e, Trade)) == 300
    assert not book.open_orders()


def test_stop_order_triggers_after_price_crosses() -> None:
    book = OrderBook()
    book.submit(OrderRequest("stop1", "s", Side.SELL, 100, 9_800, None, "stop"), ts=1)
    assert book.stop_count() == 1
    book.submit(limit("b1", "b", Side.BUY, 100, 9_800), ts=2)  # 挂买，尚未成交
    assert book.stop_count() == 1, "价格还没跌破止损价"
    book.submit(limit("s1", "c", Side.SELL, 100, 9_800), ts=3)  # 成交价 9800，触发止损
    assert book.stop_count() == 0


def test_call_auction_picks_max_volume_price() -> None:
    book = OrderBook()
    book.begin_auction()
    book.submit(limit("b1", "a", Side.BUY, 200, 10_500), ts=1)
    book.submit(limit("s1", "b", Side.SELL, 100, 10_300), ts=2)
    book.submit(limit("s2", "c", Side.SELL, 100, 10_400), ts=3)
    events = book.uncross(reference_price=10_400, ts=4)
    trades = [e for e in events if isinstance(e, Trade)]
    assert trades and all(t.price == 10_400 for t in trades)
    assert sum(t.qty for t in trades) == 200
    assert not book.open_orders()


def test_auction_cancels_when_no_cross() -> None:
    book = OrderBook()
    book.begin_auction()
    book.submit(limit("b1", "a", Side.BUY, 100, 9_900), ts=1)
    book.submit(limit("s1", "b", Side.SELL, 100, 10_100), ts=2)
    events = book.uncross(reference_price=10_000, ts=3)
    assert not [e for e in events if isinstance(e, Trade)]
    assert len([e for e in events if isinstance(e, Cancelled)]) == 2
