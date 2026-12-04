"""跑有加息与无加息对照实验并导出报告。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gfms.lab.experiment import run_experiment, summarise_text, write_report  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    scenarios = {
        "baseline": {},
        "rate_hike": {"policy_rate_bps": 800},
        "no_events": {"disabled_prototypes": ("supply_shock", "demand_boom", "policy_tightening")},
    }
    result = run_experiment(scenarios, seeds=(1, 2, 3, 4, 5), days=250)
    out_dir = ROOT / "docs" / "evidence"
    write_report(result, out_dir / "experiment.json")
    text = summarise_text(result)
    print(text)
    (out_dir / "experiment.txt").write_text(text, encoding="utf-8")
    print(f"已写入 {out_dir / 'experiment.txt'} 与 experiment.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
