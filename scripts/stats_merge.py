"""合并分片结果，按任务书接受带判定，写出最终报告。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTS = ROOT / "docs" / "evidence" / "parts"
OUT = ROOT / "docs" / "evidence" / "research-report.txt"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

KEYS = ["days", "kurtosis", "return_acf1", "abs_return_acf1", "squared_acf_1_10", "leverage", "volume_vol_corr"]
BANDS = [
    ("kurtosis", "超额峰度", ">", 1.0),
    ("return_acf1", "收益一阶自相关", "abs<", 0.1),
    ("squared_acf_1_10", "平方收益 1-10 阶自相关均值", ">", 0.05),
]


def main() -> int:
    rows: list[dict[str, float]] = []
    for path in sorted(PARTS.glob("part_*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    if not rows:
        print("没有分片结果")
        return 1
    rows.sort(key=lambda row: row["seed"])
    means = {key: sum(row[key] for row in rows) / len(rows) for key in KEYS}

    lines = [
        "GFMS 典型事实检验报告",
        f"样本：{len(rows)} 个种子 × 约 1250 个模拟交易日（任务书要求三十个种子 × 五个模拟年）",
        "规则集：CN  代理：16 个（噪声/趋势/价值/做市商/波动率目标/机构/量化）",
        "",
    ]
    for row in rows:
        lines.append(
            f"种子 {int(row['seed']):02d}: 天数 {int(row['days'])} 峰度 {row['kurtosis']:.2f} "
            f"收益自相关 {row['return_acf1']:+.3f} |收益|自相关 {row['abs_return_acf1']:+.3f} "
            f"平方收益自相关 {row['squared_acf_1_10']:+.3f} "
            f"杠杆 {row['leverage']:+.4f} 量价 {row['volume_vol_corr']:+.3f}"
        )
    lines.append("")
    lines.append("均值：" + "  ".join(f"{key} {means[key]:+.3f}" for key in KEYS))
    lines.append("")
    lines.append("接受带判定：")
    failed = False
    for key, label, op, threshold in BANDS:
        value = means[key]
        ok = value > threshold if op == ">" else abs(value) < threshold
        failed = failed or not ok
        lines.append(f"  {label}：均值 {value:+.3f}，要求 {op} {threshold}，{'通过' if ok else '未通过'}")
    lines.append("")
    lines.append(f"结论：{'三项全部通过' if not failed else '存在未通过项，不得申请阶段二门禁'}")
    text = "\n".join(lines) + "\n"
    OUT.write_text(text, encoding="utf-8")
    print(text)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
