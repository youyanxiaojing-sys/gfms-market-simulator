"""跑一段种子区间，把每个种子的典型事实追加成一行 JSON。

多进程池在这台机器上回传结果会卡住，改用多个独立进程分片，最可靠。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from research_report import run_seed  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    start = int(sys.argv[1])
    end = int(sys.argv[2])
    days = int(sys.argv[3])
    out = Path(sys.argv[4])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("", encoding="utf-8")
    for seed in range(start, end + 1):
        seed_id, facts = run_seed((seed, days))
        record = {"seed": seed_id, **facts}
        with out.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(f"分片 {out.name}: 种子 {seed_id} 完成", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
