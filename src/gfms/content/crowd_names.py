"""散户代号与人设：把内部的 crowd:037 翻成 A12 这种叫得出口的编号。

为什么要这层映射：
- 复盘里说"这笔是 C7 干的"比"crowd:080 买的"有用得多，学生能跟着一个人看完整条线索。
- 编号规则固定（26 个一组、A 到 Z 递增），同一个种子下同一批散户永远同一批编号，
  复盘、导出、AI 训练数据里对得上。
"""

from __future__ import annotations

STYLE_NAMES = {
    "momentum": "追涨杀跌",
    "contrarian": "逆势抄底",
    "value": "看基本面",
    "herd": "跟风从众",
    "noise": "随机乱打",
    "panic": "一惊一乍",
    "confident": "逆跌加仓",
}

RISK_NAMES = {
    "conservative": "保守",
    "balanced": "成长",
    "aggressive": "激进",
}

SOURCE_NAMES = {
    "official": "官方公告",
    "wire": "通讯社",
    "industry": "行业媒体",
    "analyst": "分析师",
    "rumor": "小道消息",
}


def crowd_index(key: str) -> int | None:
    """crowd:037 -> 37；不是散户就返回 None。"""
    if not key.startswith("crowd:"):
        return None
    tail = key.split(":", 1)[1]
    try:
        return int(tail)
    except ValueError:
        return None


def crowd_alias(key: str) -> str:
    """crowd:037 -> "B12"（26 个一组，A1..A26、B1..B26，如此往后）。"""
    index = crowd_index(key)
    if index is None:
        return key
    group, pos = divmod(index, 26)
    # 组号 0..25 用单个字母，超过 26 组用 AA、AB（当前上限 500 人用不到，留着防越界）
    if group < 26:
        letter = chr(ord("A") + group)
    else:
        letter = chr(ord("A") + group // 26 - 1) + chr(ord("A") + group % 26)
    return f"{letter}{pos + 1}"


def crowd_label(agent) -> str:
    """散户的完整称呼：编号 + 一眼能看懂的人设，例 "B12（激进·追涨杀跌·懂芯片）"。

    注意这里只用 agent 上已有的字段，不额外造数据；风格为空就只说风险档位。
    """
    alias = crowd_alias(getattr(agent, "key", ""))
    risk = RISK_NAMES.get(getattr(agent, "risk_profile", "balanced"), "成长")
    style = STYLE_NAMES.get(getattr(agent, "style", ""), "")
    aff = int(getattr(agent, "industry_affinity", 50))
    if aff >= 70:
        skin = "懂这行"
    elif aff >= 45:
        skin = "略懂"
    else:
        skin = "外行"
    parts = [risk]
    if style:
        parts.append(style)
    parts.append(skin)
    return f"{alias}（{'·'.join(parts)}）"


def role_of(key: str) -> str:
    """给一笔成交里的买卖方定身份，导出时用中文写清楚。"""
    if key.startswith("crowd:"):
        return "散户"
    if key == "agent:000":
        return "玩家"
    if key.startswith("agent:"):
        try:
            num = int(key.split(":", 1)[1])
        except ValueError:
            return "机构"
        return "做市商" if num == 7 else "机构"
    if key.startswith("mm"):
        return "做市商"
    return "其他"
