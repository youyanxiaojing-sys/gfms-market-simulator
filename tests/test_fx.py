import pytest

from gfms.core.fx import FxModel, convert
from gfms.core.ledger import AccountType, Ledger


def build() -> tuple[Ledger, dict[str, int]]:
    ledger = Ledger()
    ids = {
        "eur": ledger.create_account("alice", AccountType.ASSET, "EUR", "欧元可用"),
        "usd": ledger.create_account("alice", AccountType.ASSET, "USD", "美元可用"),
        "eur_clear": ledger.create_account("world:fx", AccountType.CLEARING, "EUR", "换汇清算"),
        "usd_clear": ledger.create_account("world:fx", AccountType.CLEARING, "USD", "换汇清算", True),
        "fee": ledger.create_account("world:fees", AccountType.ASSET, "USD", "换汇点差"),
        "bank_eur": ledger.create_account("world:bank", AccountType.EQUITY, "EUR", "货币发行", True),
        "bank_usd": ledger.create_account("world:bank", AccountType.EQUITY, "USD", "货币发行", True),
    }
    ledger.post("genesis", [(ids["bank_eur"], -1_000_000), (ids["eur"], 1_000_000)], sim_ms=0, cause="创世", idempotency_key="g1")
    ledger.post("genesis", [(ids["bank_usd"], -1_000_000), (ids["usd"], 1_000_000)], sim_ms=0, cause="创世", idempotency_key="g2")
    return ledger, ids


def test_convert_moves_value_and_charges_spread() -> None:
    ledger, ids = build()
    received = convert(
        ledger,
        source_account=ids["eur"],
        target_account=ids["usd"],
        source_clearing=ids["eur_clear"],
        target_clearing=ids["usd_clear"],
        fee_account=ids["fee"],
        amount=100_000,
        rate_e6=1_080_000,
        spread_bps=10,
        sim_ms=1,
        idempotency_key="fx1",
    )
    assert received == 107_892
    assert ledger.balance(ids["eur"]) == 900_000
    assert ledger.balance(ids["usd"]) == 1_107_892
    assert ledger.balance(ids["fee"]) == 108
    assert ledger.unit_totals()["EUR"] == 0
    assert ledger.unit_totals()["USD"] == 0
    ledger.assert_invariants()


def test_rate_moves_are_bounded_and_invertible() -> None:
    model = FxModel()
    model.set_rate("EUR", "USD", 1_080_000)
    assert model.rate("USD", "EUR") == 925_925
    after = model.advance("EUR", "USD", 10_000)
    assert model.rate("EUR", "USD") == after
    assert after <= 1_080_000 * 10_050 // 10_000


def test_unknown_pair_raises() -> None:
    with pytest.raises(KeyError):
        FxModel().rate("EUR", "JPY")
