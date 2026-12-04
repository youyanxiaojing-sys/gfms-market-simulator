import pytest

from gfms.core.errors import InvariantViolation, RejectedCommand
from gfms.core.ledger import AccountType, Ledger


def make_ledger() -> tuple[Ledger, int, int, int]:
    ledger = Ledger()
    central = ledger.create_account("world:central", AccountType.EQUITY, "CNY", "货币发行", allow_negative=True)
    alice = ledger.create_account("alice", AccountType.ASSET, "CNY", "可用资金")
    bob = ledger.create_account("bob", AccountType.ASSET, "CNY", "可用资金")
    ledger.post(
        "genesis",
        [(central, -10_000), (alice, 10_000)],
        sim_ms=0,
        cause="创世",
        idempotency_key="genesis",
    )
    return ledger, central, alice, bob


def test_balanced_posting_applies() -> None:
    ledger, _, alice, bob = make_ledger()
    ledger.post("trade", [(alice, -300), (bob, 300)], sim_ms=1, cause="成交", idempotency_key="t1")
    assert ledger.balance(alice) == 9_700
    assert ledger.balance(bob) == 300
    ledger.assert_invariants()


def test_unbalanced_posting_is_rejected_loudly() -> None:
    ledger, _, alice, bob = make_ledger()
    with pytest.raises(InvariantViolation) as exc:
        ledger.post("trade", [(alice, -300), (bob, 299)], sim_ms=1, cause="成交", idempotency_key="t1")
    assert exc.value.invariant == "I3"
    assert ledger.balance(alice) == 10_000


def test_negative_balance_blocked() -> None:
    ledger, _, alice, bob = make_ledger()
    with pytest.raises(InvariantViolation) as exc:
        ledger.post("trade", [(alice, -10_001), (bob, 10_001)], sim_ms=1, cause="成交", idempotency_key="t1")
    assert exc.value.invariant == "I3"


def test_allow_negative_account_can_go_negative() -> None:
    ledger, central, alice, _ = make_ledger()
    ledger.post("issue", [(central, -500), (alice, 500)], sim_ms=1, cause="再发行", idempotency_key="t2")
    assert ledger.balance(central) == -10_500


def test_idempotent_replay_does_not_double_apply() -> None:
    ledger, _, alice, bob = make_ledger()
    first = ledger.post("trade", [(alice, -300), (bob, 300)], sim_ms=1, cause="成交", idempotency_key="t1")
    second = ledger.post("trade", [(alice, -300), (bob, 300)], sim_ms=1, cause="成交", idempotency_key="t1")
    assert first.id == second.id
    assert ledger.balance(alice) == 9_700
    assert len(ledger.journal()) == 2  # 创世 + 一笔


def test_same_key_different_content_is_rejected() -> None:
    ledger, _, alice, bob = make_ledger()
    ledger.post("trade", [(alice, -300), (bob, 300)], sim_ms=1, cause="成交", idempotency_key="t1")
    with pytest.raises(RejectedCommand):
        ledger.post("other", [(alice, -300), (bob, 300)], sim_ms=1, cause="别的", idempotency_key="t1")


def test_journal_hash_chain_links_transactions() -> None:
    ledger, _, alice, bob = make_ledger()
    ledger.post("trade", [(alice, -300), (bob, 300)], sim_ms=1, cause="成交", idempotency_key="t1")
    ledger.post("trade", [(bob, -100), (alice, 100)], sim_ms=2, cause="成交", idempotency_key="t2")
    journal = ledger.journal()
    for previous, current in zip(journal, journal[1:]):
        assert current.prev_hash == previous.hash
    assert ledger.head_hash == journal[-1].hash


def test_float_amount_refused() -> None:
    ledger, _, alice, bob = make_ledger()
    with pytest.raises(InvariantViolation):
        ledger.post("trade", [(alice, -3.5), (bob, 3.5)], sim_ms=1, cause="成交", idempotency_key="t1")  # type: ignore[list-item]


def test_security_unit_balances_to_zero() -> None:
    ledger = Ledger()
    issuer = ledger.create_account("issuer", AccountType.EQUITY, "SEC:GFX", "发行", allow_negative=True)
    holder = ledger.create_account("holder", AccountType.ASSET, "SEC:GFX", "持股")
    ledger.post("issuance", [(issuer, -1000), (holder, 1000)], sim_ms=0, cause="发行", idempotency_key="i1")
    assert ledger.unit_totals()["SEC:GFX"] == 0
    ledger.assert_invariants()
