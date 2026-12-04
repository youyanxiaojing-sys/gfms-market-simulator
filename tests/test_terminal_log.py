from gfms.core.store import Store
from gfms.server.app import Terminal


def test_idempotent_order_and_input_log(tmp_path) -> None:
    store = Store(tmp_path / "t.db")
    terminal = Terminal(store=store)
    payload = {"market": "CN", "stock": "AAA", "side": "buy", "qty": 100, "price": 10_000,
               "idempotency_key": "client-1"}
    first = terminal.place(payload)
    second = terminal.place(payload)
    assert first == second
    orders = [row for row in store.commands(1) if row[2] == "order"]
    assert len(orders) == 1
    terminal.step()
    day, payload_bytes, _sha = store.load_snapshot(1)
    assert day == 1 and payload_bytes
    store.close()
