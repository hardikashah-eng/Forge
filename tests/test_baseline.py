import pytest

from forge.baseline import PrResult, _spearman, ranking


def _r(commit: str, score: int | None, fps: list[str]) -> PrResult:
    return PrResult(
        project="p",
        commit=commit,
        pr="",
        title="t",
        files_changed=1,
        lines_changed=1,
        score=score,
        gate="pass",
        defects=0,
        hygiene=0,
        cosmetic=0,
        top_codes="",
        incomplete=0,
        fingerprints=fps,
    )


def test_ranking_is_total_and_stable() -> None:
    rows = [_r("b", 90, ["x"]), _r("a", 90, ["x"]), _r("c", None, ["x"]), _r("d", 100, ["x"])]
    assert ranking(rows) == ["d", "a", "b", "c"]
    assert ranking(list(reversed(rows))) == ranking(rows)


def test_reproducible_needs_identical_fingerprints() -> None:
    assert _r("a", 1, ["x", "x", "x"]).reproducible
    assert not _r("a", 1, ["x", "y", "x"]).reproducible


def test_spearman() -> None:
    assert _spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert _spearman([1, 2, 3, 4], [40, 30, 20, 10]) == pytest.approx(-1.0)
    assert _spearman([1, 1, 1], [1, 2, 3]) is None
