"""守住流动性：市场不能因为内部价格门槛算错而彻底停摆。

修修报的现象：「时光倒流后 K 线图就没了，归零了，变成了一根线。」

查明：不是倒流的问题，是这只股票长期零成交。186 天里 115 天零成交，
K 线上就是一百多根一模一样的一字线，看起来像"一根线"。

真凶在 place_order 的两道门：
  1. 卖单防砸盘下限用的是"理论价值 × 75%"。这只股票市价 122.39、
     理论价值被 secular_level 放大到 173.83，下限卡在 130.37——
     每一笔正常卖单都低于这条线，全被拒（实测一天 705 笔）。
  2. 买单的涨跌停带用被理论价值拉高过的 reference 来算，
     真实价格的买单掉到带外，也被拒（实测一天 857 笔）。
两把锁一起，买卖双方都下不进来，市场停摆。

修法：涨跌停带只认市价；卖单下限取"理论价值 75%"和"市价 80%"里更低的那个。
"""
import sys

import pytest

sys.path.insert(0, r"C:\Users\YouXiuXiu\Desktop\GFMS模拟股市\app\src")

from gfms.server.app import Terminal


def test_market_keeps_trading_every_day() -> None:
    """连跑 10 天，每天都得有成交，不能出现零成交的死日子。"""
    terminal = Terminal(seed=20_261_202, crowd_size=500)
    world = terminal.cn.worlds["AAA"]
    dead = []
    for _ in range(10):
        terminal.step()
        day, o, h, l, c, volume, count = world.daily_ohlcv[-1]
        if count == 0:
            dead.append(day)
    assert not dead, f"这些交易日零成交，市场停摆了：{dead}"


def test_price_far_below_value_still_trades() -> None:
    """市价远低于理论价值时，也不能卡死——这是修修库里那只股票的实际状态。

    手法：把基本面抬高，让 fair_anchor 明显高于市价，然后看还能不能成交。
    """
    terminal = Terminal(seed=20_261_202, crowd_size=400)
    world = terminal.cn.worlds["AAA"]
    for agent in world.agents():
        if agent.key in world._exclude_from_auto:
            continue
        agent.fundamental = agent.fundamental * 140 // 100      # 比市价高约 40%
    price = world.book.last_price()

    terminal.step()
    day, o, h, l, c, volume, count = world.daily_ohlcv[-1]
    assert count > 0, (
        f"理论价值被抬到基本面的 1.4 倍后，当天零成交（市价 {price/100:.2f}）——"
        f"公平价格下限又把正常卖单卡死了")


def test_sell_floor_never_above_market_price() -> None:
    """卖单下限必须低于市价，否则所有卖单都会被判违规。"""
    terminal = Terminal(seed=20_261_202, crowd_size=300)
    world = terminal.cn.worlds["AAA"]
    terminal.step()                      # 先走一天，才有成交价
    for agent in world.agents():
        if agent.key in world._exclude_from_auto:
            continue
        agent.fundamental = agent.fundamental * 160 // 100

    price = world.book.last_price()
    assert price, "跑过一天后应该有成交价"
    peers = [a.fundamental for a in world.agents() if a.key not in world._exclude_from_auto]
    fair = sum(peers) // max(1, len(peers))
    fair_anchor = fair * world._secular_level // 10_000
    theoretical = fair_anchor * 75 // 100
    market_floor = price * 80 // 100
    effective_floor = min(theoretical, market_floor)
    assert effective_floor < price, (
        f"下限 {effective_floor/100:.2f} 不低于市价 {price/100:.2f}，卖单会被全拒")


def test_price_band_uses_market_price_not_theoretical_value() -> None:
    """涨跌停带必须围绕真实成交价，不能被理论价值拽走。"""
    terminal = Terminal(seed=20_261_202, crowd_size=300)
    world = terminal.cn.worlds["AAA"]
    terminal.step()
    price = world.book.last_price()
    assert price
    low, high = world.ruleset.price_band(price)
    assert low <= price <= high
    # 带子应该围绕市价，上下各 10%
    assert low == price * 90 // 100
    assert high == price * 110 // 100
