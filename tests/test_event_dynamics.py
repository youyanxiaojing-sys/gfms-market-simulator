import hashlib

import numpy as np

from gfms.core.events import EventPrototype, EventWorld


def generator_for(key, day):
    # 用 SHA-256 派生确定性种子，不用内置 hash()——后者每进程随机盐化（PYTHONHASHSEED），
    # 跨进程结果不同，违反 I4 确定性纪律，正是本文件测试 flaky 的根源。
    digest = hashlib.sha256(f"{key}:{day}".encode("utf-8")).digest()
    return np.random.default_rng(int.from_bytes(digest[:4], "big"))


def test_heavy_tail_produces_extreme_effects_sometimes() -> None:
    world = EventWorld()
    prototype = EventPrototype("shock", "supply", 2, 100_000,
                               duration_days=(1, 2), effect_bps=(-100, -10))
    world.register(prototype)
    world.sample(generator_for, 0, 3)
    effects = []
    for day in range(200):
        world.active.clear()
        world._active_tags.clear()
        world._active_resources.clear()
        for instance in world.sample(generator_for, day, 3):
            effects.append(instance.effect_bps)
    assert effects
    assert min(effects) == -100, "重尾应出现极端幅度"
    extreme = sum(1 for value in effects if value <= -95)
    assert 0 < extreme <= len(effects) * 0.2, "极端幅度应为偶发而不是常态"


def test_high_level_event_schedules_followup() -> None:
    world = EventWorld()
    main = EventPrototype("crisis", "finance", 4, 100_000,
                          duration_days=(1, 2), effect_bps=(-200, -100),
                          followups=("after",))
    follow = EventPrototype("after", "finance", 3, 0,
                            duration_days=(1, 2), effect_bps=(-50, -20))
    world.register(main)
    world.register(follow)
    followups = 0
    for day in range(120):
        world.active.clear()
        world._active_tags.clear()
        world._active_resources.clear()
        for instance in world.sample(generator_for, day, 3):
            if instance.prototype_key == "after":
                followups += 1
    assert followups > 0, "高等级事件应按概率触发后续事件"
