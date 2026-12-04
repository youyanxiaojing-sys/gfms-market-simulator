# 数据字典 v0（阶段零）

任务书 8.1 要求按九组设计。本文件先给出九组骨架，再列阶段零已经落地的实体字段。
所有标识符由确定性计数器生成，所有时间为 64 位整数毫秒，所有金额为整数最小单位。

## 九组骨架

1. 身份与权限：用户、角色、会话、权限项
2. 账户与账本：账户、过账、交易凭证、冻结、余额快照
3. 证券与市场：证券、交易所、交易日历、会话、规则集、指数、公司行为
4. 订单与成交：订单、撤单、成交、订单簿快照、行情
5. 内容与事件：内容包、事件原型、事件实例、披露记录、新闻档案
6. 宏观与关系：经济体、潜变量、公布指标、关系边、企业、行业
7. 代理与行为：代理、信念、注意力、决策、风险限额
8. 实验与世界线：世界线、快照、输入日志、摘要链、实验清单
9. 审计与运维：审计日志、不变量事件、运行指标

## 阶段零已落地实体

### 账户 Account

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | int | 确定性自增主键 |
| owner | str | 主体键，如 `agent:003`、`issuer:GFX` |
| type | enum | asset / liability / equity / clearing |
| unit | str | 记账单元：货币代码如 `CNY`，证券如 `SEC:GFX` |
| label | str | 人读标签 |
| allow_negative | bool | 是否允许负余额（发行账户、清算账户为真） |

约束：同一 unit 上所有账户余额之和恒为零。

### 过账 Transaction

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| id | int | 确定性自增主键 |
| kind | str | 业务类型，如 `settle_cash`、`freeze_cash` |
| sim_ms | int | 模拟时间 |
| cause | str | 原因描述，未来替换为因果指针 |
| postings | (account_id, amount)[] | 按 account_id 排序 |
| idempotency_key | str | 幂等键，重复提交返回原交易 |
| prev_hash | str | 上一笔的哈希 |
| hash | str | 本笔规范化内容的 BLAKE2b |

约束：同一 unit 借贷平衡；不允许零金额；日志只追加。

### 订单请求 OrderRequest

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| client_order_id | str | 客户端幂等键 |
| account | str | 下单主体 |
| side | enum | buy / sell |
| qty | int | 整股数量 |
| price | int or null | 限价，最小报价单位；市价单为 null |
| protection_price | int or null | 市价单保护价 |

### 挂单 RestingOrder

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| order_id | int | 引擎分配的确定性序号 |
| client_order_id | str | 客户端幂等键 |
| account | str | 主体 |
| side | enum | 买或卖 |
| price | int | 挂单价 |
| qty | int | 剩余数量 |
| arrival | int | 到达序号，时间优先的依据 |

### 成交 Trade

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| trade_id | int | 确定性自增 |
| maker_order_id | int | 挂单方 |
| taker_order_id | int | 吃单方 |
| buyer / seller | str | 主体键 |
| price | int | 挂单方价格 |
| qty | int | 成交量 |
| ts | int | 模拟时间 |

### 世界 World

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| seed | int | 主种子，0..2^64-1 |
| clock | Clock | 单调时钟 |
| rng | StreamRegistry | 命名随机流及其状态 |
| ledger | Ledger | 复式账本 |
| book | OrderBook | 单只股票的订单簿 |
| scheduler | Scheduler | 事件堆 |
| chain | DigestChain | 逐日摘要链 |

### 摘要链条目

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| day | int | 模拟日序号，从 0 起严格递增 |
| digest | str | 当日规范化状态摘要 |
| chain_hash | str | 前一链哈希 + 当日摘要 + 日序号的 BLAKE2b |

## 版本与兼容

阶段零没有持久化，也没有跨版本迁移问题。引入 SQLite 时，上述实体按九组建表，
每条记录带 `version` 与 `created_sim_ms`；世界线元数据记录引擎版本、内容包版本、
配置与主种子。
