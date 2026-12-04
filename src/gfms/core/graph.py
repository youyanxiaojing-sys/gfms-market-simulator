"""关系图与带滞后的影响传播。

任务书 5.3：国家、行业、企业、商品、金融资产与宏观变量构成带类型的有向图，
每条边带符号、弹性、滞后与上限；影响沿边传播，滞后用延迟队列实现，让因果在时间上展开。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class Edge:
    source: str
    target: str
    sign: int                 # +1 同向，-1 反向
    elasticity_pct: int       # 弹性：基点冲击的百分比，100 表示一比一
    lag_days: int = 1
    max_abs_bps: int = 500    # 单条边的饱和上限


@dataclass(slots=True)
class InfluenceGraph:
    edges: list[Edge] = field(default_factory=list)
    _pending: dict[int, list[tuple[str, int]]] = field(default_factory=dict)

    def add(self, edge: Edge) -> None:
        if edge.lag_days < 0:
            raise ValueError("滞后不能为负")
        self.edges.append(edge)

    def neighbors(self, node: str) -> list[Edge]:
        return sorted((e for e in self.edges if e.source == node), key=lambda e: (e.target, e.lag_days))

    def propagate(self, source: str, shock_bps: int, day_index: int) -> list[tuple[int, str, int]]:
        """把冲击沿出边排入延迟队列，返回（到达日, 目标, 冲击）。"""
        scheduled: list[tuple[int, str, int]] = []
        for edge in self.neighbors(source):
            amount = shock_bps * edge.elasticity_pct * edge.sign // 100
            amount = max(-edge.max_abs_bps, min(edge.max_abs_bps, amount))
            if not amount:
                continue
            arrival = day_index + edge.lag_days
            self._pending.setdefault(arrival, []).append((edge.target, amount))
            scheduled.append((arrival, edge.target, amount))
        return scheduled

    def propagate_multi(self, source: str, shock_bps: int, day_index: int, max_hops: int = 3) -> list[tuple[int, str, int]]:
        """多跳传播：逐跳累加滞后、逐跳衰减，防止一步到位。"""
        frontier = [(source, shock_bps, day_index, 0)]
        visited: set[str] = {source}
        scheduled: list[tuple[int, str, int]] = []
        while frontier:
            node, current, day, hop = frontier.pop(0)
            if hop >= max_hops:
                continue
            for edge in self.neighbors(node):
                amount = current * edge.elasticity_pct * edge.sign // 100
                amount = max(-edge.max_abs_bps, min(edge.max_abs_bps, amount))
                if not amount:
                    continue
                arrival = day + edge.lag_days
                self._pending.setdefault(arrival, []).append((edge.target, amount))
                scheduled.append((arrival, edge.target, amount))
                if edge.target not in visited:
                    visited.add(edge.target)
                    frontier.append((edge.target, amount, arrival, hop + 1))
        return scheduled

    def pop_due(self, day_index: int) -> list[tuple[str, int]]:
        return self._pending.pop(day_index, [])
