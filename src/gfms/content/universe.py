"""首批内容包：四个市场、三十家虚构公司、八个行业。

任务书 5.4 与第十四部分：首期六至十个行业、三十家虚拟上市公司，每个市场六到九家。
公司代码、行业与市场全部虚构，不对应任何真实企业（I10）。
"""

from __future__ import annotations

INDUSTRIES = ("科技", "金融", "能源", "工业", "消费", "医疗", "材料", "公用事业")

MARKETS: dict[str, tuple[str, ...]] = {
    "CN": ("AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG", "HHH"),
    "US": ("USX", "USY", "USZ", "USW", "USV", "USU", "UST", "USS"),
    "JP": ("JPA", "JPB", "JPC", "JPD", "JPE", "JPF", "JPG"),
    "EU": ("EUA", "EUB", "EUC", "EUD", "EUE", "EUF", "EUG"),
}

INDUSTRY_OF: dict[str, str] = {
    "AAA": "科技", "BBB": "金融", "CCC": "能源", "DDD": "工业",
    "EEE": "消费", "FFF": "医疗", "GGG": "材料", "HHH": "公用事业",
    "USX": "科技", "USY": "金融", "USZ": "能源", "USW": "工业",
    "USV": "消费", "USU": "医疗", "UST": "材料", "USS": "公用事业",
    "JPA": "科技", "JPB": "金融", "JPC": "能源", "JPD": "工业",
    "JPE": "消费", "JPF": "医疗", "JPG": "材料",
    "EUA": "科技", "EUB": "金融", "EUC": "能源", "EUD": "工业",
    "EUE": "消费", "EUF": "医疗", "EUG": "公用事业",
}

MARKET_META = {
    "CN": {"timezone": "Asia/Shanghai", "holidays": "CN", "currency": "CNY"},
    "US": {"timezone": "America/New_York", "holidays": "US", "currency": "USD"},
    "JP": {"timezone": "Asia/Tokyo", "holidays": "JP", "currency": "JPY"},
    "EU": {"timezone": "Europe/London", "holidays": "EU", "currency": "EUR"},
}


# 自由流通比例（百分比）：虚构数据，保证每家有差异且可复现。
FLOAT_RATIO: dict[str, int] = {
    stock: 55 + (index * 7) % 40
    for index, stock in enumerate(stock for stocks in MARKETS.values() for stock in stocks)
}


def float_ratios_for(market: str) -> dict[str, int]:
    return {stock: FLOAT_RATIO[stock] for stock in MARKETS[market]}


def industries_for(market: str) -> dict[str, str]:
    return {stock: INDUSTRY_OF[stock] for stock in MARKETS[market]}


def company_count() -> int:
    return sum(len(stocks) for stocks in MARKETS.values())
