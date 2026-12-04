from gfms.core.riskstats import correlation, matrix, rolling_vol_bps


def test_rolling_vol_is_zero_for_flat_series() -> None:
    assert rolling_vol_bps([10_000] * 30, 20) == 0


def test_correlation_of_identical_series_is_one() -> None:
    series = [10_000, 10_100, 9_900, 10_050, 10_200, 10_150, 10_300]
    assert abs(correlation(series, series, 6) - 1.0) < 1e-9


def test_correlation_of_mirrored_returns_is_minus_one() -> None:
    factors = (1.01, 1.02, 0.99, 1.03)
    up = [10_000]
    down = [10_000]
    for factor in factors:
        up.append(int(up[-1] * factor))
        down.append(int(down[-1] * (2 - factor)))
    assert correlation(up, down, 4) < -0.95


def test_matrix_reports_pairs_and_vols() -> None:
    result = matrix({"A": [10_000, 10_100, 10_050], "B": [10_000, 9_900, 9_950]}, window=2)
    assert set(result["volatility_bps"]) == {"A", "B"}
    assert result["correlations"] and result["correlations"][0]["a"] == "A"
