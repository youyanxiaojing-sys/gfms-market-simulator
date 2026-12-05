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

FORMAT_VERSION = 2


def dumps(world: MarketWorld) -> bytes:
    payload = {
        "version": FORMAT_VERSION,
        "ruleset": world.ruleset.key,
        "stock": world.stock,
        "world": world,
    }
    return pickle.dumps(payload, protocol=pickle.HIGHEST_PROTOCOL)


# 旧版本缺失的字段：恢复时补默认值，保证跨版本快照仍可继续运行。
V1_DEFAULTS = {
    "vol_fast_bps": 0,
    "vol_slow_bps": 0,
    "intervention_count": 0,
    "adjust_events": [],
    "_lagged": [],
    "_icebergs": {},
    "_frozen_client": {},
    "breaker_active": False,
    "breaker_count": 0,
    "crowd_size": 0,
    "crowd_activation_bps": 150,
    "_crowd_keys": (),
}


def _migrate(world: MarketWorld, version: int) -> MarketWorld:
    if version == 1:
        for name, value in V1_DEFAULTS.items():
            if not hasattr(world, name):
                setattr(world, name, value() if callable(value) else value)
        from gfms.core.gold import GoldModel
        from gfms.core.sfc import SfcEconomy
        if not hasattr(world, "gold"):
            world.gold = GoldModel()
        if not hasattr(world, "sfc"):
            world.sfc = SfcEconomy()
            world.sfc.initialise()
    return world


def loads(data: bytes) -> MarketWorld:
    payload = pickle.loads(data)
    version = int(payload.get("version", 1))
    if version > FORMAT_VERSION:
        raise ValueError(f"快照版本过新，拒绝加载：{version} > {FORMAT_VERSION}")
    return _migrate(payload["world"], version)


def save(world: MarketWorld, path: Path | str) -> str:
    data = dumps(world)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def load(path: Path | str) -> MarketWorld:
    return loads(Path(path).read_bytes())
