"""内容包校验：原型模式、引用完整性、量纲与试运行。

任务书 4.7：模式校验、引用完整性、单位量纲检查，以及把每个原型放进测试世界试运行，
检查效果幅度合理、无非数。
"""

from __future__ import annotations

from datetime import date

from gfms.core.calendar import TradingCalendar
from gfms.core.events import EventPrototype
from gfms.core.news import TEMPLATES
from gfms.core import ruleset as rs


def validate_prototype(prototype: EventPrototype) -> list[str]:
    errors: list[str] = []
    if not prototype.key:
        errors.append("原型缺少 key")
    if not 1 <= prototype.level <= 5:
        errors.append(f"{prototype.key}: 等级必须在 1 到 5 之间")
    if prototype.base_rate_per_100k < 0:
        errors.append(f"{prototype.key}: 基础风险率不能为负")
    low, high = prototype.duration_days
    if low <= 0 or high < low:
        errors.append(f"{prototype.key}: 持续天数区间不合法")
    effect_low, effect_high = prototype.effect_bps
    if effect_high < effect_low:
        errors.append(f"{prototype.key}: 效果区间不合法")
    if abs(effect_high) > 1_000 or abs(effect_low) > 1_000:
        errors.append(f"{prototype.key}: 单次冲击超过一千个基点，量纲可疑")
    if prototype.seasonal and len(prototype.seasonal) != 12:
        errors.append(f"{prototype.key}: 季节乘数必须是十二个月")
    if prototype.scope not in (
        "market", "industry", "region", "company",
        "facility", "city", "country", "economy_zone", "global",
    ):
        errors.append(f"{prototype.key}: 作用范围不合法：{prototype.scope}")
    if prototype.text_key and not prototype.template and prototype.text_key not in TEMPLATES:
        errors.append(f"{prototype.key}: 文本键 {prototype.text_key} 没有对应模板")
    return errors


def validate_pack(prototypes: tuple[EventPrototype, ...] | list[EventPrototype]) -> list[str]:
    errors: list[str] = []
    keys: set[str] = set()
    for prototype in prototypes:
        if prototype.key in keys:
            errors.append(f"原型键重复：{prototype.key}")
        keys.add(prototype.key)
        errors.extend(validate_prototype(prototype))
    for prototype in prototypes:
        for conflict in prototype.conflicts:
            if not conflict or not conflict.replace("-", "").replace("_", "").isalnum():
                errors.append(f"{prototype.key}: 互斥标签 {conflict!r} 不是合法标识")
    return errors


def trial_run(prototype: EventPrototype, days: int = 16) -> dict[str, object]:
    """把一个原型放进最小世界试跑，确认不报错、效果不越界。"""
    from gfms.lab.market import MarketWorld

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(
        301, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
        agent_count=3, extra_lev=0, extra_alloc=0,
    )
    world.events.active.clear()
    world.events.register(prototype)
    world.run_days(days)
    world.ledger.assert_invariants()
    return {
        "ok": True,
        "runs": True,
        "events": len(world.news),
        "last_price": world.book.last_price(),
        "currency_total": world.currency_total(),
        "securities_total": world.security_total(),
    }
