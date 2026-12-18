from calc import mean


def test_mean_of_empty_list_is_zero() -> None:
    # The fix for the historical regression: a single-pass rewrite dropped this case.
    assert mean([]) == 0.0


def test_mean_still_correct() -> None:
    assert mean([2.0, 4.0]) == 3.0
