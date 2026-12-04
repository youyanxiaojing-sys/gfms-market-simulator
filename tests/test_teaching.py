from gfms.content.scenarios import SCENARIOS
from gfms.lab.teaching import luck_and_skill, monte_carlo, percentile_of, scenario_catalog


def test_monte_carlo_is_deterministic() -> None:
    first = monte_carlo(5, 40)
    second = monte_carlo(5, 40)
    assert first["runs"] == second["runs"]
    assert first["mean"] == second["mean"]
    assert first["min"] <= first["mean"] <= first["max"]


def test_percentile_ordering() -> None:
    distribution = [0.1, 0.2, 0.3, 0.4]
    assert percentile_of(0.05, distribution) == 0.0
    assert percentile_of(0.5, distribution) == 100.0
    assert percentile_of(0.25, distribution) == 50.0


def test_luck_and_skill_reports_percentile() -> None:
    result = luck_and_skill(0.0, seed_count=5, days=40)
    assert 0 <= result["percentile"] <= 100
    assert result["samples"] == 5


def test_scenario_catalog_has_twelve_entries() -> None:
    catalog = scenario_catalog()
    assert len(catalog) == 12
    assert all(item["questions"] and item["indicators"] for item in catalog)
    assert len(SCENARIOS) == 12
