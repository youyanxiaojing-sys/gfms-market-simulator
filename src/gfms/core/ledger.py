"""复式账本。

I3：所有资金与证券的变动必须通过复式记账过账完成，每个记账单元上借贷平衡。
金额用整数最小单位，数量用整数股；禁止浮点数。任何人不得直接改写余额。

记账单元（unit）既可以是货币代码（"CNY"），也可以是证券（"SEC:GFX"），
这样“证券持有总量等于发行量”与“每种货币借贷平衡”用同一条约束表达：
任意 unit 上所有账户余额之和恒为零。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import Enum

from .digest import encode_canonical
from .errors import InvariantViolation, RejectedCommand


class AccountType(str, Enum):
    ASSET = "asset"
    LIABILITY = "liability"
    EQUITY = "equity"
    CLEARING = "clearing"


@dataclass(frozen=True, slots=True)
class Account:
    id: int
    owner: str
    type: AccountType
    unit: str
    label: str
    allow_negative: bool = False


@dataclass(frozen=True, slots=True)
class Posting:
    account_id: int
    amount: int


@dataclass(frozen=True, slots=True)
class Transaction:
    id: int
    kind: str
    sim_ms: int
    cause: str
    postings: tuple[Posting, ...]
    idempotency_key: str
    prev_hash: str
    hash: str


def _txn_hash(
    txn_id: int,
    kind: str,
    sim_ms: int,
    cause: str,
    postings: tuple[Posting, ...],
    idempotency_key: str,
    prev_hash: str,
) -> str:
    body = {
        "id": txn_id,
        "kind": kind,
        "sim_ms": sim_ms,
        "cause": cause,
        "postings": [[p.account_id, p.amount] for p in postings],
        "key": idempotency_key,
        "prev": prev_hash,
    }
    return hashlib.blake2b(encode_canonical(body), digest_size=32).hexdigest()


class Ledger:
    """只追加的复式账本。"""

    def __init__(self) -> None:
        self._accounts: dict[int, Account] = {}
        self._balances: dict[int, int] = {}
        self._journal: list[Transaction] = []
        self._by_key: dict[str, Transaction] = {}
        self._next_account_id = 1
        self._next_txn_id = 1
        self._head = "0" * 64
        # 过账时增量维护每个单元的合计，收盘自检不再全表重扫。
        self._unit_totals: dict[str, int] = {}

    # ---------- 账户 ----------

    def create_account(
        self,
        owner: str,
        account_type: AccountType,
        unit: str,
        label: str = "",
        allow_negative: bool = False,
    ) -> int:
        if not owner or not unit:
            raise ValueError("账户必须指定 owner 与 unit")
        account_id = self._next_account_id
        self._next_account_id += 1
        self._accounts[account_id] = Account(
            id=account_id,
            owner=str(owner),
            type=AccountType(account_type),
            unit=str(unit),
            label=str(label),
            allow_negative=bool(allow_negative),
        )
        self._balances[account_id] = 0
        self._unit_totals[unit] = self._unit_totals.get(unit, 0)
        return account_id

    def account(self, account_id: int) -> Account:
        try:
            return self._accounts[account_id]
        except KeyError as exc:
            raise RejectedCommand(f"账户不存在：{account_id}") from exc

    def balance(self, account_id: int) -> int:
        try:
            return self._balances[account_id]
        except KeyError as exc:
            raise RejectedCommand(f"账户不存在：{account_id}") from exc

    def accounts(self) -> tuple[Account, ...]:
        return tuple(self._accounts[i] for i in sorted(self._accounts))

    def compact(self, keep: int = 8_000) -> int:
        """裁掉较早的分录，只保留最近 keep 笔。

        余额（_balances）、单元合计（_unit_totals）、幂等索引都不受影响，
        账本自检照常按合计判定。目的是避免完整状态快照随交易天数无限膨胀
        （此前 185 个交易日把单市场账本撑到 70 MB，一天写盘 78 MB）。
        """
        if keep <= 0 or len(self._journal) <= keep:
            return 0
        dropped = len(self._journal) - keep
        self._journal = self._journal[-keep:]
        self._by_key = {txn.idempotency_key: txn for txn in self._journal}
        return dropped

    # ---------- 过账 ----------

    def post(
        self,
        kind: str,
        postings: list[tuple[int, int]] | tuple[tuple[int, int], ...],
        *,
        sim_ms: int,
        cause: str,
        idempotency_key: str,
    ) -> Transaction:
        if not idempotency_key:
            raise ValueError("每笔过账必须带幂等键")
        existing = self._by_key.get(idempotency_key)
        if existing is not None:
            if existing.kind != kind or existing.cause != cause:
                raise RejectedCommand(f"幂等键重复但内容不一致：{idempotency_key}")
            return existing

        if not postings:
            raise RejectedCommand("过账不能为空")

        normalized: list[Posting] = []
        for account_id, amount in postings:
            acct = self.account(int(account_id))
            if isinstance(amount, bool) or not isinstance(amount, int):
                raise InvariantViolation("I3", "过账金额必须是整数", account=acct.id, amount=amount)
            if amount == 0:
                raise RejectedCommand("过账金额不能为零")
            normalized.append(Posting(acct.id, int(amount)))
        normalized.sort(key=lambda p: p.account_id)

        per_unit: dict[str, int] = {}
        by_account: dict[int, int] = {}
        for posting in normalized:
            acct = self._accounts[posting.account_id]
            per_unit[acct.unit] = per_unit.get(acct.unit, 0) + posting.amount
            by_account[posting.account_id] = by_account.get(posting.account_id, 0) + posting.amount
        for unit in sorted(per_unit):
            if per_unit[unit] != 0:
                raise InvariantViolation(
                    "I3",
                    "过账在记账单元上借贷不平衡",
                    unit=unit,
                    imbalance=per_unit[unit],
                    kind=kind,
                )

        for account_id in sorted(by_account):
            acct = self._accounts[account_id]
            new_balance = self._balances[account_id] + by_account[account_id]
            if new_balance < 0 and not acct.allow_negative:
                raise InvariantViolation(
                    "I3",
                    "账户出现无法解释的负余额",
                    account=account_id,
                    owner=acct.owner,
                    unit=acct.unit,
                    balance=self._balances[account_id],
                    delta=by_account[account_id],
                    kind=kind,
                )

        txn_id = self._next_txn_id
        self._next_txn_id += 1
        postings_tuple = tuple(normalized)
        txn = Transaction(
            id=txn_id,
            kind=str(kind),
            sim_ms=int(sim_ms),
            cause=str(cause),
            postings=postings_tuple,
            idempotency_key=str(idempotency_key),
            prev_hash=self._head,
            hash=_txn_hash(
                txn_id, str(kind), int(sim_ms), str(cause), postings_tuple, str(idempotency_key), self._head
            ),
        )

        for account_id in sorted(by_account):
            self._balances[account_id] += by_account[account_id]
            unit = self._accounts[account_id].unit
            self._unit_totals[unit] = self._unit_totals.get(unit, 0) + by_account[account_id]
        self._journal.append(txn)
        self._by_key[txn.idempotency_key] = txn
        self._head = txn.hash
        return txn

    def transfer(
        self,
        from_account: int,
        to_account: int,
        amount: int,
        *,
        kind: str,
        sim_ms: int,
        cause: str,
        idempotency_key: str,
    ) -> Transaction:
        """同一记账单元内的两腿转账。"""
        if amount <= 0:
            raise RejectedCommand("转账金额必须为正")
        if self.account(from_account).unit != self.account(to_account).unit:
            raise RejectedCommand("跨记账单元转账必须显式使用四腿过账")
        return self.post(
            kind,
            [(from_account, -abs(int(amount))), (to_account, abs(int(amount)))],
            sim_ms=sim_ms,
            cause=cause,
            idempotency_key=idempotency_key,
        )

    # ---------- 查询与不变量 ----------

    @property
    def head_hash(self) -> str:
        return self._head

    def journal(self) -> tuple[Transaction, ...]:
        return tuple(self._journal)

    def transaction(self, txn_id: int) -> Transaction:
        return self._journal[txn_id - 1]

    def unit_totals(self) -> dict[str, int]:
        return dict(self._unit_totals)

    def assert_invariants(self) -> None:
        """A3：任意时刻每个记账单元借贷平衡，且余额非负规则成立。"""
        totals = self._unit_totals
        for unit in sorted(totals):
            total = totals[unit]
            if total != 0:
                raise InvariantViolation("I3", "记账单元余额总和不平衡", unit=unit, total=total)
        for account_id in sorted(self._accounts):
            acct = self._accounts[account_id]
            if self._balances[account_id] < 0 and not acct.allow_negative:
                raise InvariantViolation(
                    "I3", "存在无法解释的负余额", account=account_id, balance=self._balances[account_id]
                )

    def balances_digest_state(self) -> dict[str, int]:
        return {str(account_id): self._balances[account_id] for account_id in sorted(self._balances)}
