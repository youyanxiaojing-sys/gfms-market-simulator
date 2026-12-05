from gfms.core.macro import MacroState


def test_credit_conditions_move_output_gap() -> None:
    loose = MacroState(credit_growth_bps=1_500)
    tight = MacroState(credit_growth_bps=-200)
    for _ in range(20):
        loose.step(0)
        tight.step(0)
    assert loose.output_gap_bps > tight.output_gap_bps


def test_policy_rate_still_drives_credit_growth() -> None:
    state = MacroState(policy_rate_bps=1000, neutral_rate_bps=200)
    before = state.credit_growth_bps
    for _ in range(10):
        state.step(0)
    assert state.credit_growth_bps < before
