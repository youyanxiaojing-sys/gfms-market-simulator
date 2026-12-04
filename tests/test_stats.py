import math

from gfms.core.stats import (
    autocorrelation,
    daily_returns,
    excess_kurtosis,
    typical_facts,
)


def test_daily_returns_from_closes() -> None:
    returns = daily_returns([100, 110, 99])
    assert len(returns) == 2
    assert math.isclose(returns[0], 0.1) and math.isclose(returns[1], -0.1)


def test_constant_series_has_zero_kurtosis_and_autocorrelation() -> None:
    values = [0.01] * 20
    assert excess_kurtosis(values) == 0.0
    assert autocorrelation(values, 1) == 0.0


def test_fat_tailed_series_has_positive_excess_kurtosis() -> None:
    values = [0.0] * 98 + [0.2, -0.2]
    assert excess_kurtosis(values) > 1.0


def test_typical_facts_reports_all_keys() -> None:
    closes = [10_000, 10_100, 10_050, 10_300, 10_200, 10_400, 10_350, 10_500]
    volumes = [100, 120, 90, 150, 130, 160, 110, 140]
    facts = typical_facts(closes, volumes)
    assert set(facts) == {
        "days",
        "kurtosis",
        "return_acf1",
        "abs_return_acf1",
        "leverage",
        "volume_vol_corr",
        "squared_acf_1_10",
    }
    assert facts["days"] == 7.0
