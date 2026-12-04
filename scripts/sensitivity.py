"""扫参数并写出敏感性报告。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gfms.lab.sensitivity import divergence_flags, summarise, sweep  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUT = ROOT / "docs" / "evidence" / "sensitivity.txt"


def main() -> int:
    results = sweep(mm_spreads=(50, 100, 200, 300), event_rates=(0, 100, 200), seeds=(1, 2, 3), days=120)
    summary = summarise(results)
    flags = divergence_flags(results)
    lines = ["GFMS 参数敏感性报告", "维度：做市价差系数 × 事件频率系数，三颗种子 × 120 个交易日", ""]
    for key in sorted(summary):
        item = summary[key]
        lines.append(f"{key}: 平均波动 {item['volatility_bps'] / 100:.2f}%  平均成交 {item['trades']:.0f} 笔")
    lines.append("")
    lines.append("发散检查：" + ("全部通过，没有价格非正、零成交或波动失控" if not flags else "；".join(flags)))
    text = "\n".join(lines) + "\n"
    print(text)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"已写入 {OUT}")
    return 1 if flags else 0


if __name__ == "__main__":
    raise SystemExit(main())
