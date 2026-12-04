from gfms.core.eventstats import frequency


def test_frequency_counts_levels_and_share() -> None:
    history = [
        {"level": 2}, {"level": 2}, {"level": 2}, {"level": 3},
    ]
    result = frequency(history, days=10)
    assert result["total"] == 4
    assert result["by_level"] == {"2": 3, "3": 1}
    assert abs(result["low_level_share"] - 0.75) < 1e-9
    assert abs(result["per_day"] - 0.4) < 1e-9


def test_empty_history_is_safe() -> None:
    assert frequency([], days=5)["low_level_share"] == 0.0
