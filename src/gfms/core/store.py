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
        self._conn.execute(
            "INSERT OR REPLACE INTO snapshots (world_id, day, sha256, payload) VALUES (?, ?, ?, ?)",
            (world_id, day, sha, sqlite3.Binary(payload)),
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
        return int(row[0]), bytes(row[1]), str(row[2])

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
