import os

import pytest

from gfms.core.matching import OrderBook
from gfms.core.reference_matching import NaiveOrderBook
from streams import run_stream

DEFAULT_OPS = int(os.environ.get("GFMS_DIFF_OPS", "200000"))


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_differential_against_naive_reference(seed: int) -> None:
    fast = OrderBook()
    naive = NaiveOrderBook()
    fast_events = run_stream(fast, seed, DEFAULT_OPS)
    naive_events = run_stream(naive, seed, DEFAULT_OPS)
    assert fast_events == naive_events


def test_priority_and_conservation_properties() -> None:
    book = OrderBook()
    events = run_stream(book, seed=7, n=5_000)
    trades = [e for e in events if e[0] == "Trade"]
    assert trades, "命令流应当产生成交"
    for trade in trades:
        _, trade_id, maker_id, taker_id, buyer, seller, price, qty, ts = trade
        assert price > 0 and qty > 0
        assert buyer != seller
    book.check_invariants()
    best_bid, best_ask = book.best_bid(), book.best_ask()
    if best_bid is not None and best_ask is not None:
        assert best_bid < best_ask


@pytest.mark.nightly
def test_differential_one_million_commands() -> None:
    fast = OrderBook()
    naive = NaiveOrderBook()
    fast_events = run_stream(fast, seed=42, n=1_000_000)
    naive_events = run_stream(naive, seed=42, n=1_000_000)
    assert fast_events == naive_events
    assert sum(1 for e in fast_events if e[0] == "Trade") > 0
