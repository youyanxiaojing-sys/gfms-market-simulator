# 不变量与测试的对应表

任务书第二部分要求：每条不变量必须对应至少一项自动化检查，违反时大声失败。
本表随阶段推进更新，状态一栏遵循五态：未开始 / 仅骨架 / 部分实现 / 已实现未验证 / 已验证。

| 编号 | 不变量 | 当前执行方式 | 对应测试 | 状态 |
| --- | --- | --- | --- | --- |
| I1 | 单一真相源 | 世界状态由 `World` 持有；账本余额、订单簿、摘要都从它派生，没有反向写入通道 | 结构约束，尚无专项测试（新闻与界面未实现） | 部分实现 |
| I2 | 价格只来自撮合 | `OrderBook` 只在成交时写 `_last_price`；世界不写价格；规则集只做进场前校验 | `test_world.py::test_last_price_only_comes_from_trades`、`test_matching.py::test_book_never_crosses`、`test_market.py::test_a1_player_buys_partially_cancels_and_sells` | 已验证 |
| I3 | 账本守恒 | 每笔过账按记账单元校验借贷平衡、负余额、整数金额；账本无写余额接口；费用与税按规则集过账 | `test_ledger.py` 全部、`test_world.py::test_world_conserves_every_unit`、`test_market.py::test_long_run_conserves_and_charges_fees`、门禁 A3 | 已验证 |
| I4 | 确定性 | 命名随机流、整数状态、规范编码、只向前时钟、确定性调度；时间控制命令不改变状态转移 | `test_determinism.py` 全部、`test_digest.py`、`test_timecontrol.py`、门禁 A5/A7 | 已验证（阶段一范围） |
| I5 | 因果可溯 | 每笔过账带 `cause` 与幂等键；订单带 `client_order_id`；尚未建立因果指针图 | 无专项测试 | 部分实现 |
| I6 | 信息不穿越 | 尚未实现信息披露与可见范围 | 无 | 未开始 |
| I7 | 运行期零联网 | 代码不引入任何网络依赖；门禁可断网运行 | 无自动化断网测试（任务书 A17 在阶段七） | 部分实现 |
| I8 | 单写者 | 内核单线程；外部命令用 `client_order_id` 幂等去重；尚未做命令队列 | `test_matching.py::test_duplicate_client_order_id_rejected`、`test_ledger.py::test_idempotent_replay_does_not_double_apply` | 部分实现 |
| I9 | 时间只向前 | `Clock` 拒绝回退；调度器只按时间正序弹出；向前跳转逐日完整模拟 | `test_clock_and_scheduler.py::test_clock_only_moves_forward`、`test_timecontrol.py::test_jump_forward_runs_every_intermediate_day` | 已验证 |
| I10 | 虚构隔离 | 阶段零只有虚构代码 `GFX` 与虚构代理，无真实机构或人物 | 结构约束 | 部分实现 |
| I11 | 确定性程序与 AI 分离 | 代码中没有任何模型调用 | 结构约束 | 部分实现 |
| I12 | 不得虚假完成 | `docs/STATE.md` 按五态记录每个功能与证据 | 人工审查 | 已验证 |

## 已知缺口

- I5 需要一张真正的因果指针表，等事件系统落地后补齐。
- I6 的“公布时间不晚于当前模拟时间”需要信息发布系统，阶段三实现。
- I7 的断网证据在阶段七用 A17 补齐。
- I8 的命令队列与接口层在阶段一引入，届时补幂等与队列顺序测试。

缺口都记录在 `docs/risks.md`，不允许悄悄当成已完成。
