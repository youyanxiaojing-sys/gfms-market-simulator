"""事件原型、实例与生命周期。

任务书第四部分：事件是对世界状态的结构化转移，新闻只是它的披露方式。
阶段三首片只做市场级事件（供给冲击、需求冲击、政策冲击），风险模型用整数，
所有抽样来自（原型、范围键、时间桶）的独立命名流。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Lifecycle(str, Enum):
    ONSET = "onset"
    ONGOING = "ongoing"
    RESOLVING = "resolving"
    ENDED = "ended"


@dataclass(frozen=True, slots=True)
class EventPrototype:
    key: str
    category: str
    level: int
    base_rate_per_100k: int  # 每十万个（原型, 范围, 日）桶里的基础发生数
    seasonal: tuple[int, ...] = ()  # 十二个月的风险乘数，百分比；空表示无季节
    duration_days: tuple[int, int] = (1, 3)
    effect_bps: tuple[int, int] = (-120, -20)  # 对基本面漂移的影响区间，基点
    conflicts: tuple[str, ...] = ()
    text_key: str = ""
    scope: str = "market"  # market / industry / region / company / facility / city / country / economy_zone / global
    teaching_tag: str = ""
    conditions: tuple[str, ...] = ()
    resources: tuple[str, ...] = ()
    channels: tuple[str, ...] = ("fundamental",)
    disclosure_lag_days: int = 0
    source_type: str = ""
    followups: tuple[str, ...] = ()
    suppresses: tuple[str, ...] = ()  # 本事件存续期间压制的类别标签
    template: str = ""

    def risk_per_100k(self, month: int, modifier_pct: int) -> int:
        season = self.seasonal[month - 1] if self.seasonal else 100
        bounded = max(50, min(200, modifier_pct))
        return max(0, self.base_rate_per_100k * season * bounded // 10_000)


@dataclass(slots=True)
class EventInstance:
    event_id: int
    prototype_key: str
    day_index: int
    duration_days: int
    effect_bps: int
    lifecycle: Lifecycle = Lifecycle.ONSET
    remaining_days: int = 0
    target: str = "market"
    severity_pct: int = 100
    recovery_left: int = 0
    intervention: bool = False  # 管理员强制注入，进入实验元数据
    priced_in: bool = False  # 注入时已即时计入基本面，首日不再重复漂移

    def current_effect_bps(self) -> int:
        base = self.effect_bps * self.severity_pct // 100
        if self.lifecycle is Lifecycle.ONGOING:
            # 逐日指数衰减：消息公布当天满额冲击，之后市场逐日消化（半衰期约 1.5 天）。
            # 真实市场的事件是"脉冲 + 消化 + 均值回归"，不是"持续满额几十天"——
            # 后者会让三级事件累计跌出股灾级别，且各档 severity 被基本面地板钳制成同一跌幅。
            # 衰减后累计影响 ≈ 2.5 倍首日冲击，severity 四档梯度清晰、幅度落在现实区间。
            elapsed = max(0, self.duration_days - self.remaining_days)
            factor = 100
            for _ in range(min(elapsed, 12)):
                factor = factor * 60 // 100
            return base * factor // 100
        if self.lifecycle is Lifecycle.RESOLVING and self.recovery_left > 0:
            return base * self.recovery_left // 4
        return base

    def escalate(self, amount_pct: int = 50) -> None:
        self.severity_pct = min(300, self.severity_pct + amount_pct)

    def advance(self) -> None:
        if self.lifecycle is Lifecycle.ENDED:
            return
        if self.lifecycle is Lifecycle.RESOLVING:
            self.recovery_left -= 1
            if self.recovery_left <= 0:
                self.lifecycle = Lifecycle.ENDED
            return
        if self.remaining_days > 1:
            self.remaining_days -= 1
            self.lifecycle = Lifecycle.ONGOING
        elif self.remaining_days == 1:
            self.remaining_days = 0
            self.lifecycle = Lifecycle.RESOLVING
            self.recovery_left = 4  # 恢复曲线拉长到四天，影响逐步消退而不是立刻消失
        else:
            self.lifecycle = Lifecycle.ENDED


@dataclass(slots=True)
class EventWorld:
    """事件簿：负责抽样、一致性校验与每日推进。"""

    prototypes: dict[str, EventPrototype] = field(default_factory=dict)
    active: list[EventInstance] = field(default_factory=list)
    _next_id: int = 1
    _active_tags: set[str] = field(default_factory=set)
    _active_resources: set[str] = field(default_factory=set)
    _suppressed: set[str] = field(default_factory=set)
    _scheduled: list[tuple[int, str]] = field(default_factory=list)  # 自激：待触发的后续事件

    def register(self, prototype: EventPrototype) -> None:
        self.prototypes[prototype.key] = prototype

    def conflicts_with_active(self, prototype: EventPrototype) -> bool:
        return any(tag in self._active_tags for tag in prototype.conflicts)

    def validate(self, prototype: EventPrototype, facts: dict[str, bool] | None = None) -> list[str]:
        """事件提交前的一致性检查：时间、对象状态、资源占用、前置条件、经济逻辑底线。"""
        reasons: list[str] = []
        facts = facts or {}
        for condition in prototype.conditions:
            wanted = True
            name = condition
            if condition.startswith("not_"):
                wanted, name = False, condition[4:]
            if name in facts and bool(facts[name]) is not wanted:
                reasons.append(f"前置条件不满足：{condition}")
        for resource in prototype.resources:
            if resource in self._active_resources:
                reasons.append(f"资源占用冲突：{resource}")
        if any(tag in self._active_tags for tag in prototype.conflicts):
            reasons.append("与持续事件互斥")
        blocked = self._suppressed & set(prototype.conflicts)
        if blocked:
            reasons.append("被存续事件抑制：" + "、".join(sorted(blocked)))
        if facts.get("halted") and max(prototype.effect_bps) > 0:
            reasons.append("工厂已停产，不能出现正向扩产事件")
        low, high = prototype.effect_bps
        if high < low or abs(low) > 1_000 or abs(high) > 1_000:
            reasons.append("效果幅度越界")
        return reasons

    def sample(self, rng_for, day_index: int, month: int, modifier_pct: int = 100,
               facts: dict[str, bool] | None = None) -> list[EventInstance]:
        """按日抽样。rng_for(prototype_key, day_index) 必须返回确定性的整数生成器。"""
        spawned: list[EventInstance] = []
        for key in sorted(self.prototypes):
            prototype = self.prototypes[key]
            if self.validate(prototype, facts):
                continue
            generator = rng_for(key, day_index)
            # 自激：高等级事件按概率在未来几天触发自己声明的后续事件（余震、传染、连锁）
            due = [item for item in self._scheduled if item[0] <= day_index]
            self._scheduled = [item for item in self._scheduled if item[0] > day_index]
            for _due_day, follow_key in due:
                follow = self.prototypes.get(follow_key)
                if follow is None or self.validate(follow, facts):
                    continue
                instance = EventInstance(
                    event_id=self._next_id, prototype_key=follow_key, day_index=day_index,
                    duration_days=follow.duration_days[0],
                    effect_bps=follow.effect_bps[0], remaining_days=follow.duration_days[0],
                )
                self._next_id += 1
                self.active.append(instance)
                self._active_tags.update(follow.conflicts)
                self._active_resources.update(follow.resources)
                spawned.append(instance)
            rate = prototype.risk_per_100k(month, modifier_pct)
            if prototype.level == 1:
                # 一级微事件按泊松计数，允许一天内发生多条，
                # 这是任务书“一级每个模拟日数十至数百条”的量级来源。
                count = int(generator.poisson(rate / 400)) if rate else 0
            else:
                count = 1 if int(generator.integers(0, 100_000)) < rate else 0
            for _ in range(min(count, 5 if prototype.level == 1 else 1)):
                low, high = prototype.duration_days
                duration = int(generator.integers(low, high + 1))
                effect_low, effect_high = prototype.effect_bps
                # 有界重尾：九成落在正常区间，一成取接近极端的一侧，形成偶发大冲击
                draw = int(generator.integers(0, 100))
                if draw < 10:
                    if effect_high <= 0:
                        effect = effect_low       # 极端负向
                    elif effect_low >= 0:
                        effect = effect_high      # 极端正向
                    else:
                        effect = effect_low if int(generator.integers(0, 2)) == 0 else effect_high
                else:
                    effect = int(generator.integers(effect_low, effect_high + 1))
                instance = EventInstance(
                    event_id=self._next_id,
                    prototype_key=key,
                    day_index=day_index,
                    duration_days=duration,
                    effect_bps=effect,
                    remaining_days=duration,
                )
                self._next_id += 1
                self.active.append(instance)
                self._active_tags.update(prototype.conflicts)
                self._active_resources.update(prototype.resources)
                self._suppressed.update(prototype.suppresses)
                spawned.append(instance)
                if prototype.level >= 3 and prototype.followups:
                    for follow_key in prototype.followups:
                        if int(generator.integers(0, 100)) < 25:
                            self._scheduled.append((day_index + int(generator.integers(1, 4)), follow_key))
        return spawned

    def daily_drift_bps(self) -> int:
        return sum(e.current_effect_bps() for e in self.active if e.lifecycle is not Lifecycle.ENDED)

    MAX_ACTIVE = 120

    def advance_day(self) -> None:
        for event in self.active:
            event.advance()
        self.active = [e for e in self.active if e.lifecycle is not Lifecycle.ENDED]
        if len(self.active) > self.MAX_ACTIVE:
            # 保留影响最强的一批和最近的一批，弱事件不无限堆积。
            self.active.sort(key=lambda e: abs(e.current_effect_bps()), reverse=True)
            self.active = self.active[: self.MAX_ACTIVE]
        self._active_tags = set()
        self._active_resources = set()
        self._suppressed = set()
        for event in self.active:
            prototype = self.prototypes.get(event.prototype_key)
            if prototype is not None:
                self._active_tags.update(prototype.conflicts)
                self._active_resources.update(prototype.resources)
                self._suppressed.update(prototype.suppresses)
