from calc import median


def test_median_odd() -> None:
    assert median([3.0, 1.0, 2.0]) == 2.0


def test_median_even() -> None:
    assert median([4.0, 1.0, 3.0, 2.0]) == 2.5


def test_median_empty() -> None:
    assert median([]) == 0.0
