"""SQLite 仓储：世界线、快照与输入日志。

任务书 8.1 / 8.2：世界快照必须包含全部随机流状态；输入日志是所有外部命令的
有序追加记录，是回放与复现的依据。阶段内用 WAL 模式、单文件、只追加的日志表。
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS worlds (
    id INTEGER PRIMARY KEY,
    seed INTEGER NOT NULL,
    ruleset TEXT NOT NULL,
    created_at TEXT NOT NULL,
    day INTEGER NOT NULL DEFAULT 0,
    digest_head TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    world_id INTEGER NOT NULL,
    day INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    payload BLOB NOT NULL,
    PRIMARY KEY (world_id, day)
);
CREATE TABLE IF NOT EXISTS forks (
    child_id INTEGER PRIMARY KEY,
    parent_id INTEGER NOT NULL,
    fork_day INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS input_log (
    world_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    sim_ms INTEGER NOT NULL,
    command TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (world_id, seq)
);
CREATE TABLE IF NOT EXISTS terminal_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    payload BLOB NOT NULL,
    saved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS history (
    day INTEGER PRIMARY KEY,
    payload BLOB NOT NULL,
    saved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trade_log (
    world_id INTEGER NOT NULL,
    trade_id INTEGER NOT NULL,
    day INTEGER NOT NULL,
    ts INTEGER NOT NULL,
    market TEXT NOT NULL,
    stock TEXT NOT NULL,
    price INTEGER NOT NULL,
    qty INTEGER NOT NULL,
    buyer TEXT NOT NULL,
    seller TEXT NOT NULL,
    PRIMARY KEY (world_id, market, stock, trade_id)
);
CREATE INDEX IF NOT EXISTS idx_trade_log_day ON trade_log (world_id, market, stock, day);
"""


def _locked(method):
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    wrapper.__name__ = method.__name__
    return wrapper


class Store:
    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    @_locked
    def close(self) -> None:
        self._conn.close()

    @_locked
    def create_world(self, world_id: int, seed: int, ruleset: str, created_at: str) -> None:
        self._conn.execute(
            "INSERT OR IGNORE INTO worlds (id, seed, ruleset, created_at, day, digest_head) VALUES (?, ?, ?, ?, 0, ?)",
            (world_id, seed, ruleset, created_at, "0" * 64),
        )
        self._conn.commit()

    @_locked
    def save_snapshot(self, world_id: int, day: int, payload: bytes, digest_head: str) -> str:
        sha = hashlib.sha256(payload).hexdigest()
        # 快照按世界全量序列化，单份可达数十 MB；压缩后入库，读取时自动解压。
        # sha256 仍按原始字节计算，回放校验口径不变。
        import gzip
        self._conn.execute(
            "INSERT OR REPLACE INTO snapshots (world_id, day, sha256, payload) VALUES (?, ?, ?, ?)",
            (world_id, day, sha, sqlite3.Binary(gzip.compress(payload, 6))),
        )
        self._conn.execute(
            "UPDATE worlds SET day = ?, digest_head = ? WHERE id = ?",
            (day, digest_head, world_id),
        )
        self._conn.commit()
        return sha

    @_locked
    def load_snapshot(self, world_id: int, day: int | None = None) -> tuple[int, bytes, str]:
        if day is None:
            row = self._conn.execute(
                "SELECT day, payload, sha256 FROM snapshots WHERE world_id = ? ORDER BY day DESC LIMIT 1",
                (world_id,),
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT day, payload, sha256 FROM snapshots WHERE world_id = ? AND day = ?",
                (world_id, day),
            ).fetchone()
        if row is None:
            raise KeyError(f"世界 {world_id} 没有可用快照")
        data = bytes(row[1])
        if data[:2] == b"\x1f\x8b":
            import gzip
            data = gzip.decompress(data)
        return int(row[0]), data, str(row[2])

    @_locked
    def register_fork(self, child_id: int, parent_id: int, fork_day: int, created_at: str) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO forks (child_id, parent_id, fork_day, created_at) VALUES (?, ?, ?, ?)",
            (child_id, parent_id, fork_day, created_at),
        )
        self._conn.commit()

    @_locked
    def forks(self, parent_id: int) -> list[tuple[int, int]]:
        return [
            (int(child), int(day))
            for child, day in self._conn.execute(
                "SELECT child_id, fork_day FROM forks WHERE parent_id = ? ORDER BY child_id",
                (parent_id,),
            )
        ]

    @_locked
    def append_command(self, world_id: int, sim_ms: int, command: str, payload: str) -> int:
        row = self._conn.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM input_log WHERE world_id = ?",
            (world_id,),
        ).fetchone()
        seq = int(row[0]) + 1
        self._conn.execute(
            "INSERT INTO input_log (world_id, seq, sim_ms, command, payload) VALUES (?, ?, ?, ?, ?)",
            (world_id, seq, sim_ms, command, payload),
        )
        self._conn.commit()
        return seq

    @_locked
    def commands(self, world_id: int) -> list[tuple[int, int, str, str]]:
        return [
            (int(seq), int(sim), str(cmd), str(payload))
            for seq, sim, cmd, payload in self._conn.execute(
                "SELECT seq, sim_ms, command, payload FROM input_log WHERE world_id = ? ORDER BY seq",
                (world_id,),
            )
        ]

    @_locked
    def world_row(self, world_id: int) -> tuple[int, str, int, str]:
        row = self._conn.execute(
            "SELECT seed, ruleset, day, digest_head FROM worlds WHERE id = ?", (world_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"世界 {world_id} 不存在")
        return int(row[0]), str(row[1]), int(row[2]), str(row[3])

    @_locked
    def save_terminal_state(self, payload: bytes) -> None:
        """保存完整终端状态（4 个市场 + cursor + 玩家持仓/挑战/任务进度），单条覆盖。

        payload 先 gzip 压缩再入库：完整状态里含账本、订单簿、成交历史，
        未压缩时可达数百 MB，每收盘写一次会把数据库撑到 GB 级。
        """
        import gzip
        import time as _time
        packed = gzip.compress(payload, 6)
        self._conn.execute(
            "INSERT OR REPLACE INTO terminal_state (id, payload, saved_at) VALUES (1, ?, ?)",
            (sqlite3.Binary(packed), _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime())),
        )
        self._conn.commit()

    @_locked
    def load_terminal_state(self) -> bytes | None:
        """读回完整终端状态；没有则返回 None（全新启动）。兼容未压缩的旧数据。"""
        import gzip
        row = self._conn.execute("SELECT payload FROM terminal_state WHERE id = 1").fetchone()
        if not row:
            return None
        data = bytes(row[0])
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        return data

    @_locked
    def trim_snapshots(self, world_id: int, keep: int = 3) -> int:
        """只保留该世界最近 keep 天的快照，返回删除行数。

        快照只用于分叉/回放同一天的世界线；留最近几天足够调试，
        历史行不清会一天 80 MB 无限堆积（实测 187 天 = 10 GB）。
        """
        cur = self._conn.execute(
            "DELETE FROM snapshots WHERE world_id = ? AND day NOT IN "
            "(SELECT day FROM snapshots WHERE world_id = ? ORDER BY day DESC LIMIT ?)",
            (world_id, world_id, int(keep)),
        )
        self._conn.commit()
        return int(cur.rowcount or 0)

    # ---------- 备份与恢复 ----------

    @_locked
    def backup_to(self, target: Path | str) -> Path:
        """把当前库完整备份到一个文件，返回目标路径。

        用 SQLite 自己的 backup API：WAL 模式下直接拷贝文件会漏掉还没合并的日志，
        拷出来的库可能是坏的。backup API 保证拿到一致快照。
        """
        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        dest = sqlite3.connect(str(path))
        try:
            self._conn.backup(dest)
        finally:
            dest.close()
        return path

    @_locked
    def wipe(self) -> None:
        """清空全部存档，回到全新启动的状态（彻底重置用）。

        删完再 VACUUM 把文件缩回去，否则 SQLite 只是把页标成空闲，
        文件大小还挂在原地。
        """
        for table in ("snapshots", "forks", "input_log", "terminal_state", "worlds",
                      "history", "trade_log"):
            self._conn.execute(f"DELETE FROM {table}")
        self._conn.commit()
        # WAL 模式下 VACUUM 前必须把日志合并回主文件，否则文件大小原地不动。
        try:
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self._conn.execute("VACUUM")
        except sqlite3.Error:
            pass

    @_locked
    def append_trades(self, world_id: int, market: str, stock: str, day: int,
                      rows: list[tuple]) -> int:
        """把新成交追加进成交总账（只在内存里的 world.trades 会被裁剪，这里不裁）。

        每行：(trade_id, ts, price, qty, buyer, seller)。
        复盘要的是全量历史，所以成交必须单独落库，不能跟着状态快照一起被瘦身。
        """
        if not rows:
            return 0
        cur = self._conn.executemany(
            "INSERT OR IGNORE INTO trade_log "
            "(world_id, market, stock, trade_id, day, ts, price, qty, buyer, seller) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(world_id, market, stock, r[0], day, r[1], r[2], r[3], r[4], r[5]) for r in rows],
        )
        self._conn.commit()
        return int(cur.rowcount or 0)

    @_locked
    def load_trades(self, world_id: int, market: str, stock: str) -> list[tuple]:
        """按时间顺序读回全部成交：(trade_id, ts, price, qty, buyer, seller)。"""
        return [
            (int(a), int(b), int(c), int(d), str(e), str(f))
            for a, b, c, d, e, f in self._conn.execute(
                "SELECT trade_id, ts, price, qty, buyer, seller FROM trade_log "
                "WHERE world_id = ? AND market = ? AND stock = ? ORDER BY ts, trade_id",
                (world_id, market, stock),
            )
        ]

    @_locked
    def trade_log_stats(self, world_id: int) -> tuple[int, int]:
        row = self._conn.execute(
            "SELECT COUNT(*), COALESCE(MAX(trade_id), 0) FROM trade_log WHERE world_id = ?",
            (world_id,),
        ).fetchone()
        return int(row[0]), int(row[1])

    @_locked
    def max_trade_id(self, world_id: int, market: str, stock: str) -> int:
        row = self._conn.execute(
            "SELECT COALESCE(MAX(trade_id), 0) FROM trade_log "
            "WHERE world_id = ? AND market = ? AND stock = ?",
            (world_id, market, stock),
        ).fetchone()
        return int(row[0])

    # ---------- 时光机：逐日存档 ----------

    @_locked
    def save_history(self, day: int, payload: bytes) -> None:
        """存第 day 天的完整快照，供时光倒流用。同一天重复写就覆盖。"""
        import time as _time
        self._conn.execute(
            "INSERT OR REPLACE INTO history (day, payload, saved_at) VALUES (?, ?, ?)",
            (int(day), sqlite3.Binary(payload), _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime())),
        )
        self._conn.commit()

    @_locked
    def load_history(self, day: int) -> bytes | None:
        row = self._conn.execute("SELECT payload FROM history WHERE day = ?", (int(day),)).fetchone()
        return bytes(row[0]) if row else None

    @_locked
    def list_history(self) -> list[tuple[int, int, str]]:
        """列出所有可回退的交易日：(天, 字节数, 存档时间)，按天升序。"""
        return [
            (int(d), int(n), str(t))
            for d, n, t in self._conn.execute(
                "SELECT day, LENGTH(payload), saved_at FROM history ORDER BY day"
            )
        ]

    @_locked
    def prune_history(self, recent: int = 60, every: int = 10) -> int:
        """滚动清理：最近 recent 天全留，更早的只留每 every 天的卡点。

        不做清理的话一天几 MB 会无限堆积；保留卡点的意义是
        「第 100 天」这种整数关口永远回得去，而不是只剩最近几十天。
        """
        rows = self._conn.execute("SELECT day FROM history ORDER BY day").fetchall()
        if not rows:
            return 0
        newest = max(int(r[0]) for r in rows)
        drop = [
            int(r[0]) for r in rows
            if int(r[0]) < newest - int(recent) and int(r[0]) % int(every) != 0
        ]
        if not drop:
            return 0
        self._conn.executemany("DELETE FROM history WHERE day = ?", [(d,) for d in drop])
        self._conn.commit()
        return len(drop)

    @_locked
    def history_stats(self) -> tuple[int, int]:
        """(存档份数, 总字节数)，给界面显示占用了多少空间。"""
        row = self._conn.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(payload)), 0) FROM history").fetchone()
        return int(row[0]), int(row[1])

    @_locked
    def trade_log_by_day(self, world_id: int, market: str, stock: str) -> dict[int, dict[str, int]]:
        """把成交总账按天聚合出 开/高/低/收/量/笔数。

        用途：老存档没有 daily_ohlcv（K 线用的每日 OHLCV），拿这张表回填。
        注意：这张表是"只增不改"的全量流水，倒流后重算的成交也会进来，
        所以调用方必须拿聚合出的收盘价和存档里的收盘价比对，
        对得上才可信（对不上说明那天被打断过或混了别的分支）。
        """
        rows = self._conn.execute(
            "SELECT day, price, qty FROM trade_log "
            "WHERE world_id = ? AND market = ? AND stock = ? ORDER BY day, trade_id",
            (int(world_id), str(market), str(stock)),
        ).fetchall()
        out: dict[int, dict[str, int]] = {}
        for day, price, qty in rows:
            day = int(day)
            price = int(price)
            qty = int(qty)
            item = out.get(day)
            if item is None:
                out[day] = {"open": price, "high": price, "low": price,
                            "close": price, "volume": qty, "count": 1}
            else:
                item["high"] = max(item["high"], price)
                item["low"] = min(item["low"], price)
                item["close"] = price
                item["volume"] += qty
                item["count"] += 1
        return out
