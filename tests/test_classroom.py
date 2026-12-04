from gfms.lab.classroom import buy_and_hold, luck_percentile, momentum, run_class, run_student


def test_classroom_is_deterministic() -> None:
    first = run_class(171, 40, {"a": buy_and_hold, "b": momentum})
    second = run_class(171, 40, {"a": buy_and_hold, "b": momentum})
    assert {k: (v.total_return, v.trades) for k, v in first.items()} == {
        k: (v.total_return, v.trades) for k, v in second.items()
    }


def test_students_get_independent_worlds() -> None:
    result = run_class(171, 40, {"a": buy_and_hold, "b": momentum})
    assert set(result) == {"a", "b"}
    assert result["a"].trades >= 1


def test_luck_percentile_in_range() -> None:
    result = run_student(171, 40, buy_and_hold)
    percentile = luck_percentile(171, 40, result, samples=4)
    assert 0 <= percentile <= 100
