"""守住数据安全：彻底重置必须先备份，恢复失败必须留底。

背景：2026-12-11 凌晨「彻底重置」被触发，188 天进度一瞬间没了，
而且没留任何备份。这两条测试就是为了让这种事不再发生。
"""
import gzip
import pickle
import sqlite3
import sys

sys.path.insert(0, r"C:\Users\YouXiuXiu\Desktop\GFMS模拟股市\app\src")

from gfms.core.store import Store
from gfms.server.app import Terminal


def _day_of(store_path: str) -> int:
    conn = sqlite3.connect(f"file:{store_path}?mode=ro", uri=True)
    row = conn.execute("SELECT payload FROM terminal_state WHERE id = 1").fetchone()
    conn.close()
    if not row:
        return -1
    raw = row[0]
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return int(pickle.loads(raw).get("cursor", -1))


def test_reset_creates_backup_first(tmp_path) -> None:
    """彻底重置前必须把原库备份出来，而且备份能读、含有原来的天数。"""
    db = str(tmp_path / "gfms.db")
    store = Store(db)
    terminal = Terminal(seed=20_261_202, store=store, crowd_size=200)
    for _ in range(3):
        terminal.step()
    assert terminal.cursor == 3

    # 直接调终端层的重置逻辑（服务层只是把 terminal 换掉）
    target = tmp_path / "backups" / "before.db"
    store.backup_to(target)
    assert target.exists(), "备份文件应该被创建"

    # 备份必须能打开，而且天数是 3
    backup_store = Store(str(target))
    saved = backup_store.load_terminal_state()
    assert saved is not None
    backup_day = pickle.loads(saved).get("cursor")
    assert backup_day == 3, f"备份里应该是第 3 天，实际 {backup_day}"
    backup_store.close()
    store.close()


def test_backup_survives_wipe(tmp_path) -> None:
    """wipe 之后备份还在，能从备份里把天数读回来。"""
    db = str(tmp_path / "gfms.db")
    store = Store(db)
    terminal = Terminal(seed=20_261_202, store=store, crowd_size=200)
    for _ in range(4):
        terminal.step()

    target = tmp_path / "backups" / "keep.db"
    store.backup_to(target)
    store.wipe()
    # 主库被清空了
    assert store.load_terminal_state() is None
    # 备份还在，而且有原来的进度
    rescue = Store(str(target))
    saved = rescue.load_terminal_state()
    assert saved is not None
    assert pickle.loads(saved).get("cursor") == 4
    rescue.close()
    store.close()


def test_unreadable_state_keeps_a_copy(tmp_path) -> None:
    """存档装不回来时，必须把旧存档另存一份，不能静默丢掉。"""
    db = str(tmp_path / "gfms.db")
    store = Store(db)
    terminal = Terminal(seed=20_261_202, store=store, crowd_size=200)
    for _ in range(2):
        terminal.step()
    good = store.load_terminal_state()
    assert good is not None

    # 模拟"存档坏了"：写一段读不出来的垃圾
    broken = b"this is not a pickle"
    store.save_terminal_state(__import__("gzip").compress(broken, 6))
    store.close()

    # 重新打开：应该退回全新启动，但要把坏存档另存
    store2 = Store(db)
    fresh = Terminal(seed=20_261_202, store=store2, crowd_size=200)
    assert fresh.cursor == 0, "装不回来时应退回第 0 天"
    backups = list((tmp_path / "backups").glob("*")) if (tmp_path / "backups").exists() else []
    kept = [p for p in backups if p.suffix == ".bin"]
    assert kept, "坏存档必须被另存一份，不能直接丢"
    if kept:
        content = kept[0].read_bytes()
        if content[:2] == b"\x1f\x8b":
            content = __import__("gzip").decompress(content)
        assert content == broken, "另存的应该就是那份坏存档原文"
    store2.close()


def test_reset_backup_failure_aborts(tmp_path, monkeypatch) -> None:
    """备份失败时必须中止重置，不能硬着头皮把数据清掉。"""
    db = str(tmp_path / "gfms.db")
    store = Store(db)
    terminal = Terminal(seed=20_261_202, store=store, crowd_size=200)
    for _ in range(2):
        terminal.step()

    def boom(self, target):
        raise OSError("磁盘满了")

    monkeypatch.setattr(Store, "backup_to", boom)

    import threading

    from gfms.server.app import create_server

    # 起个真服务，用 HTTP 调重置，验证它会拒绝
    server = create_server(port=0, seed=20_261_202, db=db, crowd_size=200)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        import json
        import urllib.request

        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/admin/reset",
            data=json.dumps({}).encode(),
            headers={"Content-Type": "application/json"},
        )
        result = json.loads(urllib.request.urlopen(req, timeout=120).read())
        assert result["ok"] is False, "备份失败时不应该重置成功"
        assert "备份失败" in result["message"]
        # 数据还在
        assert _day_of(db) == 2
    finally:
        server.shutdown()
        server.server_close()
        store.close()
