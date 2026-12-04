"""时间控制命令。

任务书 3.3：暂停、继续、单步、变速都是对调度器的外部命令，不得改变状态转移逻辑。
因此这里只管“什么时候推进”，不碰世界状态；速度只是现实时间与模拟时间的换算，
不参与任何计算。同一输入在不同速度、不同暂停点下必须得到相同摘要。
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Protocol

SPEED_PRESETS = (1, 10, 60, 600)


class DailyRunnable(Protocol):
    def run_day(self, day: date) -> str: ...


class TimeController:
    def __init__(self, runnable: DailyRunnable, days: Sequence[date], speed: int = 60) -> None:
        if speed <= 0:
            raise ValueError("速度必须是每现实秒推进的正模拟秒数")
        self._runnable = runnable
        self._days = tuple(days)
        self._speed = int(speed)
        self._paused = False
        self._cursor = 0
        self.digests: list[str] = []

    @property
    def speed(self) -> int:
        return self._speed

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def executed_days(self) -> int:
        return self._cursor

    @property
    def finished(self) -> bool:
        return self._cursor >= len(self._days)

    def set_speed(self, speed: int) -> None:
        if speed <= 0:
            raise ValueError("速度必须是正数")
        self._speed = int(speed)

    def pause(self) -> None:
        self._paused = True

    def resume(self) -> None:
        self._paused = False

    def step(self) -> str | None:
        """推进一个模拟日。暂停时单步仍然生效，这是教学场景要的手动推进。"""
        if self._cursor >= len(self._days):
            return None
        digest = self._runnable.run_day(self._days[self._cursor])
        self._cursor += 1
        self.digests.append(digest)
        return digest

    def advance(self, count: int) -> list[str]:
        """连续推进若干个模拟日；暂停时不自动推进。"""
        if self._paused:
            return []
        produced: list[str] = []
        for _ in range(int(count)):
            digest = self.step()
            if digest is None:
                break
            produced.append(digest)
        return produced

    def jump_to(self, day_index: int) -> list[str]:
        """向前跳转：逐步完整模拟中间所有日子，不跳过任何一天。"""
        produced: list[str] = []
        while self._cursor <= int(day_index) and self._cursor < len(self._days):
            digest = self.step()
            if digest is None:
                break
            produced.append(digest)
        return produced
