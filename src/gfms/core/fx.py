"""外汇：首期是模型价格，带确定性演化与点差，换汇走清算账户过账。

任务书 6.7：换汇按模拟汇率加点差执行，并过账到“世界换汇清算账户”。
汇率用百万分之一的整数表示（rate_e6），禁浮点。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .ledger import Ledger


@dataclass(slots=True)
class FxModel:
    rates_e6: dict[tuple[str, str], int] = field(default_factory=dict)
    max_daily_move_bps: int = 50

    def set_rate(self, base: str, quote: str, rate_e6: int) -> None:
        if rate_e6 <= 0:
            raise ValueError("汇率必须为正")
        self.rates_e6[(base, quote)] = int(rate_e6)
        self.rates_e6[(quote, base)] = 1_000_000 * 1_000_000 // int(rate_e6)

    def rate(self, base: str, quote: str) -> int:
        try:
            return self.rates_e6[(base, quote)]
        except KeyError as exc:
            raise KeyError(f"没有 {base}/{quote} 的汇率") from exc

    def advance(self, base: str, quote: str, shock_bps: int) -> int:
        """按基点冲击推进汇率，单日幅度受限，返回新汇率。"""
        bounded = max(-self.max_daily_move_bps, min(self.max_daily_move_bps, int(shock_bps)))
        current = self.rate(base, quote)
        updated = max(1, current * (10_000 + bounded) // 10_000)
        self.set_rate(base, quote, updated)
        return updated


def convert(
    ledger: Ledger,
    *,
    source_account: int,
    target_account: int,
    source_clearing: int,
    target_clearing: int,
    fee_account: int | None,
    amount: int,
    rate_e6: int,
    spread_bps: int,
    sim_ms: int,
    idempotency_key: str,
) -> int:
    """把 amount（源币种最小单位）换成目标币种，返回到账金额。"""
    if amount <= 0:
        raise ValueError("换汇金额必须为正")
    if rate_e6 <= 0:
        raise ValueError("汇率必须为正")
    gross = amount * rate_e6 // 1_000_000
    fee = gross * max(0, int(spread_bps)) // 10_000
    received = gross - fee
    if received <= 0:
        raise ValueError("换汇金额过小，点差后不足一个最小单位")

    source_unit = ledger.account(source_account).unit
    target_unit = ledger.account(target_account).unit
    if ledger.account(source_clearing).unit != source_unit:
        raise ValueError("源清算账户币种不匹配")
    if ledger.account(target_clearing).unit != target_unit:
        raise ValueError("目标清算账户币种不匹配")

    ledger.post(
        "fx_source",
        [(source_account, -amount), (source_clearing, amount)],
        sim_ms=sim_ms,
        cause="换汇：付出源币种",
        idempotency_key=f"{idempotency_key}:src",
    )
    postings = [(target_clearing, -gross), (target_account, received)]
    if fee and fee_account is not None:
        postings.append((fee_account, fee))
    elif fee:
        postings[1] = (target_account, gross)
        received = gross
    ledger.post(
        "fx_target",
        postings,
        sim_ms=sim_ms,
        cause="换汇：收到目标币种",
        idempotency_key=f"{idempotency_key}:dst",
    )
    return received
