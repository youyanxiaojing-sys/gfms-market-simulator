from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NETWORK_TOKENS = ("import socket", "import requests", "import urllib", "http.client", "aiohttp")


def test_core_and_lab_have_no_network_imports() -> None:
    offenders = []
    for path in (ROOT / "src" / "gfms").rglob("*.py"):
        if "server" in path.parts:
            continue  # 接口层可以绑定本机回环，不属于内核
        text = path.read_text(encoding="utf-8")
        for token in NETWORK_TOKENS:
            if token in text:
                offenders.append(f"{path.name}: {token}")
    assert offenders == [], offenders


def test_world_run_never_opens_a_socket(monkeypatch) -> None:
    """A17 的运行期检查：跑完整世界时任何网络调用都必须立刻炸出来。"""
    import socket
    from datetime import date
    from gfms.core import ruleset as rs
    from gfms.core.calendar import TradingCalendar
    from gfms.lab.market import MarketWorld

    def forbidden(*args, **kwargs):
        raise AssertionError("运行期出现了网络访问")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(97, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                        agent_count=4, extra_lev=0, extra_alloc=0)
    world.run_days(5)
    assert world.currency_total() == 0
