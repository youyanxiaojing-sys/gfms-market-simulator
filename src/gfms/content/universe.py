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

# 公司名称：代码保持不变用于接口与账本，界面上显示名字，避免“AAA 是谁”的困惑。
COMPANY_NAMES = {
    "AAA": "星河芯片", "BBB": "长江银行", "CCC": "北岭能源", "DDD": "华原工业",
    "EEE": "云海消费", "FFF": "康宁医疗", "GGG": "金石材料", "HHH": "城市电力",
    "USX": "北极星科技", "USY": "联邦第一银行", "USZ": "页岩能源", "USW": "大陆制造",
    "USV": "星耀零售", "USU": "生命科学", "UST": "基础材料", "USS": "州立电网",
    "JPA": "樱井电子", "JPB": "东京都银行", "JPC": "北洋能源", "JPD": "精工制造",
    "JPE": "花见消费", "JPF": "仁和医疗", "JPG": "新日材料",
    "EUA": "莱茵软件", "EUB": "欧陆银行", "EUC": "北海能源", "EUD": "阿尔卑斯机械",
    "EUE": "地中海消费", "EUF": "圣心医疗", "EUG": "联合公用",
}


def name_of(stock: str) -> str:
    return COMPANY_NAMES.get(stock, stock)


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
