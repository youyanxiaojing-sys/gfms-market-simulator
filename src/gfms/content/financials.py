"""公司级财报：确定性生成，可复现，用于教学阅读而不是投资决策。"""
from __future__ import annotations

import hashlib

SHARES = 100_000_000


def quarterly_reports(stock: str, fundamental: int, day_index: int, count: int = 4) -> list[dict]:
    """按季度生成营收、净利、EPS、毛利率与现金流；同一公司同一季度永远一致。"""
    quarter_now = day_index // 60
    rows = []
    for offset in range(count - 1, -1, -1):
        quarter = quarter_now - offset
        digest = hashlib.blake2b(f"{stock}:{quarter}".encode(), digest_size=8).digest()
        raw = int.from_bytes(digest[:2], "big")
        swing = (raw % 2001 - 1000) / 1000.0          # -1.0 .. 1.0
        eps = max(0.01, fundamental / 10_000 * 0.8 * (1 + swing * 0.25))
        profit = eps * SHARES
        margin = 18 + (raw >> 3) % 22                  # 18% .. 39%
        revenue = profit / (margin / 100)
        cash = profit * (0.8 + ((raw >> 5) % 60) / 100)
        year = 2026 + quarter // 4
        rows.append({
            "quarter": f"{year}Q{quarter % 4 + 1}",
            "revenue": round(revenue, 2),
            "net_profit": round(profit, 2),
            "eps": round(eps, 3),
            "gross_margin_pct": round(margin, 1),
            "operating_cash": round(cash, 2),
        })
    return rows
