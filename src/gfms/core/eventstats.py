"""事件频率统计：按等级计数并计算占比，用于对照任务书的目标分布。"""

from __future__ import annotations


def frequency(history: list[dict], days: int) -> dict[str, object]:
    counts: dict[int, int] = {}
    for item in history:
        level = int(item["level"])
        counts[level] = counts.get(level, 0) + 1
    total = sum(counts.values())
    low = counts.get(1, 0) + counts.get(2, 0)
    return {
        "total": total,
        "days": days,
        "per_day": total / days if days else 0.0,
        "by_level": {str(level): counts[level] for level in sorted(counts)},
        "low_level_share": low / total if total else 0.0,
        "target_low_share": 0.85,
    }
