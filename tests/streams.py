"""生成确定性的随机命令流，供撮合引擎性质测试与差分测试共用。"""

from __future__ import annotations

from dataclasses import astuple
from typing import Any

import numpy as np

from gfms.core.matching import Accepted, Cancelled, Event, OrderRequest, Side


def event_tuple(event: Event) -> tuple[Any, ...]:
    return (type(event).__name__,) + astuple(event)


def run_stream(book: Any, seed: int, n: int, *, price_lo: int = 9_900, price_hi: int = 10_100) -> list[tuple[Any, ...]]:
    gen = np.random.default_rng(seed)
    events: list[tuple[Any, ...]] = []
    known_order_ids: list[int] = []
    mid = (price_lo + price_hi) // 2

    for i in range(n):
        roll = int(gen.integers(0, 100))
        mid += int(gen.integers(-1, 2))
        mid = max(price_lo, min(price_hi, mid))
        if roll < 12 and known_order_ids:
            target = known_order_ids[int(gen.integers(0, len(known_order_ids)))]
            batch = book.cancel(target, i)
        else:
            side = Side.BUY if int(gen.integers(0, 2)) == 0 else Side.SELL
            qty = 100 * int(gen.integers(1, 6))
            account = f"a{int(gen.integers(0, 6))}"
            client_id = f"c{i}"
            if roll < 60:
                protection = mid + 30 if side is Side.BUY else mid - 30
                request = OrderRequest(client_id, account, side, qty, None, protection)
            elif roll < 90:
                price = mid + int(gen.integers(-3, 4))
                request = OrderRequest(client_id, account, side, qty, price, None)
            else:
                price = int(gen.integers(price_lo, price_hi + 1))
                request = OrderRequest(client_id, account, side, qty, price, None)
            batch = book.submit(request, i)

        for event in batch:
            events.append(event_tuple(event))
            if isinstance(event, Accepted):
                known_order_ids.append(event.order_id)
            elif isinstance(event, Cancelled) and event.order_id in known_order_ids:
                known_order_ids.remove(event.order_id)
        if len(known_order_ids) > 500:
            del known_order_ids[:250]
    return events
