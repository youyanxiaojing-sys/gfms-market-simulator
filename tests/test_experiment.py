from gfms.lab.experiment import run_experiment, summarise_text


def test_experiment_is_deterministic_and_compares_scenarios() -> None:
    scenarios = {
        "baseline": {},
        "no_events": {"disabled_prototypes": ("supply_shock", "demand_boom", "policy_tightening")},
    }
    first = run_experiment(scenarios, seeds=(1, 2), days=60)
    second = run_experiment(scenarios, seeds=(1, 2), days=60)
    assert [row["digest_head"] for row in first["runs"]] == [row["digest_head"] for row in second["runs"]]
    assert set(first["summary"]) == {"baseline", "no_events"}
    assert len(first["runs"]) == 4
    text = summarise_text(first)
    assert "对照实验报告" in text and "baseline" in text and "no_events" in text


def test_high_rate_scenario_changes_returns() -> None:
    scenarios = {"low": {"policy_rate_bps": 100}, "high": {"policy_rate_bps": 900}}
    result = run_experiment(scenarios, seeds=(3,), days=60)
    assert result["runs"][0]["digest_head"] != result["runs"][1]["digest_head"]
