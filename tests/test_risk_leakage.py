"""Risk can't see the future: history after the merge base never changes a PR's Risk.

Risk's history signals (bug-fix commits in 365 days, commits in 90 days) count only commits
reachable from the merge base, with "now" set to the base commit's time; fan-in and test
references come from the PR's head tree. So whatever happens later (fixes to the same file,
reverts, commits dated in the future, or later commits backdated into the window) must
leave the score, the signals and the fingerprint exactly as they were. This is what keeps
the backtest honest: labels come only from after the merge, scores only from before it
(validation-plan.md §3).
"""

import os
import subprocess
from pathlib import Path

from forge import backtest, scorecard
from forge.outcomes import Outcome
from tests.test_compliance import _repo

DAY = 86_400
BASE_TIME = 1_700_000_000
CODE = "def brake(speed: int) -> int:\n    return speed // 2\n"
CHANGED = "def brake(speed: int) -> int:\n    return max(0, speed // 2 - 1)\n"
FILE = "src/car/brake.py"


def _git(repo: Path, *args: str, when: int | None = None) -> str:
    env = dict(os.environ)
    if when is not None:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = f"@{when} +0000"
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, env=env).stdout.strip()  # fmt: skip


def _commit(repo: Path, files: dict[str, str], message: str, when: int) -> str:
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message, when=when)
    return _git(repo, "rev-parse", "HEAD")


def _history(tmp_path: Path) -> tuple[Path, str, str]:
    """main: two bug fixes and a tidy-up before the base; a PR branch off the base."""
    repo = _repo(tmp_path)
    _commit(repo, {"src/car/__init__.py": "", FILE: CODE}, "init", BASE_TIME - 200 * DAY)
    _commit(repo, {FILE: CODE + "# a\n"}, "fix bug in brake", BASE_TIME - 60 * DAY)
    _commit(repo, {FILE: CODE + "# b\n"}, "fix regression in brake", BASE_TIME - 10 * DAY)
    base = _commit(repo, {FILE: CODE}, "tidy", BASE_TIME)
    _git(repo, "checkout", "-q", "-b", "pr")
    head = _commit(repo, {FILE: CHANGED}, "slow down gently", BASE_TIME + DAY)
    _git(repo, "checkout", "-q", "main")
    return repo, base, head


def _the_future(repo: Path, head: str) -> None:
    """Everything that may happen after a PR: it merges, breaks, gets fixed and reverted;
    other branches fix the same file; clocks are wrong in both directions."""
    _git(repo, "merge", "-q", "--no-ff", "-m", "Merge pull request #7", head,
         when=BASE_TIME + 2 * DAY)  # fmt: skip
    for i in range(6):
        _commit(repo, {FILE: CHANGED + f"# fix {i}\n"}, f"fix bug {i} in brake",
                BASE_TIME + (3 + i) * DAY)  # fmt: skip
    _commit(repo, {FILE: CODE}, 'Revert "slow down gently"', BASE_TIME + 30 * DAY)
    _commit(repo, {FILE: CODE + "# far\n"}, "hotfix brake", 4_102_444_800)  # year 2100
    _git(repo, "checkout", "-q", "-b", "elsewhere", head)
    for i in range(4):  # later work backdated into the 90-day window
        _commit(repo, {FILE: CHANGED + f"# back {i}\n"}, f"fix bug {i}", BASE_TIME - 5 * DAY)
    _commit(repo, {"tests/test_brake.py": "from car.brake import brake\n\n\n"
                   "def test_brake() -> None:\n    assert brake(4) == 1\n"},
            "test brake", BASE_TIME + 40 * DAY)  # fmt: skip
    _git(repo, "checkout", "-q", "main")


def _risk(repo: Path, base: str, head: str) -> tuple[dict[str, object], str]:
    card = scorecard.score(repo, base, head, only=["risk"])
    risk = card.dimension("risk")
    assert risk is not None
    return risk.model_dump(mode="json"), card.fingerprint


def test_history_after_the_merge_base_never_changes_risk(tmp_path: Path) -> None:
    repo, base, head = _history(tmp_path)
    before, fingerprint = _risk(repo, base, head)
    signals = {s["id"]: s["raw"] for s in before["signals"]}  # type: ignore[attr-defined]
    assert (signals["bugfix"], signals["churn"]) == (2, 3)  # the signals do see the past

    _the_future(repo, head)

    assert _risk(repo, base, head) == (before, fingerprint)


def test_the_gate_scores_against_the_merge_base_while_main_moves_on(tmp_path: Path) -> None:
    repo, base, head = _history(tmp_path)
    before = scorecard.score(repo, "main", head, only=["risk"]).dimension("risk")
    for i in range(6):  # main fixes the same file while the PR waits, some backdated
        when = BASE_TIME + (2 + i) * DAY if i % 2 else BASE_TIME - 3 * DAY
        _commit(repo, {FILE: CODE + f"# main {i}\n"}, f"fix bug {i} in brake", when)

    after = scorecard.score(repo, "main", head, only=["risk"]).dimension("risk")

    assert before is not None and after is not None
    assert after.model_dump() == before.model_dump()


def test_replay_scores_a_merged_pr_as_it_was_whatever_came_later(tmp_path: Path) -> None:
    repo, base, head = _history(tmp_path)
    _git(repo, "merge", "-q", "--no-ff", "-m", "Merge pull request #7", head,
         when=BASE_TIME + 2 * DAY)  # fmt: skip
    merge = _git(repo, "rev-parse", "HEAD")
    outcome = Outcome(sha=merge, pr="#7", title="slow down gently",
                      merged_at=BASE_TIME + 2 * DAY, censored=False, labels=[])  # fmt: skip
    before = backtest.score_one(repo, outcome, base, runs=2, only=["risk"])

    for i in range(6):
        _commit(repo, {FILE: CHANGED + f"# fix {i}\n"}, f"fix bug {i} in brake",
                BASE_TIME + (3 + i) * DAY)  # fmt: skip
    _commit(repo, {FILE: CODE + "# far\n"}, "hotfix brake", 4_102_444_800)
    _commit(repo, {FILE: CODE + "# back\n"}, "fix bug in brake", BASE_TIME - 5 * DAY)

    after = backtest.score_one(repo, outcome, base, runs=2, only=["risk"])
    assert after == before
    assert before.signals["risk"]["bugfix"]["raw"] == 2
    assert before.churn == after.churn
