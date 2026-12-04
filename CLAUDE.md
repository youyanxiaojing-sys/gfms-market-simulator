# GFMS · Claude Code 入口

完整协作规则见 `AGENTS.md`。本文件只列 Claude Code 侧必须知道的事。

## 开工顺序

1. `AGENTS.md`
2. `docs/TASKBOOK.md` 第二部分与第十三部分
3. `docs/STATE.md`

## 常用命令

```bash
python -m pytest                    # 全部测试（默认约一分钟）
python -m pytest --run-nightly      # 含百万条命令差分长测
python scripts/phase0_gate.py       # 阶段门禁，输出 docs/evidence/
```

依赖：Python ≥ 3.11、NumPy ≥ 2.0；开发期另需 pytest、hypothesis。

## 当前阶段

阶段零已完成。阶段一的规则集、日历与时区、时间控制、费用税与 T+1 已通过门禁，
只剩最小交互终端与管理员命令行。汇报见 `docs/REPORT-phase1.md`，证据见 `docs/evidence/`。

## 动手前的自检

- 这个改动服务于哪条主线？
- 碰不碰不变量？碰了就写 ADR。
- 有没有对应的测试？没有就先写。
- 会不会破坏确定性（浮点、无序遍历、墙钟、全局随机）？
