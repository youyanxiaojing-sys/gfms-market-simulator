"""规范化状态摘要与摘要链。

I4：同一输入必须产生逐位相同的状态。做法是把持久化状态编码成
键有序、无浮点、无集合的规范字节串，再取 BLAKE2b。
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping

from .errors import InvariantViolation


class CanonicalEncodingError(ValueError):
    """状态里出现了无法确定性编码的值。"""


def encode_canonical(value: object) -> bytes:
    """把状态编码成规范字节串。

    允许：None、bool、int、str、bytes、list/tuple、dict（键为 str）、set（仅限 str/int）。
    禁止 float：持久化状态必须是整数（I3/I4 的数值卫生要求）。
    禁止 float 也会让编码在不同平台上逐位一致。
    """
    out: list[bytes] = []
    _encode(value, out)
    return b"".join(out)


def _encode(value: object, out: list[bytes]) -> None:
    if value is None:
        out.append(b"n")
    elif value is True:
        out.append(b"t")
    elif value is False:
        out.append(b"f")
    elif isinstance(value, int):
        out.append(b"i")
        out.append(str(int(value)).encode("ascii"))
        out.append(b";")
    elif isinstance(value, str):
        raw = value.encode("utf-8")
        out.append(b"s")
        out.append(str(len(raw)).encode("ascii"))
        out.append(b":")
        out.append(raw)
    elif isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
        out.append(b"b")
        out.append(str(len(raw)).encode("ascii"))
        out.append(b":")
        out.append(raw)
    elif isinstance(value, Mapping):
        if not all(isinstance(k, str) for k in value):
            raise CanonicalEncodingError("字典键必须是字符串")
        out.append(b"d{")
        for key in sorted(value):
            _encode(key, out)
            _encode(value[key], out)
        out.append(b"}")
    elif isinstance(value, (list, tuple)):
        out.append(b"l[")
        for item in value:
            _encode(item, out)
        out.append(b"]")
    elif isinstance(value, (set, frozenset)):
        items = list(value)
        if not all(isinstance(x, (str, int)) and not isinstance(x, bool) for x in items):
            raise CanonicalEncodingError("集合只能包含 str 或 int")
        encoded = [encode_canonical(x) for x in items]
        out.append(b"S{")
        for item in sorted(encoded):
            out.append(item)
        out.append(b"}")
    elif isinstance(value, float):
        raise CanonicalEncodingError(f"持久化状态禁止浮点数：{value!r}")
    else:
        raise CanonicalEncodingError(f"无法规范化编码的类型：{type(value).__name__}")


def state_digest(state: Mapping[str, object] | object) -> str:
    """计算状态摘要（64 位十六进制）。"""
    if not isinstance(state, Mapping):
        raise CanonicalEncodingError("摘要输入必须是字典")
    return hashlib.blake2b(encode_canonical(state), digest_size=32).hexdigest()


class DigestChain:
    """逐日摘要链。回放与恢复必须逐日匹配。"""

    def __init__(self, genesis_hash: str = "0" * 64) -> None:
        self._prev = genesis_hash
        self._entries: list[tuple[int, str, str]] = []  # (day, digest, chain_hash)

    @property
    def entries(self) -> tuple[tuple[int, str, str], ...]:
        return tuple(self._entries)

    @property
    def head(self) -> str:
        return self._prev

    def append(self, day: int, digest: str) -> str:
        if self._entries and day <= self._entries[-1][0]:
            raise InvariantViolation("I4", "摘要链的日序号必须严格递增", day=day, last=self._entries[-1][0])
        if len(digest) != 64:
            raise ValueError("摘要必须是 64 位十六进制串")
        chain_hash = hashlib.blake2b(
            bytes.fromhex(self._prev) + bytes.fromhex(digest) + int(day).to_bytes(8, "big"),
            digest_size=32,
        ).hexdigest()
        self._entries.append((int(day), digest, chain_hash))
        self._prev = chain_hash
        return chain_hash

    def digests(self) -> list[str]:
        return [d for _, d, _ in self._entries]

    def chain_hashes(self) -> list[str]:
        return [c for _, _, c in self._entries]

    def matches(self, other: Iterable[str]) -> bool:
        return self.digests() == list(other)
