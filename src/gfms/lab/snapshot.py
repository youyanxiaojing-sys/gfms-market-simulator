"""世界快照：把整个 MarketWorld 状态落盘并恢复。

任务书 8.1：快照必须包含全部随机数流的内部状态；恢复后摘要链必须与不间断运行一致。
阶段内用 pickle 保存内存对象，包含随机流、账本、订单簿与事件簿；跨大版本不保证兼容，
迁移时保留旧引擎或做显式版本转换。
"""

from __future__ import annotations

import hashlib
import pickle
from pathlib import Path

from .market import MarketWorld

FORMAT_VERSION = 1


def dumps(world: MarketWorld) -> bytes:
    payload = {
        "version": FORMAT_VERSION,
        "ruleset": world.ruleset.key,
        "stock": world.stock,
        "world": world,
    }
    return pickle.dumps(payload, protocol=pickle.HIGHEST_PROTOCOL)


def loads(data: bytes) -> MarketWorld:
    payload = pickle.loads(data)
    if payload.get("version") != FORMAT_VERSION:
        raise ValueError(f"快照版本不兼容：{payload.get('version')} != {FORMAT_VERSION}")
    return payload["world"]


def save(world: MarketWorld, path: Path | str) -> str:
    data = dumps(world)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def load(path: Path | str) -> MarketWorld:
    return loads(Path(path).read_bytes())
