"""倒流回去再往前走，K 线必须和原来一模一样。

修修报的问题：「我时光倒流了没问题，我到了之后我再重新开始，那个 K 线图
那个柱状怎么就不一样的，变样了」。

根因：日线 K 线是拿 world.trades（内存成交流水）现场聚合出来的，而内存流水
在存档里会被裁到 300 条（为了控制存档体积）。倒流装回一个存档，成交只剩
最近几百笔，K 线就只重建得出最近几根——早期柱子凭空消失，连第 1 天的开高低
都变了（变成用剩下的成交重新聚合的结果）。

修法：每天收盘把 开高低收量 固定追加到 world.daily_ohlcv，一天一行，
不被裁；K 线优先读它。老存档没有这份日线时，用 world.closes 兜底保住
柱数和收盘价，绝不退回"成交不全就少几根"。
"""
import json
import threading
import urllib.request

import pytest

from gfms.server.app import create_server


def _get(url: str, timeout: int = 180) -> dict:
    return json.loads(urllib.request.urlopen(url, timeout=timeout).read())


def _post(url: str, payload: dict | None = None, timeout: int = 300) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload or {}).encode(),
        headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())


@pytest.fixture()
def running(tmp_path):
    server = create_server(port=0, seed=20_261_202, db=str(tmp_path / "gfms.db"),
                           crowd_size=200)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _bars(url: str):
    d = _get(f"{url}/api/bars?market=CN&stock=AAA&period=day&adjust=none")
    return [(b.get("date"), b.get("open"), b.get("high"), b.get("low"),
             b.get("close"), b.get("volume")) for b in d.get("bars", [])]


def _day(url: str) -> int:
    return _get(f"{url}/api/health")["day"]


def test_kline_unchanged_after_rewind_step(running) -> None:
    """用「推进一天」走完，倒流后重新走，每一天的 K 线柱都要一模一样。"""
    original = {}
    for target in range(1, 9):
        _post(f"{running}/api/step")
        assert _day(running) == target
        original[target] = _bars(running)

    # 每根柱子都得有内容，柱数等于交易日数
    for target, bars in original.items():
        assert len(bars) == target, f"第 {target} 天该有 {target} 根柱子，实际 {len(bars)}"

    assert _post(f"{running}/api/admin/rewind", {"day": 3})["ok"] is True
    assert _day(running) == 3
    assert len(_bars(running)) == 3, "倒流回来那一刻就该是 3 根柱子"

    for target in range(4, 9):
        _post(f"{running}/api/step")
        assert _day(running) == target
        got = _bars(running)
        assert got == original[target], (
            f"第 {target} 天的 K 线变了\n  原来: {original[target]}\n  现在: {got}")


def test_kline_unchanged_after_rewind_auto_run(running) -> None:
    """用自动运行（tick）走完，倒流后重新走，K 线也要一模一样。"""
    original = {}
    for target in range(1, 7):
        guard = 0
        while guard < 500:
            r = _post(f"{running}/api/tick", {"minutes": 15})
            guard += 1
            if r.get("closed_day"):
                break
        assert _day(running) == target, f"应该到第 {target} 天，实际第 {_day(running)} 天"
        original[target] = _bars(running)

    assert _post(f"{running}/api/admin/rewind", {"day": 2})["ok"] is True

    for target in range(3, 7):
        guard = 0
        while guard < 500:
            r = _post(f"{running}/api/tick", {"minutes": 15})
            guard += 1
            if r.get("closed_day"):
                break
        assert _day(running) == target
        got = _bars(running)
        assert got == original[target], (
            f"自动运行第 {target} 天的 K 线变了\n  原来: {original[target]}\n  现在: {got}")


def test_first_bar_never_changes_after_rewind(running) -> None:
    """第一根柱子（第 1 天）的 开/高/低/收/量，倒流前后必须完全一样。

    这是修修看到的最刺眼的一处：柱子数量少了，从第一根就开始不对。
    """
    _post(f"{running}/api/step")
    first_bar = _bars(running)[0]
    assert first_bar[1], "第一根柱子应该有开盘价"

    for _ in range(4):
        _post(f"{running}/api/step")
    assert _post(f"{running}/api/admin/rewind", {"day": 1})["ok"] is True
    assert _bars(running)[0] == first_bar, "倒流回来后第一根柱子不能变"

    # 再往前走几天，第一根也不能被动过
    for _ in range(3):
        _post(f"{running}/api/step")
    assert _bars(running)[0] == first_bar, "重新往前走了几天，第一根柱子还是不能变"


def test_daily_ohlcv_grows_one_row_per_day(running) -> None:
    """world 自己记的日线，一天正好加一行，和交易日数对得上。"""
    for _ in range(5):
        _post(f"{running}/api/step")

    world_info = _get(f"{running}/api/health")
    assert world_info["day"] == 5
    bars = _bars(running)
    assert len(bars) == 5
    # 量不能全是 0（说明真的从成交里算出来了，不是兜底的一字线）
    assert sum(b[5] for b in bars) > 0, "成交量应该有真实数据"


def test_old_snapshot_without_daily_ohlcv_still_shows_all_bars(running, tmp_path) -> None:
    """老存档没有 daily_ohlcv 时，K 线根数仍要等于收盘价个数，不能少画。

    模拟老格式：把活世界上的 daily_ohlcv 摘掉，K 线接口必须靠 closes 兜底。
    """
    for _ in range(4):
        _post(f"{running}/api/step")
    full = _bars(running)
    assert len(full) == 4

    # 直接问服务要一份"把 daily_ohlcv 摘掉"的 K 线：走兜底分支
    degraded = _get(f"{running}/api/bars?market=CN&stock=AAA&period=day&adjust=none&legacy=1")
    bars = [(b.get("date"), b.get("open"), b.get("high"), b.get("low"),
             b.get("close"), b.get("volume")) for b in degraded.get("bars", [])]
    assert len(bars) == 4, f"老存档也该画满 4 根，实际 {len(bars)} 根"
    # 收盘价必须一致——这是绝不能丢的信息
    assert [b[4] for b in bars] == [b[4] for b in full], "兜底后的收盘价必须和真实一致"
    # 日期也必须一致
    assert [b[0] for b in bars] == [b[0] for b in full], "日期轴必须一致"
