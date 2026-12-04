"""模拟时钟：64 位整数毫秒，世界历元固定为 UTC。

I4 与 I9：内核不得读取墙钟时间。本模块只提供常量换算与单调推进检查。
"""

from __future__ import annotations

MS_PER_SECOND = 1_000
MS_PER_MINUTE = 60 * MS_PER_SECOND
MS_PER_HOUR = 60 * MS_PER_MINUTE
MS_PER_DAY = 24 * MS_PER_HOUR

# 固定历元：2000-01-01T00:00:00Z，单位为 Unix 毫秒。常量，不是墙钟读取。
EPOCH_MS = 946_684_800_000


class Clock:
    """单调递增的模拟时钟。"""

    __slots__ = ("_now",)

    def __init__(self, start_ms: int = 0) -> None:
        if start_ms < 0:
            raise ValueError("模拟时间不能为负")
        self._now = int(start_ms)

    @property
    def now_ms(self) -> int:
        return self._now

    def advance_to(self, target_ms: int) -> int:
        """推进到目标时刻并返回流逝的毫秒数。只允许向前。"""
        target_ms = int(target_ms)
        if target_ms < self._now:
            raise ValueError(f"模拟时间只能向前：{self._now} -> {target_ms}")
        elapsed = target_ms - self._now
        self._now = target_ms
        return elapsed

    def advance_by(self, delta_ms: int) -> int:
        if delta_ms < 0:
            raise ValueError("时间增量不能为负")
        self._now += int(delta_ms)
        return int(delta_ms)

    def day_index(self) -> int:
        """自历元起的第几个模拟日（0 起）。"""
        return self._now // MS_PER_DAY


def days(n: int) -> int:
    return int(n) * MS_PER_DAY
