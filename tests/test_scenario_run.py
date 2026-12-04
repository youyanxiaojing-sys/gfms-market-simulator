from gfms.lab.scenario_run import catalog, run_scenario


def test_every_scenario_runs_deterministically() -> None:
    for key in catalog():
        first = run_scenario(key, seed=1, days=20)
        second = run_scenario(key, seed=1, days=20)
        assert first["digest_head"] == second["digest_head"], key
        assert first["questions"], key


def test_scenario_shapes_are_reported() -> None:
    result = run_scenario("rate_hike", seed=2, days=30)
    assert result["preset"] == "turbulent"
    assert set(result) >= {"return_bps", "trades", "news", "digest_head"}
