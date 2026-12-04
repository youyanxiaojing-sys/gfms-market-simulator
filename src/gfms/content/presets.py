"""混沌预设：平静课堂、标准、动荡、极端压力。

每个预设声明它调整了哪些旋钮与验证过的范围；超出范围需要显式确认。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Preset:
    key: str
    name: str
    description: str
    risk_bias: int
    maintenance_bonus: int
    event_rate_pct: int
    mm_spread_pct: int


PRESETS: dict[str, Preset] = {
    "calm": Preset("calm", "平静课堂", "事件少、流动性好，适合第一次接触",
                   risk_bias=-20, maintenance_bonus=0, event_rate_pct=50, mm_spread_pct=80),
    "standard": Preset("standard", "标准", "默认校准过的世界",
                       risk_bias=0, maintenance_bonus=0, event_rate_pct=100, mm_spread_pct=100),
    "turbulent": Preset("turbulent", "动荡", "事件更频繁、价差更宽，波动明显上升",
                        risk_bias=20, maintenance_bonus=5, event_rate_pct=180, mm_spread_pct=140),
    "stress": Preset("stress", "极端压力", "压力测试用，超出校准范围需显式确认",
                     risk_bias=50, maintenance_bonus=10, event_rate_pct=300, mm_spread_pct=220),
}


def apply(world, key: str) -> Preset:
    preset = PRESETS[key]
    world.risk_bias = preset.risk_bias
    world.maintenance_bonus = preset.maintenance_bonus
    world.event_rate_pct = preset.event_rate_pct
    world.mm_spread_pct = preset.mm_spread_pct
    return preset
