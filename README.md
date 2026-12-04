> 作者：YouXiuXiu ｜ 许可证：MIT

# GFMS 全球金融市场模拟器

离线运行、可复现的虚拟全球金融经济世界。价格由订单撮合产生，新闻与指标是世界状态的投影，
同一个种子与输入日志必须产生逐位相同的状态摘要序列。

当前进度：约 91%。A1–A22 验收 22/22 通过，详见 `docs/REPORT-current.md`。

## 快速开始

```bash
python -m pip install -e ".[dev]"
python -m pytest
python scripts/acceptance.py
python scripts/phase0_gate.py
```

运行一个单股票无头世界：

```bash
python -c "from gfms.lab.world import World; w=World(20261202); print(w.run(30)); print(w.summary())"
```

## 现在有什么

- 整数模拟时钟、命名随机数流、规范化状态摘要与摘要链、离散事件调度器
- 复式账本：多记账单元、借贷平衡、幂等过账、只追加且哈希互链的日志
- 限价订单簿：价格优先、时间优先、部分成交、撤单、市价单（带保护价）、自成交防范
- 四套规则集：美式、A 股式、日本式、欧式（交易单位、报价单位、涨跌幅、费用与税）
- 交易日历与时区：IANA 时区、夏令时边界、午休、节假日，超出覆盖年份直接报错
- 时间控制：暂停、单步、变速、向前跳转，逐日摘要与连续运行完全一致
- 结算：费用与税过账、T+1 待交收、部分成交按订单累计佣金
- 一只股票 + 十二个噪声代理的无头世界，逐日摘要链可复现
- 一百万条随机命令的撮合差分测试（与朴素参考实现逐事件一致）

## 预览与终端

- 双击桌面「GFMS 预览」：重新运行无头世界并打开 `docs/preview/index.html`。
- 双击桌面「GFMS 交易终端」：在 `http://127.0.0.1:8765/` 启动终端，可下单、撤单、推进交易日。
- 命令行等价：`python scripts/build_preview.py`、`python -m gfms.server.app`。
- 管理员命令行：`python scripts/admin.py --days 5`。

终端只监听本机回环地址，单线程处理请求，符合单写者约束。

## 文档

- `docs/TASKBOOK.md` 工程总任务书（唯一需求依据）
- `docs/ARCHITECTURE.md` 架构总览
- `docs/INVARIANTS.md` 不变量与测试的对应表
- `docs/STATE.md` 当前阶段与功能状态
- `docs/REPORT-phase0.md` 阶段零汇报
- `docs/REPORT-phase1.md` 阶段一汇报
- `wiki/` Pith 维护的项目知识库，`wiki-graph.html` 是关系图谱
- `docs/adr/` 架构决策记录
- `docs/risks.md` 风险登记
- `docs/assumptions.md` 事实、假设与待确认
