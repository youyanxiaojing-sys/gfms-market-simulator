"""离散事件调度器。

I4/I9：优先队列按 (模拟时间, 阶段优先级, 实体键, 序号) 排序，
任何平局都以确定方式打破；模拟时间只向前推进。
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any


class Phase(IntEnum):
    """固定处理顺序，这是因果一致性的基础（任务书 3.2）。"""

    SESSION = 10          # 推进时钟、更新交易所会话状态
    EXOGENOUS = 20        # 抽取并实例化外生事件
    LIFECYCLE = 30        # 推进已有事件的生命周期状态机
    STATE_EFFECT = 40     # 事件产生的状态变化，带滞后的进入延迟队列
    NEWS = 50             # 发布新闻与统计数据
    AGENT = 60            # 代理更新信念并决策
    ORDER = 70            # 订单经延迟后到达交易所
    MATCH = 80            # 撮合
    SETTLE = 90           # 结算过账
    DERIVED = 100         # 行情衍生数据、指数、统计、不变量检查


@dataclass(frozen=True, slots=True)
class ScheduledEvent:
    time_ms: int
    phase: Phase
    entity_key: str
    seq: int
    kind: str
    payload: dict[str, Any] = field(default_factory=dict, compare=False)


class Scheduler:
    """进程内最小堆调度器。不依赖墙钟、不依赖字典遍历顺序。"""

    def __init__(self) -> None:
        self._heap: list[tuple[int, int, str, int]] = []
        self._events: dict[int, ScheduledEvent] = {}
        self._seq = 0
        self._cancelled: set[int] = set()

    def __len__(self) -> int:
        return len(self._events) - len(self._cancelled)

    def schedule(
        self,
        time_ms: int,
        phase: Phase,
        entity_key: str,
        kind: str,
        payload: dict[str, Any] | None = None,
    ) -> int:
        seq = self._seq
        self._seq += 1
        event = ScheduledEvent(int(time_ms), Phase(phase), str(entity_key), seq, str(kind), dict(payload or {}))
        self._events[seq] = event
        heapq.heappush(self._heap, (event.time_ms, int(event.phase), event.entity_key, seq))
        return seq

    def cancel(self, event_id: int) -> bool:
        if event_id in self._events and event_id not in self._cancelled:
            self._cancelled.add(event_id)
            return True
        return False

    def peek_time(self) -> int | None:
        self._drop_stale()
        return self._heap[0][0] if self._heap else None

    def pop_due(self, now_ms: int) -> ScheduledEvent | None:
        """弹出时间不晚于 now_ms 的下一个事件。"""
        self._drop_stale()
        if not self._heap or self._heap[0][0] > now_ms:
            return None
        _, _, _, seq = heapq.heappop(self._heap)
        self._cancelled.discard(seq)
        return self._events.pop(seq)

    def pop_next(self) -> ScheduledEvent | None:
        """弹出下一个事件，不关心它的时间（用于跳到下一个调度边界）。"""
        self._drop_stale()
        if not self._heap:
            return None
        _, _, _, seq = heapq.heappop(self._heap)
        self._cancelled.discard(seq)
        return self._events.pop(seq)

    def _drop_stale(self) -> None:
        while self._heap and self._heap[0][3] in self._cancelled:
            _, _, _, seq = heapq.heappop(self._heap)
            self._cancelled.discard(seq)
            self._events.pop(seq, None)
