from gfms.core import ruleset as rs


def test_cn_price_band_is_ten_percent_and_tick_aligned() -> None:
    low, high = rs.CN.price_band(10_000)
    assert low == 9_000
    assert high == 11_000
    assert low % rs.CN.tick_size == 0 and high % rs.CN.tick_size == 0


def test_us_has_no_price_limit() -> None:
    low, high = rs.US.price_band(10_000)
    assert low == 0
    assert high > 10_000_000


def test_lot_and_tick_validation() -> None:
    assert rs.CN.is_valid_quantity(300)
    assert not rs.CN.is_valid_quantity(150)
    assert not rs.CN.is_valid_quantity(0)
    assert rs.US.is_valid_quantity(1)
    assert rs.CN.is_valid_price(10_001)
    assert rs.CN.is_valid_price(9_999)
    assert not rs.CN.is_valid_price(0)


def test_cn_fees_apply_minimum_commission_and_sell_tax() -> None:
    fees = rs.CN.fees
    assert fees.commission(1_000_000) == 500        # 0.03% = 300 分，低于 5 元下限
    assert fees.commission(100_000_000) == 30_000   # 100 万元 * 0.03% = 300 元
    assert fees.sell_tax(1_000_000) == 500         # 0.05% 印花税
    assert fees.sell_tax(0) == 0


def test_four_rulesets_are_distinct() -> None:
    assert set(rs.RULESETS) == {"US", "CN", "JP", "EU"}
    assert rs.CN.t_plus_one and not rs.US.t_plus_one
    assert rs.CN.lot_size == 100 and rs.US.lot_size == 1
    assert rs.CN.price_limit_bps == 1_000 and rs.US.price_limit_bps is None
