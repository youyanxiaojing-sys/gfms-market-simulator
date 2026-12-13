"""时光跳转的边界：走过的历史里任意一天都能去，未来一天都不许碰。

修修的原话：「每运行一个交易日，就存一天的快照。即便我后面存了 1 万天，
那前面 99、99 天的，那你都得给我存着，除非我彻底重置，否则这个它是能够
支持任何一天的时光倒流。」

规则：
  1. 走过的每一天都有存档，一天不删；
  2. 走过的范围里哪一天都能跳（往回倒、跳回后来走过的那天，都行）；
  3. 还没走过的日子一天都不许跳——存档里没有，跳过去等于凭空捏造；
  4. 只有「彻底重置」能清空存档。
"""
import json
import sys
import threading
import urllib.request

import pytest

sys.path.insert(0, r"C:\Users\YouXiuXiu\Desktop\GFMS模拟股市\app\src")

from gfms.server.app import create_server


def _post(url: str, payload: dict, timeout: int = 180) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())


def _get(url: str, timeout: int = 120) -> dict:
    return json.loads(urllib.request.urlopen(url, timeout=timeout).read())


@pytest.fixture()
def running(tmp_path):
    server = create_server(port=0, seed=20_261_202, db=str(tmp_path / "gfms.db"),
                           crowd_size=200)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


def test_rewind_rejects_future_day(running) -> None:
    """现在第 3 天，想跳到第 701 天，必须被拒，并说清最远到哪天。"""
    for _ in range(3):
        _post(f"{running}/api/step", {})
    health = _get(f"{running}/api/health")
    now = health["day"]
    assert now == 3

    result = _post(f"{running}/api/admin/rewind", {"day": 701})
    assert result["ok"] is False
    assert "还没走过" in result["message"]
    assert "3" in result["message"], "错误信息要告诉用户最远能到第几天"
    # 世界没有被搅动
    assert _get(f"{running}/api/health")["day"] == now


def test_rewind_rejects_current_day(running) -> None:
    """跳到"现在"没意义，也要拦住。"""
    for _ in range(2):
        _post(f"{running}/api/step", {})
    result = _post(f"{running}/api/admin/rewind", {"day": 2})
    assert result["ok"] is False
    assert "不用跳" in result["message"]


def test_rewind_rejects_negative_day(running) -> None:
    for _ in range(2):
        _post(f"{running}/api/step", {})
    result = _post(f"{running}/api/admin/rewind", {"day": -5})
    assert result["ok"] is False
    assert "要指定" in result["message"]


def test_rewind_to_experienced_day_works(running) -> None:
    """走过的日子能退回去。"""
    for _ in range(4):
        _post(f"{running}/api/step", {})
    result = _post(f"{running}/api/admin/rewind", {"day": 2})
    assert result["ok"] is True, result
    assert _get(f"{running}/api/health")["day"] == 2


def test_can_jump_forward_again_after_rewinding(running) -> None:
    """退回第 2 天之后，第 5 天那份存档还在，应该还能再跳回去。

    这条是重点：存档都在，就不该出现"回不去了"。
    """
    for _ in range(5):
        _post(f"{running}/api/step", {})
    assert _post(f"{running}/api/admin/rewind", {"day": 2})["ok"] is True
    assert _get(f"{running}/api/health")["day"] == 2

    result = _post(f"{running}/api/admin/rewind", {"day": 5})
    assert result["ok"] is True, f"第 5 天跳不回去：{result}"
    assert _get(f"{running}/api/health")["day"] == 5


def test_no_days_after_full_reset(running) -> None:
    """彻底重置之后，时光倒流没有可退的日子——它本来就不该支持。"""
    for _ in range(3):
        _post(f"{running}/api/step", {})
    before = _get(f"{running}/api/timemachine")
    assert before["count"] >= 1, "跑过 3 天应该至少有一份存档"

    reset = _post(f"{running}/api/admin/reset", {})
    assert reset["ok"] is True, reset
    assert _get(f"{running}/api/health")["day"] == 0

    after = _get(f"{running}/api/timemachine")
    # 重置后只会有第 0 天那一份"新世界起点"，没有任何比 0 更小的日子可退。
    assert all(d["day"] == 0 for d in after["days"]), \
        f"重置后不该还留着旧日子，实际 {after['days']}"
    assert after["count"] <= 1

    # 这时候再去倒流，必须被拒（当前第 0 天，没有比它更小的日子）
    attempt = _post(f"{running}/api/admin/rewind", {"day": 1})
    assert attempt["ok"] is False


def test_reset_keeps_world_playable(running) -> None:
    """重置只清存档，世界照样能继续走——不是把软件弄坏。"""
    for _ in range(2):
        _post(f"{running}/api/step", {})
    _post(f"{running}/api/admin/reset", {})
    assert _get(f"{running}/api/health")["day"] == 0
    # 还能继续推进
    _post(f"{running}/api/step", {})
    assert _get(f"{running}/api/health")["day"] == 1
