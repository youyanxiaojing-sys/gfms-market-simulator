# 项目状态

最后更新：2026-12-04

总览见 `docs/REPORT-current.md`。

## 当前阶段

阶段零已完成。阶段一的内核与门禁已完成：规则集、日历与时区、时间控制、费用与税、T+1、
玩家下单接口（API 级）全部通过门禁。阶段一还剩两件：最小交互终端与管理员命令行，
当前只有一个只读预览页。

## 功能五态

| 功能 | 状态 | 证据 |
| --- | --- | --- |
| 任务书存档与协作文件 | 已验证 | `docs/TASKBOOK.md`、`AGENTS.md`、`CLAUDE.md` |
| 整数模拟时钟 | 已验证 | `tests/test_clock_and_scheduler.py` |
| 命名随机数流 | 已验证 | `tests/test_determinism.py` |
| 规范化状态摘要与摘要链 | 已验证 | `tests/test_digest.py` |
| 离散事件调度器 | 已实现未验证（全链路仍未完全由调度器驱动） | `tests/test_clock_and_scheduler.py` |
| 复式账本 | 已验证 | `tests/test_ledger.py`、门禁 A3 |
| 最小撮合引擎 | 已验证 | `tests/test_matching.py`、`test_differential.py`、门禁 A2 |
| 规则集引擎（美 / A 股 / 日 / 欧） | 已验证（日本与欧洲制度为保守简化，来源待核验） | `tests/test_ruleset.py`、`tests/test_market.py` |
| 交易日历与时区 | 已验证（美东与英国夏令时边界；四个市场 2026 休市日已接入，中国与日本调休表待核验） | `tests/test_calendar.py`、门禁 A6 |
| 时间控制（暂停 / 单步 / 变速 / 向前跳转） | 已验证（库层；服务层暂停已拦住推进，向前跳转逐日完整模拟） | `tests/test_timecontrol.py`、`tests/test_server.py`、门禁 A5 |
| 结算、冻结、费用与税 | 已验证（含部分成交按订单累计佣金） | 门禁 A1、`tests/test_market.py` |
| T+1 卖出限制 | 已验证 | `tests/test_market.py` |
| 玩家下单接口（API 级） | 已验证 | 门禁 A1 |
| 最小交互终端 | 已验证（三只 A 股与美股切换、双币钱包、换汇、债券买卖、下单（限价/市价/IOC/FOK/双向止损，拒单原因具体到整手/报价/涨跌幅/资金/证券）撤单、日线与分钟线图、涨跌幅/振幅/成交量、自选与价格/涨跌幅提醒、盈亏统计、成交历史、教学情景面板、K线悬停详情与按日新闻、成交解释与传导时间轴标记、推进交易日；含浏览器测试） | `src/gfms/server/`、`tests/test_server.py`、`tests/test_terminal_ui.py` |
| 代理异质性（噪声 / 趋势 / 价值 / 做市商 / 波动率目标） | 部分实现（五种形态已接入；做市商按库存与波动偏移报价；机构与量化代理未做） | `src/gfms/lab/market.py`、`tests/test_market.py` |
| K 线与指数 | 已验证（逐笔成交聚合、本地日界、单资产指数） | `src/gfms/core/bars.py`、`tests/test_bars.py` |
| 六部门 SFC 与银行信贷 | 已验证（家庭/企业/银行/政府/央行/国外六张资产负债表，信贷创造与销毁、部门支付、资金流矩阵，世界每日运行并校验） | `src/gfms/core/sfc.py`、`tests/test_sfc.py`、`/api/sfc` |
| 多尺度反馈 | 已验证（融资季度、消费月度、成本周度三条滞后通道，写入因果日志） | `src/gfms/lab/market.py`、`tests/test_lags.py` |
| 散户群体代理 | 已验证（每市场 2000 人，泊松到达；独立账户按激活惰性创建，上限 200 个，超出复用） | `src/gfms/lab/market.py`、`tests/test_crowd.py` |
| 上市公司与行业 | 已验证（四市场 30 家公司、8 个行业，终端与无头世界同构） | `src/gfms/content/universe.py`、`tests/test_universe.py` |
| 黄金模型价格 | 已验证（实际利率、预期差、避险三通道；A12 两条相反路径） | `src/gfms/core/gold.py`、`tests/test_gold.py` |
| 资产配置者（股 / 债 / 金 / 现金再平衡） | 部分实现（按风险在四类资产间调仓；黄金为模型价格） | `src/gfms/lab/market.py`、`src/gfms/core/gold.py`、`tests/test_alloc.py`、`tests/test_gold.py` |
| 多股票市场（共享账本与现金） | 部分实现（多股并存、共享资金、市值指数、事件跨股票按日滞后传导；行业分层与个股财报未做） | `src/gfms/lab/stockmarket.py`、`tests/test_stockmarket.py` |
| 风险面板（波动与相关性） | 已验证（滚动波动率、两两相关性，终端展示） | `src/gfms/core/riskstats.py`、`tests/test_riskstats.py` |
| 市场宽度 | 已验证（涨跌家数、中位数涨跌幅、宽度值） | `src/gfms/server/app.py`、`tests/test_server.py` |
| 综合指数与成分 | 已验证（四市场等权归一合成；成分权重按市值、基点合计一万） | `src/gfms/lab/multi.py`、`tests/test_multi.py` |
| 代理主动换汇 | 已验证（配置者每日比较两地利差，把部分现金换到高息货币，双边账本平衡） | `src/gfms/lab/multi.py`、`tests/test_agent_fx.py` |
| 持仓型跨市场传导 | 已验证（跨境换汇累计规模放大传导系数，最多三成；不再只看固定经济联系） | `src/gfms/lab/multi.py`、`tests/test_agent_fx.py` |
| 多市场容器与跨市场传导 | 部分实现（按收盘时刻排序、信息按系数传导、A13 端到端已验证、跨币种换汇；资金流未做） | `src/gfms/lab/multi.py`、`tests/test_multi.py` |
| 关系图与延迟传播 | 部分实现（边符号/弹性/滞后/饱和；节点仍只有事件与市场两级） | `src/gfms/core/graph.py`、`tests/test_graph.py` |
| 财报与预期差 | 部分实现（市场级季度财报、分析师偏差、意外漂移；个股财报未做） | `src/gfms/core/earnings.py`、`tests/test_earnings.py` |
| 宏观潜状态与公布修订 | 已验证（15 个潜变量、36 项错峰指标；同一市场共享一本宏观账并按日只推进一次，欧元区因此共享货币政策；含信贷投资、财政自动稳定器、汇率贸易渠道） | `src/gfms/core/macro.py`、`tests/test_macro.py`、`tests/test_macro_breadth.py` |
| 债券模型价格与持仓 | 已验证（模型价交易、股/债/现金三分法配置、双单元过账平衡） | `src/gfms/core/bonds.py`、`tests/test_bonds.py` |
| 外汇模型与跨市场换汇 | 已验证（整数汇率、有界变动、点差、两个市场各自记账且平衡） | `src/gfms/core/fx.py`、`tests/test_fx.py` |
| 价格冲击（A11） | 已验证（大单扫档、小单不扫档） | `tests/test_price_impact.py` |
| 公司行为（分红 / 停牌 / 拆股 / 退市） | 已验证（分红、停牌、二比一拆股、连续低价退市；增发未做） | `src/gfms/lab/market.py`、`tests/test_corporate.py` |
| 保证金、强平与融券 | 已验证（动态维持比例、借款与融券上限、强平；默认人群含两个杠杆代理，与波动去杠杆联动） | `src/gfms/lab/market.py`、`tests/test_margin.py` |
| 业绩资金流 | 已验证（每三十个交易日，亏损代理现金按比例转给盈利代理，货币总量不变） | `src/gfms/lab/market.py`、`tests/test_feedback.py` |
| 羊群与情绪反馈 | 已验证（最近五日涨跌方向进入散户买卖概率，新闻情绪叠加） | `src/gfms/lab/market.py`、`tests/test_feedback.py` |
| 卖出即时定价 | 已验证（事件注入立即重估基本面并重新撮合，首日不再重复漂移） | `src/gfms/lab/market.py`、`src/gfms/server/app.py` |
| 模拟世界时钟 | 已验证（顶部显示北京时间到秒，按自动速度插值，标注交易阶段） | `src/gfms/server/static/index.html` |
| 全局悬浮提示 | 已验证（单一浮层跟随元素，自动左右上下贴边翻转，窄屏不被裁切） | `src/gfms/server/static/index.html` |
| 行业间联动网络 | 已验证（能源→材料→工业→消费、金融→工业等默认连边，冲击按弹性与滞后逐跳传导；有网与无网对照实测材料股基本面 9213 vs 9830） | `src/gfms/lab/stockmarket.py`、`tests/test_industry_network.py` |
| 新闻情绪影响散户 | 已验证（最近五条披露的平均倾向进入散户买卖概率，利好偏买、利空偏卖） | `src/gfms/lab/market.py`、`tests/test_industry_network.py` |
| 行业分层与行业指数 | 部分实现（股票归属行业、行业冲击只打成员、行业间按弹性与滞后传导、行业指数接口与终端走势图；行业级事件原型已建） | `src/gfms/lab/stockmarket.py`、`tests/test_stockmarket.py` |
| 区域级事件与多跳传播 | 部分实现（港口停运、区域洪涝原型；冲击沿关系图逐跳滞后衰减；大冲击多跳外溢；区域事件按各股暴露度打折） | `src/gfms/core/graph.py`、`tests/test_stockmarket.py` |
| 企业级事件原型 | 部分实现（火灾/召回/扩产三类，仅多股票市场启用；无企业财报联动） | `src/gfms/lab/market.py`、`tests/test_validate.py` |
| 对照实验（A19） | 已验证（基线/加息/无事件，五种子×250日，带出处导出 JSON 与摘要） | `src/gfms/lab/experiment.py`、`scripts/experiment.py`、`tests/test_experiment.py` |
| 参数敏感性分析 | 已验证（价差×事件频率扫描，宽价差降成交与波动，无发散） | `src/gfms/lab/sensitivity.py`、`scripts/sensitivity.py`、`tests/test_sensitivity.py` |
| 内容包校验与试运行 | 已验证（模式/量纲/文本键检查、互斥标签、逐个原型试跑） | `src/gfms/content/validate.py`、`tests/test_validate.py` |
| 典型事实面板 | 已验证（终端展示峰度/自相关/杠杆/量价，用本世界数据实时算） | `src/gfms/server/app.py`、`tests/test_server.py` |
| 市场状态标签 | 已验证（趋势、波动、流动性、回撤由统计量计算） | `src/gfms/core/marketstate.py`、`tests/test_marketstate.py` |
| 真值揭示 | 部分实现（潜变量与公布值对照、传闻真实影响、活跃事件真值；教学页面未单独做） | `src/gfms/server/app.py`、`tests/test_server.py` |
| 传闻与澄清 | 部分实现（低可信传闻按注意力权重影响基本面，官方澄清清零；假消息真伪揭示未做） | `src/gfms/lab/market.py`、`tests/test_events.py` |
| 代理注意力与新闻可见性 | 部分实现（注意力 2-5 级，低等级代理看不到高级事件；传播速度未做） | `src/gfms/lab/market.py`、`tests/test_events.py` |
| 事件原型、生命周期与冲突校验 | 部分实现（82 个原型、五级九种范围；一致性检查；一级泊松多条、高等级事件按概率触发后续事件（自激）、有界重尾幅度；生命周期四段、关系实现互斥与触发两类） | `src/gfms/core/events.py`、`src/gfms/content/prototypes.py`、`tests/test_consistency.py` |
| 事件频率统计 | 已验证（按等级计数、每日频率、一二级占比，/api/events/stats） | `src/gfms/core/eventstats.py`、`tests/test_eventstats.py` |
| 事件频率量级 | 已验证（一级事件按泊松计数，实测约每日三十条，一二级占 99% 以上） | `src/gfms/core/events.py`、`tests/test_frequency.py` |
| 冰山单 | 已验证（父单拆子单，盘口只见露出量，成交后自动补单） | `src/gfms/lab/market.py`、`tests/test_iceberg.py` |
| 临时停牌 | 已验证（管理台一键停牌，玩家与代理订单被拒；恢复交易后正常） | `src/gfms/server/app.py`、`tests/test_halt.py` |
| 熔断与波动中断 | 已验证（单日波动触及阈值后撤单并暂停交易，次日恢复；美股规则集启用百分之五） | `src/gfms/core/ruleset.py`、`tests/test_breaker.py` |
| 终端搜索与经济日历 | 已验证（按代码/行业搜索并切换股票；经济日历显示当日阶段与未来主指标公布；四市场标签页） | `src/gfms/server/static/index.html`、`src/gfms/server/app.py`、`tests/test_server.py` |
| 角色与口令 | 已验证（PBKDF2 口令哈希、五类角色、管理接口与真值揭示按角色放行；单机默认关闭） | `src/gfms/server/auth.py`、`tests/test_server.py` |
| 快照跨版本迁移 | 已验证（版本二快照可加载版本一，缺失字段补默认；过新版本拒绝） | `src/gfms/lab/snapshot.py`、`tests/test_snapshot_migration.py` |

| 新闻文本多变体与重复率 | 部分实现（核心三类各三套变体，按事件号确定性选；重复率接口） | `src/gfms/core/news.py`、`tests/test_events.py` |
| 新闻披露 | 部分实现（来源类型、可信度、公布延迟；尚未接代理注意力） | `src/gfms/core/news.py`、`tests/test_events.py` |
| 典型事实统计 | 已验证（三十种子×1250 日完整口径：峰度 49.9、收益自相关 0.034、平方收益自相关 0.058、杠杆 −0.08、量价 +0.32，五项接受带全部通过） | `docs/evidence/research-report.txt`、`docs/adr/ADR-0006-typical-facts-calibration.md` |
| 性能基准 | 已验证（修复摘要平方级开销后，单种子五个模拟年约六秒） | `docs/REPORT-phase2-progress.md` |
| 反事实归因（近似） | 部分实现（同种子重跑、禁用事件对比；快照分叉未做） | `src/gfms/lab/counterfactual.py`、`tests/test_counterfactual.py` |
| 解释引擎（因果链） | 部分实现（成交级因果链：撮合、结算、事件、传导记录带日期与基点、宏观、披露；反事实归因未做） | `src/gfms/core/explain.py`、`tests/test_explain.py` |
| 自动运行模式 | 已验证（页面每秒推进一小段模拟时间，K 线与成交自动变化；可调慢中快，跨日自动结算） | `src/gfms/lab/multi.py`、`src/gfms/server/app.py`、`tests/test_server.py` |
| 玩家资金调整 | 已验证（控制台加钱/扣钱走管理员调整账户复式过账并写审计，立即生效） | `src/gfms/server/app.py`、`tests/test_server.py` |
| 行业差异传导 | 已验证（同一事件按行业敏感度缩放：能源冲击先打能源材料，需求冲击先打消费科技） | `src/gfms/server/app.py`、`tests/test_server.py` |
| 学习型提示层 | 已验证（关键指标与面板悬停出大白话解释，面板标题问号点开弹窗讲解；股票显示中文名并可按名搜索） | `src/gfms/server/static/index.html`、`src/gfms/content/universe.py`、`tests/test_server.py` |
| 页面内控制台 | 已验证（交易页右上角按钮开右侧抽屉，按时间/货币/事件分组，每个控件悬停有大白话说明；操作后自动刷新联动值与盘面） | `src/gfms/server/static/index.html`、`tests/test_terminal_ui.py` |
| 政策操作与受限注入 | 已验证（加息/降息只改政策利率，债券收益率即时重定价、其余逐日传导；事件幅度按原型区间与轻重档推导，手填越界自动钳制） | `src/gfms/server/app.py`、`tests/test_server.py` |
| 管理员命令行与控制台 | 部分实现（/admin 页面：暂停/继续/推进、事件注入带审计、四个混沌旋钮、四个混沌预设（平静/标准/动荡/极端压力）、区域冲击注入、批量实验、市场状态与不变量） | `src/gfms/server/app.py`、`scripts/admin.py`、`tests/test_server.py` |
| 持续集成 | 已实现未验证（配置已写，未在 GitHub 上跑过） | `.github/workflows/ci.yml` |
| 审计日志 | 已验证（管理员操作全部入输入日志，审计条目带哈希链） | `src/gfms/server/app.py`、`tests/test_server.py` |
| 会话边界查询 | 已验证（列出开盘/午休/收盘时刻，标注当天是否处于盘中） | `src/gfms/server/app.py`、`tests/test_server.py` |
| 盘中分段推进（多市场） | 已验证（共享账本的多股票市场分段与整日摘要逐日一致；终端可按上午收盘/下午开盘/收盘推进，盘中未走完时拒绝整日推进） | `src/gfms/lab/market.py`、`src/gfms/lab/multi.py`、`tests/test_intraday.py`、`tests/test_server.py` |
| 收盘集合竞价 | 已验证（规则集开关，最后五分钟集中撮合；默认关闭，打开会压低波动聚集，属明确记录的权衡） | `src/gfms/lab/market.py`、`tests/test_closing_auction.py` |
| 集合竞价 / 涨跌停板撮合 | 部分实现（引擎级竞价通过、世界与终端开启；涨跌停状态识别与封板提示；封板排队撮合细节未做） | `src/gfms/core/matching.py`、`tests/test_matching.py` |
| 研究导出（CSV / Parquet / 可复现包） | 已验证（成交明细 CSV 或 Parquet、种子与摘要链 JSON、命令脚本） | `src/gfms/lab/export.py`、`scripts/export_run.py`、`tests/test_export.py` |
| 复盘报告导出 | 已验证（可打印 HTML：表现、复盘、成交、模型局限、免责声明） | `src/gfms/server/app.py`、`tests/test_server.py` |
| 本局总结 | 部分实现（收益、波动、风险调整值、复盘结论、五个种子的运气百分位） | `src/gfms/server/app.py`、`tests/test_server.py` |
| 交易复盘 | 部分实现（追涨杀跌、过度交易、处置效应、仓位集中度） | `src/gfms/core/review.py`、`tests/test_review.py` |
| 下单风险提示 | 已验证（仓位集中、近期波动、资金将用尽三类提示随订单返回） | `src/gfms/server/app.py`、`tests/test_server.py` |
| 模型局限与伦理说明 | 已验证（终端与预览页常驻九条局限与免责声明，接口可查） | `src/gfms/content/limitations.py`、`tests/test_server.py` |
| 模型关系表与耦合测试 | 已验证（13 条输入→输出关系入表，学习中心可查；耦合测试覆盖政策链、行业差异、跨境放大与资金守恒） | `docs/MODEL-RELATIONS.md`、`tests/test_coupling.py`、`/api/model` |
| 聚合值点击明细 | 已验证（持仓、可用资金、待交收、账本自检、费用税可点开逐股票/逐市场明细弹窗） | `src/gfms/server/app.py`、`src/gfms/server/static/index.html`、`tests/test_server.py` |
| 全量验收汇总 | 已验证（A1–A22 全部真执行，22/22 通过，约 87 秒） | `scripts/acceptance.py`、`docs/evidence/acceptance.txt` |
| 教学层门禁（A20） | 已验证（蝴蝶、蒙特卡洛、运气技能、反事实、情景复盘五项串跑，证据 teaching-gate.txt） | `scripts/teaching_gate.py` |
| 情景运行器 | 已验证（十二个情景按配置跑通、结果与引导问题可查，/api/scenario） | `src/gfms/lab/scenario_run.py`、`tests/test_scenario_run.py` |
| 课堂评分导出 | 已验证（教师页一键导出 CSV：收益、波动、风险调整、成交笔数、运气百分位） | `src/gfms/server/app.py`、`tests/test_server.py` |
| 教学工具与情景库 | 已验证（情景库、蒙特卡洛、运气百分位、蝴蝶实验；教师控制台 /teacher 可开课、跑课堂、出风险调整评分与运气百分位） | `src/gfms/lab/classroom.py`、`src/gfms/server/app.py`、`tests/test_server.py` |
| 双端操作（A21） | 部分实现（桌面与手机宽度均可下单、撤单、推进；手机端截图人工核对） | `tests/test_terminal_ui.py` |
| 世界线分叉 | 部分实现（历史快照分叉、可带预设扰动、原线不变、管理页可选日与预设并显示两边末价） | `src/gfms/lab/worldline.py`、`tests/test_worldline.py` |
| 长期运行（A22） | 已验证（单种子十年、2500 个交易日、2872 笔成交，账本与价格无异常） | `tests/test_long_run.py` |
| 离线运行（A17） | 部分实现（内核与实验层无网络导入的静态检查；断网全量测试未做） | `tests/test_offline.py` |
| 强杀恢复（A18） | 已验证（子进程强制退出后从最近快照恢复，摘要链与不间断一致） | `tests/test_crash_recovery.py`、`scripts/crash_worker.py` |
| 持久化与快照恢复 | 部分实现（SQLite WAL：世界线、快照、输入日志；终端带幂等键与逐步快照；跨版本迁移与世界线分叉未做） | `src/gfms/core/store.py`、`tests/test_store.py` |
| 事件与信息披露 | 见上文「事件原型/频率/新闻披露/传闻澄清」各行，本表按细分功能记录，不再用汇总行 | — |
| 宏观、关系网络、企业 | 见上文「宏观潜状态/关系图/财报/行业联动/企业级事件」各行，本表按细分功能记录，不再用汇总行 | — |

## 阶段门禁结果

阶段零：A2、A3、A7 最小版本通过，证据 `docs/evidence/phase0-gate.txt`。

阶段一：A1、A3、A5、A6、A7 通过；A2 沿用阶段零的百万条差分证据（撮合引擎本阶段未改）。
证据 `docs/evidence/phase1-gate.txt`。

## 预览

预览页包含：四市场指数与综合指数、同一市场三只股票走势、账本自检、政策利率、债券模型价与事件披露。

桌面「GFMS 预览」快捷方式会重新生成并打开 `docs/preview/index.html`。
页面数据来自本机真实无头运行（A 股式规则集、60 个交易日），不是演示数据。

## 未决问题

- （已解决 2026-12-09）仓库已初始化并完成首个提交（tag v0.1.0），此后有版本历史可回退；此前确实长期无 git（2026-12-04 体检发现）。
- 阶段二之前是否补 SQLite 与快照恢复，还是等阶段五多市场时一起做（见 `docs/spec-issues.md` 第 1 条）。
- 日本与欧洲规则集的报价单位分档、涨跌幅分档必须核验原始规则，当前是保守简化。
- 自成交防范“撤挂单方”是否需要改为可配置策略。
- 课堂“每人独立世界线”、多人联网部署、是否需要完全虚构国家的内容包，仍按任务书列为待确认。

## 下一步

1. 核验日本、欧洲规则与中国、日本休市日，替换“待确认”标记。
2. 把财报拆到个股，配合行业与指数做真正的横截面。
3. 继续校准杠杆效应与量价关系。
4. 补课堂界面与评分。
