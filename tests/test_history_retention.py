"""每一个交易日都必须留下存档，一天都不许删。

修修的原话：「每运行一个交易日，就存一天的快照。即便我后面存了 1 万天，
那前面 99、99 天的，那你都得给我存着，除非我彻底重置，否则这个它是能够
支持任何一天的时光倒流。」

这条测试就是守这句话：跑 N 天 → N 份存档一份不少 → 任何一天都能倒回去。
"""
import threading

import pytest

from gfms.server.app import create_server

pytest.importorskip("playwright.sync_api")   # 不用浏览器，但保证环境一致


@pytest.fixture()
def running(tmp_path):
    server = create_server(port=0, seed=20_261_202, db=str(tmp_path / "gfms.db"),
                           crowd_size=150)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _post(url, payload=None):
    import json
    import urllib.request

    req = urllib.request.Request(
        url, data=json.dumps(payload or {}).encode(),
        headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=300).read())


def _get(url):
    import json
    import urllib.request

    return json.loads(urllib.request.urlopen(url, timeout=180).read())


def test_every_trading_day_keeps_its_snapshot(running) -> None:
    """跑 8 天，history 里必须有 8 天，一天都不能被自动清理掉。"""
    days = 8
    for _ in range(days):
        _post(f"{running}/api/step")

    tm = _get(f"{running}/api/timemachine")
    stored = sorted(d["day"] for d in tm["days"])
    assert stored == list(range(0, days + 1)), \
        f"应该存下第 0~{days} 天共 {days + 1} 份，实际 {stored}"

    # 还应该有空间估算，供界面提示
    assert tm["per_day"] > 0
    assert tm["free_bytes"] is None or tm["free_bytes"] > 0


def test_any_stored_day_can_be_rewound(running) -> None:
    """第 1、3、5 天这些早期的日子，都必须真的倒得回去。"""
    for _ in range(6):
        _post(f"{running}/api/step")

    # 从大到小倒：倒回第 1 天之后当前天数就变 1 了，再想跳第 3 天本就该被拒。
    for target in (5, 3, 1):
        result = _post(f"{running}/api/admin/rewind", {"day": target})
        assert result["ok"] is True, f"第 {target} 天倒不回去：{result}"
        assert _get(f"{running}/api/health")["day"] == target
    # 从最早那天重新往前跑，一天天加回来
    for _ in range(2):
        _post(f"{running}/api/step")
    assert _get(f"{running}/api/health")["day"] == 3


def test_snapshots_never_pruned_even_far_back(running) -> None:
    """跑到第 10 天，第 1 天那份仍然在——旧的滚动清理（只留最近 60 天）必须彻底停用。"""
    for _ in range(10):
        _post(f"{running}/api/step")

    tm = _get(f"{running}/api/timemachine")
    stored = sorted(d["day"] for d in tm["days"])
    assert 1 in stored, f"第 1 天的存档被删了，实际只剩 {stored}"
    assert len(stored) == 11, f"10 天应该有 11 份存档（含第 0 天），实际 {len(stored)}"
    # 每份都有实际内容，不是空壳
    assert all(d["kb"] > 10 for d in tm["days"])


def test_full_reset_is_the_only_way_to_lose_snapshots(running) -> None:
    """唯一能清空存档的操作就是彻底重置，别的一概不留。"""
    for _ in range(4):
        _post(f"{running}/api/step")
    assert len(_get(f"{running}/api/timemachine")["days"]) == 5

    _post(f"{running}/api/admin/reset")
    after = _get(f"{running}/api/timemachine")
    stored = sorted(d["day"] for d in after["days"])
    assert stored == [0], f"重置后只该剩第 0 天，实际 {stored}"
