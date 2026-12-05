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


def test_trade_surplus_strengthens_currency() -> None:
    surplus = MacroState(trade_balance_bps=800, policy_rate_bps=200, neutral_rate_bps=200)
    deficit = MacroState(trade_balance_bps=-800, policy_rate_bps=200, neutral_rate_bps=200)
    for _ in range(10):
        surplus.step(0)
        deficit.step(0)
    assert surplus.fx_index > deficit.fx_index


def test_fiscal_deficit_widens_in_recession() -> None:
    recession = MacroState(output_gap_bps=-800)
    boom = MacroState(output_gap_bps=400)
    for _ in range(10):
        recession.step(0)
        boom.step(0)
    assert recession.fiscal_deficit_bps > boom.fiscal_deficit_bps
