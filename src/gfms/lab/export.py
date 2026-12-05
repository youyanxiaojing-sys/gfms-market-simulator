"""研究导出：CSV 与可复现包。

任务书 10.6：可复现包包含主种子、版本、配置、输入日志与摘要链；数据可导出为 CSV，
并附出处元数据。
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .market import MarketWorld

PACKAGE_VERSION = 1


def export_trades(world: MarketWorld, path: Path | str) -> int:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        [t.trade_id, t.ts, t.price, t.qty, t.buyer, t.seller]
        for t in world.trades
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["trade_id", "sim_ms", "price", "qty", "buyer", "seller"])
        writer.writerows(rows)
    return len(rows)


def export_trades_parquet(world: MarketWorld, path: Path | str) -> int:
    """成交明细导出为 Parquet；没有 pyarrow 时明确报错，不静默降级。"""
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as exc:  # pragma: no cover - 依赖缺失时给出明确指引
        raise RuntimeError("导出 Parquet 需要 pyarrow：pip install pyarrow") from exc
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.table({
        "trade_id": [t.trade_id for t in world.trades],
        "sim_ms": [t.ts for t in world.trades],
        "price": [t.price for t in world.trades],
        "qty": [t.qty for t in world.trades],
        "buyer": [t.buyer for t in world.trades],
        "seller": [t.seller for t in world.trades],
    })
    pq.write_table(table, path)
    return len(world.trades)


def reproducible_package(world: MarketWorld) -> dict[str, Any]:
    return {
        "package_version": PACKAGE_VERSION,
        "engine_version": "0.1.0",
        "seed": world.seed,
        "ruleset": world.ruleset.key,
        "stock": world.stock,
        "config": {
            "agent_count": len(world.agents()),
            "lot_size": world.ruleset.lot_size,
            "tick_size": world.ruleset.tick_size,
            "price_limit_bps": world.ruleset.price_limit_bps,
        },
        "digest_chain": world.chain.chain_hashes(),
        "daily_digests": world.chain.digests(),
        "trades": len(world.trades),
        "note": "同一引擎版本、内容包、配置、主种子与输入日志下，摘要链逐日一致。",
    }


def write_package(world: MarketWorld, path: Path | str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(reproducible_package(world), ensure_ascii=False, indent=2), encoding="utf-8")
    return path
