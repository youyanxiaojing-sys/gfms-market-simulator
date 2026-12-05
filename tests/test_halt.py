from gfms.server.app import Terminal
from gfms.core.matching import Side


def test_admin_halt_blocks_player_orders() -> None:
    terminal = Terminal(seed=20_261_202)
    result = terminal.admin_time({"action": "halt"})
    assert result["ok"] is True
    placed = terminal.place({"side": "buy", "stock": "AAA", "price": 10_000, "qty": 100})
    assert placed["ok"] is False
    terminal.admin_time({"action": "resume_trading"})
    resumed = terminal.place({"side": "buy", "stock": "AAA", "price": 10_000, "qty": 100})
    assert resumed["ok"] is True
