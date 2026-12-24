"""Calibration's review threshold keeps to the budget when many PRs tie on riskiness.

Riskiness is clamped to 0..1, so a signal that is at its good anchor for most PRs gives most
of them the same score. Flagging every PR *at* the threshold then sends the whole tie, and
with it nearly every PR, to review: the "review budget" stops meaning anything and the
go / no-go check "half caught within budget" passes by flagging everything.
"""

from forge import calibrate
from forge.backtest import Row


def _tied_rows(n: int = 600) -> list[Row]:
    """One signal that is at its good anchor (riskiness 0) for 90% of PRs; deterministic."""
    rows = []
    for i in range(n):
        hot = i % 10 == 0
        positive = (hot and i % 20 == 0) or (not hot and i % 25 in (3, 8))
        signal: dict[str, float | None] = {"raw": 1.0 if hot else 0.0, "good": 0.0, "bad": 1.0}
        rows.append(Row(
            sha=f"{i:012d}", pr=f"#{i}", title="", lines_changed=(i * 37) % 400 + 1,
            files_changed=1, churn=0, gate="pass", fingerprint="", merged_at=i,
            positive=positive, positive_any=False, signals={"risk": {"hot": signal}},
        ))  # fmt: skip
    return rows


def test_a_tie_at_the_threshold_is_not_sent_to_review() -> None:
    result = calibrate.run(_tied_rows(), review_budget=0.2)
    assert result.fitted
    dim = result.dimensions[0]
    assert dim.threshold == 0.0  # 90% of the threshold split sits at riskiness 0
    # Only the 10% of PRs above the tie are flagged, not every PR.
    assert dim.test_review_load is not None and dim.test_review_load <= 0.2
    assert dim.test_review_load > 0


def test_flagging_everything_doesnt_count_as_caught_within_budget() -> None:
    result = calibrate.run(_tied_rows(), review_budget=0.2)
    dim = result.dimensions[0]
    assert dim.test_catch_rate is not None and dim.test_catch_rate < 1.0
    assert result.go["half_caught_within_budget"] is False


def test_the_report_says_prs_above_the_threshold_go_to_review() -> None:
    text = calibrate.markdown(calibrate.run(_tied_rows(), review_budget=0.2))
    assert "review above 0.000" in text
