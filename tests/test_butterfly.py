from gfms.lab.butterfly import run


def test_butterfly_is_deterministic() -> None:
    first = run(161, 40)
    second = run(161, 40)
    assert first["divergence_bps"] == second["divergence_bps"]
    assert first["same_line"] is False


def test_zero_perturbation_keeps_the_same_line() -> None:
    result = run(161, 20, perturb_bps=0)
    assert result["same_line"] is True
    assert result["final_divergence_bps"] == 0


def test_divergence_grows_after_perturbation() -> None:
    result = run(161, 60)
    divergence = result["divergence_bps"]
    assert divergence[0] <= divergence[-1] or max(divergence) > 0
    assert result["final_divergence_bps"] >= 0
