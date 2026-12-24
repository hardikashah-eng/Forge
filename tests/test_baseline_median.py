"""The baseline report's "Median score" column is the median (``baseline.write_report``).

Before, it took ``scored[len // 2]``: for an even number of scored PRs (the default
``--count`` is 20) that is the upper of the two middle scores, not their midpoint, so a
project scoring 40 and 100 showed a median of 100.
"""

from pathlib import Path

from forge.baseline import PrResult, write_report


def _r(project: str, commit: str, score: int | None) -> PrResult:
    return PrResult(
        project=project,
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
        fingerprints=["x"],
    )


def _medians(tmp_path: Path, results: list[PrResult]) -> dict[str, str]:
    text = write_report(results, 1, tmp_path).read_text(encoding="utf-8")
    summary = text.split("## Every PR")[0]
    rows = [line.split("|") for line in summary.splitlines() if line.startswith("| p")]
    return {cells[1].strip(): cells[7].strip() for cells in rows}


def test_an_even_count_takes_the_midpoint_of_the_two_middle_scores(tmp_path: Path) -> None:
    rows = [_r("p1", "a", 40), _r("p1", "b", 100)]
    assert _medians(tmp_path, rows) == {"p1": "70"}


def test_a_half_point_median_is_shown_as_such(tmp_path: Path) -> None:
    rows = [_r("p2", c, s) for c, s in zip("abcd", [100, 90, 85, 60], strict=True)]
    assert _medians(tmp_path, rows) == {"p2": "87.5"}


def test_unscored_prs_are_left_out_of_the_median(tmp_path: Path) -> None:
    rows = [_r("p3", "a", 50), _r("p3", "b", 80), _r("p3", "c", None)]
    assert _medians(tmp_path, rows) == {"p3": "65"}


def test_an_odd_count_and_no_scores_read_as_before(tmp_path: Path) -> None:
    rows = [_r("p4", c, s) for c, s in zip("abc", [100, 20, 75], strict=True)]
    rows.append(_r("p5", "z", None))
    assert _medians(tmp_path, rows) == {"p4": "75", "p5": "—"}
