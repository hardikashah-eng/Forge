"""A parallel replay stops at the first error, like a one-job replay, and keeps what it scored.

The workers here are threads standing in for ``forge replay --jobs N``'s processes, so the
scorer can be replaced and its calls counted; ``replay.run`` drives them the same way.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from forge import backtest, replay
from forge.backtest import Row
from forge.outcomes import Outcome

PRS = 20
SLOW = 0.2  # seconds per good PR: long enough that a replay that doesn't stop is obvious


def _plan(count: int = PRS) -> replay.Plan:
    # replay keys rows by the first 12 characters of the sha, so those differ
    picks = [replay.Pick(sha=f"{i + 1:012d}" + "0" * 28, parent="p", weight=1.0)
             for i in range(count)]  # fmt: skip
    p = replay.Plan(repo="demo", head="HEAD", mode="newest", seed=0, picks=picks)
    p._outcomes = {
        k.sha: Outcome(sha=k.sha, pr="", title="", merged_at=0, censored=False) for k in picks
    }
    return p


def _row(sha: str) -> Row:
    return Row(sha=sha[:12], pr="", title="", lines_changed=1, files_changed=1, churn=0,
               gate="pass", fingerprint="f", positive=False, positive_any=False)  # fmt: skip


class _Scorer:
    """Counts calls; the PR named ``fails`` raises a fingerprint mismatch at once."""

    def __init__(self, fails: str | None = None) -> None:
        self.fails = fails
        self.calls: list[str] = []
        self.lock = threading.Lock()

    def __call__(self, repo: str, outcome: Outcome, pick: replay.Pick, runs: int,
                 only: list[str] | None, name: str) -> Row:  # fmt: skip
        with self.lock:
            self.calls.append(pick.sha[:12])
        if pick.sha == self.fails:
            raise backtest.ReproducibilityError(f"{pick.sha[:12]}: 2 different fingerprints")
        time.sleep(SLOW)
        return _row(pick.sha)


@pytest.fixture
def threads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(replay, "ProcessPoolExecutor", ThreadPoolExecutor)


def _written(out: Path) -> list[str]:
    path = out / "backtest.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    return [Row.model_validate_json(line).sha for line in lines]


def test_a_mismatch_stops_a_parallel_replay(
    threads: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan()
    scorer = _Scorer(fails=plan.picks[0].sha)
    monkeypatch.setattr(replay, "_score", scorer)
    with pytest.raises(backtest.ReproducibilityError):
        replay.run(Path("."), plan, tmp_path / "out", runs=2, jobs=2)
    # a replay that kept going would score all of them before reporting the mismatch
    assert len(scorer.calls) < PRS // 2


def test_rows_scored_before_the_stop_are_kept_and_the_rerun_resumes(
    threads: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan, out = _plan(), tmp_path / "out"
    scorer = _Scorer(fails=plan.picks[0].sha)
    monkeypatch.setattr(replay, "_score", scorer)
    with pytest.raises(backtest.ReproducibilityError):
        replay.run(Path("."), plan, out, runs=2, jobs=2)
    written = _written(out)
    # the PR the second worker was scoring when the first one failed is in the file
    assert plan.picks[1].sha[:12] in written
    # every PR that was scored without error was written; none was thrown away
    assert sorted(written) == sorted(c for c in scorer.calls if c != plan.picks[0].sha[:12])
    again = _Scorer()
    monkeypatch.setattr(replay, "_score", again)
    rows = replay.run(Path("."), plan, out, runs=2, jobs=2)
    assert len(rows) == PRS and not set(again.calls) & set(written)


def test_ctrl_c_stops_a_parallel_replay(
    threads: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scorer = _Scorer()
    monkeypatch.setattr(replay, "_score", scorer)
    interrupted: list[str] = []

    def progress(line: str) -> None:
        if not interrupted:
            interrupted.append(line)
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        replay.run(Path("."), _plan(), tmp_path / "out", runs=2, jobs=2, progress=progress)
    assert len(scorer.calls) < PRS // 2
