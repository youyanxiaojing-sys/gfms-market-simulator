"""新闻与披露：文本只是事件被披露的痕迹，永远不反写世界状态。

任务书 4.3 / 4.6：披露带来源类型、可信度、公布时间与可见范围；文本用确定性模板生成。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .events import EventInstance, EventPrototype


class SourceType(str, Enum):
    OFFICIAL = "official"
    WIRE = "wire"
    INDUSTRY = "industry"
    ANALYST = "analyst"
    RUMOR = "rumor"


CREDIBILITY = {
    SourceType.OFFICIAL: 9_500,
    SourceType.WIRE: 8_000,
    SourceType.INDUSTRY: 7_000,
    SourceType.ANALYST: 6_000,
    SourceType.RUMOR: 3_000,
}

TEMPLATE_VARIANTS = {
    "supply_shock": (
        "港口与物流中断，上游供给收紧，相关企业成本上升约 {magnitude}%",
        "物流环节出现中断，供给端承压，成本端上行约 {magnitude}%",
        "运输受阻导致原料到货延迟，生产成本抬升约 {magnitude}%",
    ),
    "demand_boom": (
        "终端需求回暖，订单增加，相关企业营收预期上调约 {magnitude}%",
        "需求端明显改善，新增订单增长约 {magnitude}%",
        "下游采购积极，企业排产与营收预期同步上修",
    ),
    "policy_tightening": (
        "政策释放收紧信号，融资条件趋紧，市场风险偏好回落",
        "监管口径趋严，融资渠道收窄，风险偏好下行",
        "紧缩预期升温，资金价格上行，风险资产承压",
    ),
}

TEMPLATES = {
    "supply_shock": "港口与物流中断，上游供给收紧，相关企业成本上升约 {magnitude}%",
    "demand_boom": "终端需求回暖，订单增加，相关企业营收预期上调约 {magnitude}%",
    "policy_tightening": "政策释放收紧信号，融资条件趋紧，市场风险偏好回落",
    "energy_spike": "能源价格快速上行，运输与制造成本同步抬升",
    "demand_slump": "终端需求走弱，订单量与开工率同步回落",
    "tech_breakthrough": "关键技术取得突破，行业成本曲线整体下移",
    "regulatory_probe": "监管启动专项调查，相关业务面临整改",
    "labor_strike": "主要工厂停工，产能利用率短期下滑",
    "export_boom": "海外订单集中落地，出口相关企业排产吃紧",
    "commodity_crash": "大宗商品价格快速回落，下游成本压力缓解",
    "factory_fire": "主要厂区发生火灾，产能按下限运转，交付延迟",
    "product_recall": "主力产品被要求召回，短期收入与声誉受损",
    "plant_expansion": "新产线投产，产能与订单承接能力同步提升",
    "port_closure": "区域枢纽港口关闭，物流与交付大面积延误",
    "regional_flood": "区域性洪涝影响交通与生产，恢复需要数日",
    "sector_boom": "行业景气度上行，订单与排产同步改善",
    "sector_crackdown": "行业迎来集中整治，合规成本抬升",
    "grid_outage": "局部电网故障，生产短暂停摆",
    "supply_noise": "个别供应商交付轻微延迟，影响有限",
    "demand_blip": "短期订单小幅波动，价格影响有限",
    "subsidy_program": "产业扶持政策落地，需求与投资同步受益",
    "currency_stress": "本币承压，外债与进口成本抬升",
    "lawsuit": "公司面临重大诉讼，赔付与声誉风险上升",
    "merger_talks": "公司证实正在进行并购洽谈",
}


@dataclass(frozen=True, slots=True)
class Disclosure:
    event_id: int
    publish_day: int
    source: SourceType
    credibility_bps: int
    text: str
    true_effect_bps: int  # 对学习者隐藏，事后可揭示


def disclose(prototype: EventPrototype, instance: EventInstance, source: SourceType, publish_day: int) -> Disclosure:
    magnitude = abs(instance.effect_bps) // 10
    variants = TEMPLATE_VARIANTS.get(prototype.key)
    if variants:
        template = variants[instance.event_id % len(variants)]
    elif prototype.template:
        template = prototype.template
    else:
        template = TEMPLATES.get(prototype.key, prototype.key + " 事件发生")
    text = template.format(magnitude=magnitude)
    return Disclosure(
        event_id=instance.event_id,
        publish_day=publish_day,
        source=source,
        credibility_bps=CREDIBILITY[source],
        text=text,
        true_effect_bps=instance.effect_bps,
    )


def default_source(prototype: EventPrototype) -> SourceType:
    if prototype.level <= 2:
        return SourceType.WIRE
    if prototype.level == 3:
        return SourceType.INDUSTRY
    return SourceType.OFFICIAL


def visible(disclosures: list[Disclosure], day_index: int) -> list[Disclosure]:
    return [d for d in disclosures if d.publish_day <= day_index]
