"""命名随机数流。

I4：所有随机性必须取自按名称与实体键派生的独立数流。
新增一个实体或一类事件不得扰动其他部分已有的随机序列，因此每条流用
(主种子, 名字路径) 经 BLAKE2b 派生种子，而不是共享一个全局生成器。
"""

from __future__ import annotations

import hashlib
import os

import numpy as np

_U64 = 1 << 64


def random_master_seed() -> int:
    """创世时未指定种子，从操作系统熵中取一个。调用方必须把它记录下来。"""
    return int.from_bytes(os.urandom(8), "big")


def derive_seed(master_seed: int, *path: str) -> int:
    """由主种子与名字路径派生 64 位种子。带长度前缀，避免路径拼接歧义。"""
    if not 0 <= master_seed < _U64:
        raise ValueError("主种子必须是 0..2^64-1 的整数")
    h = hashlib.blake2b(digest_size=8, person=b"gfms-rng")
    h.update(master_seed.to_bytes(8, "big"))
    for part in path:
        raw = part.encode("utf-8")
        h.update(len(raw).to_bytes(4, "big"))
        h.update(raw)
    return int.from_bytes(h.digest(), "big")


class StreamRegistry:
    """按名字缓存随机数流，并可整体快照/恢复其内部状态。"""

    def __init__(self, master_seed: int) -> None:
        if not 0 <= master_seed < _U64:
            raise ValueError("主种子必须是 0..2^64-1 的整数")
        self._master_seed = int(master_seed)
        self._streams: dict[tuple[str, ...], np.random.Generator] = {}
        self._created = 0
        self._names_digest = hashlib.blake2b(digest_size=32)

    @property
    def master_seed(self) -> int:
        return self._master_seed

    def stream(self, *path: str) -> np.random.Generator:
        key = tuple(path)
        gen = self._streams.get(key)
        if gen is None:
            seed = derive_seed(self._master_seed, *path)
            gen = np.random.Generator(np.random.PCG64(seed))
            self._streams[key] = gen
            self._created += 1
            self._names_digest.update(derive_seed(self._master_seed, *key).to_bytes(8, "big"))
        return gen

    def ephemeral(self, *path: str) -> np.random.Generator:
        """按名字派生一次性流，不进缓存：适合按天、按键产生的大量短命抽样。"""
        return np.random.Generator(np.random.PCG64(derive_seed(self._master_seed, *path)))

    def light_state(self) -> dict[str, object]:
        """摘要用轻量状态：按已缓存流重算指纹，恢复快照后结果一致。"""
        digest = hashlib.blake2b(digest_size=32)
        for key in self._created_keys():
            digest.update(derive_seed(self._master_seed, *key).to_bytes(8, "big"))
        return {
            "master_seed": self._master_seed,
            "streams_created": len(self._streams),
            "streams_digest": digest.hexdigest(),
        }

    def __getstate__(self) -> dict[str, object]:
        return {
            "master_seed": self._master_seed,
            "streams": {
                "/".join(key): self._streams[key].bit_generator.state for key in self._created_keys()
            },
        }

    def __setstate__(self, state: dict[str, object]) -> None:
        self._master_seed = int(state["master_seed"])  # type: ignore[arg-type]
        self._streams = {}
        self._created = 0
        self._names_digest = hashlib.blake2b(digest_size=32)
        for joined, gen_state in sorted(state["streams"].items()):  # type: ignore[union-attr]
            key = tuple(joined.split("/"))
            gen = np.random.Generator(np.random.PCG64(0))
            gen.bit_generator.state = gen_state
            self._streams[key] = gen

    def _created_keys(self) -> list[tuple[str, ...]]:
        return sorted(self._streams)

    def snapshot(self) -> dict[str, object]:
        """返回可 JSON 化的状态，用于世界快照。"""
        return {
            "master_seed": self._master_seed,
            "streams": {"/".join(key): self._streams[key].bit_generator.state for key in self._created_keys()},
        }

    def restore(self, snapshot: dict[str, object]) -> None:
        master_seed = int(snapshot["master_seed"])  # type: ignore[arg-type]
        if master_seed != self._master_seed:
            raise ValueError("快照主种子与当前世界不一致")
        streams = snapshot["streams"]  # type: ignore[index]
        self._streams = {}
        for joined, state in sorted(streams.items()):  # type: ignore[union-attr]
            key = tuple(joined.split("/"))
            gen = np.random.Generator(np.random.PCG64(0))
            gen.bit_generator.state = state
            self._streams[key] = gen
