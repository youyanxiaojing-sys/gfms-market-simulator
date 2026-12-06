# 模型关系表：谁影响谁，怎么算，哪条测试盯着

日期：2026-12-06

这份表回答一个问题：这个模拟器里，值跟值之间到底怎么互相影响。
每一行都是代码里真实执行的运算，不是描述性文字；最后一列是对应的自动化测试。

## 一、底层约束（不是公式，是硬规矩）

- 资金和证券只能通过复式记账转移，每笔过账在每种单元上借贷相等。账本没有“改余额”的接口。
  `src/gfms/core/ledger.py`，测试 `tests/test_ledger.py`。
- 价格只能由撮合成交产生，任何模块都不能直接写最新价。
  `src/gfms/core/matching.py`，测试 `tests/test_matching.py`、`test_world.py`。
- 同一种子、同一输入，逐日摘要必须逐位相同。`tests/test_determinism.py`。
- 货币总量守恒：整个市场的本币合计恒为零，只有管理员调整资金时通过专用账户增加。
  `tests/test_server.py::test_admin_can_add_player_capital_through_ledger`、
  `test_health_endpoint_reports_ledger_invariants`。

## 二、函数关系

| 输入 → 输出 | 运算（代码位置） | 滞后 | 测试 |
| --- | --- | --- | --- |
| 政策利率 → 债券收益率 | `收益率 = 50 + 政策利率 + 风险/10`（`lab/market.py`） | 即时 | `test_policy_action_moves_rate_and_bond_with_audit` |
| 政策利率、通胀、风险 → 黄金 | 实际利率通道 `-(实际利率-100)×2`；预期差 `-(政策-预期)×4`；避险 `(风险-60)×3`，合计限幅 ±500bp（`core/gold.py`） | 即时 | `tests/test_gold.py` |
| 政策利率变动 → 股票基本面 | `因子 = -Δ利率×48/100`，全代理基本面按因子缩放后立即重新撮合（`lab/market.py:apply_rate_shock`） | 即时 | `test_policy_hike_reprices_fundamentals_immediately` |
| 政策利率、产出缺口 → 信用增速 | `信用 += 产出缺口/10 - (利率-中性)/5`（`core/macro.py`） | 日 | `test_macro_channels.py` |
| 信用增速、融资成本 → 产出缺口 | `产出 += 信用/100 - 利率/150`，叠加外生冲击（`core/macro.py`） | 日 | `test_credit_conditions_move_output_gap` |
| 产出缺口 → 失业率 | 奥肯关系 `失业 -= 产出缺口/50`（`core/macro.py`） | 日 | `tests/test_macro.py` |
| 失业、利率 → 实体基本面 | `macro_drift`（`lab/market.py`） | 日 | `tests/test_macro.py` |
| 贸易差额、利差 → 汇率指数 | `汇率 += 利差/4 + 贸易差额/50`（`core/macro.py`） | 日 | `test_trade_surplus_strengthens_currency` |
| 事件等级与代理注意力 → 基本面漂移 | 只让注意力不低于事件等级的代理看到效果 | 当日 | `tests/test_events.py` |
| 行业冲击 → 相关行业 | 默认产业网络：能源→材料 60%/1 日，材料→工业 50%/1 日，工业→消费 30%/2 日，金融→工业 40%/1 日，科技→消费 35%/1 日（`lab/stockmarket.py`） | 1–2 日 | `tests/test_industry_network.py` |
| 新闻倾向 → 散户买卖概率 | 最近五条披露的平均效果 `//20`，叠加到买卖概率（`lab/market.py:news_tone`） | 当日 | `test_news_tone_shifts_crowd_side_bias` |
| 性格切换 → 下单方向 | 每个代理每 15 个交易日重抽性格：追涨、抄底、价值、跟风、恐慌、自信、随机；只有 8% 概率覆盖原方向，避免把趋势放大成单边 | 15 日 | `tests/test_feedback.py` |
| 机构约束 → 下单量 | 先按现金与可用持仓裁剪，再按基本面偏离与新闻强弱放大或收缩 8%–10%；不够一手直接放弃 | 每次下单 | `tests/test_market.py`、`tests/test_alloc.py` |
| 散户决策 → 买卖 | 每人按自己的性格、现金、持仓占比、新闻与跟风信号打分；仓位过重减少追买，没钱或没券时自动换边或不下单 | 当日 | `tests/test_crowd.py` |
| 日历推断 → 可无限推进 | 2027 起按周一至周五推断交易日（未含法定假日），跑到末尾自动续日不再终止 | 日 | `tests/test_calendar.py`、`tests/test_server.py` |
| 昨日涨跌 → 散户方向 | 反向偏置 `-昨日收益/30`，夹在 ±15 | 次日 | 同上（实现处 `_schedule_crowd`） |
| 近五日方向 → 羊群 | 涨跌天数差 ×100 / 天数，进入散户方向概率 | 日 | `test_herding_signal_follows_recent_direction` |
| 亏损代理 → 盈利代理 | 每 30 日，按 0.5% 把亏损方现金转给盈利方，纯转移不创造（`evolve_wealth`） | 30 日 | `test_wealth_flow_moves_cash_from_losers_to_winners` |
| 回撤、风险偏好 → 配置者调仓 | 股/债/金/现金目标比例随风险变化（`_agent_order` alloc 分支） | 10 日 | `tests/test_alloc.py` |
| 波动升高 → 杠杆强平 | 维持比例 `20+加成+风险/5`，跌破按缺口比例卖出，连跌清仓 | 日 | `tests/test_margin.py` |
| 做市商库存 → 报价偏移 | 库存偏离基准时压价/抬价，价差随波动加宽 | 每次报价 | `tests/test_market.py` |
| 大单 → 价格冲击 | 撮合按盘口逐档成交（`core/matching.py`） | 即时 | `tests/test_price_impact.py` |
| 先收盘市场涨跌、跨境持仓 → 后开盘市场 | 涨跌 × 联系系数（万分比），跨境换汇累计规模放大最多三成；滞后一日 | 1 日 | `tests/test_multi.py`、`tests/test_agent_fx.py` |
| 任意成交 → 解释链 | 撮合、结算、事件、传导、宏观，逐项可追 | 即时 | `tests/test_explain.py` |

## 三、守恒与边界

- 价格恒为正，数量为整手；越界直接抛不变量异常。
- 单笔基本面漂移限幅 ±250bp；事件恢复曲线四天；黄金单日 ±500bp；汇率指数 5000–20000。
- 财富资金流、分红、费用、换汇都在账本内闭合，不改变货币总量。
- 管理员加钱、加息、注入事件都写审计，并标记人工干预。

## 四、还没接透的（如实列出）

- 商品期货、原油完整曲线没有，只有能源成本通道。
- 银行信贷与实体投资是简化通道，没有完整六部门流量矩阵接入交易层。
- 企业之间的供应链边只到行业级，不是公司对公司。
- 个股财报未拆，财报是市场级聚合体。
- 跨市场传导按联系系数，不是按真实持仓明细逐笔计算。
