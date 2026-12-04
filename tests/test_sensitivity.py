from gfms.lab.sensitivity import divergence_flags, summarise, sweep


def test_sweep_is_deterministic_and_bounded() -> None:
    first = sweep(mm_spreads=(50, 100), event_rates=(50,), seeds=(1,), days=30)
    second = sweep(mm_spreads=(50, 100), event_rates=(50,), seeds=(1,), days=30)
    assert first == second
    assert divergence_flags(first) == []
    summary = summarise(first)
    assert len(summary) == 2


def test_wide_spread_produces_fewer_trades() -> None:
    narrow = sweep(mm_spreads=(50,), event_rates=(100,), seeds=(1,), days=60)[0]["trades"]
    wide = sweep(mm_spreads=(300,), event_rates=(100,), seeds=(1,), days=60)[0]["trades"]
    assert wide <= narrow
