"""forge shadow-report measures each PR's size and churn in the clone.

GitHub's "list pull requests" endpoint returns PR objects without ``additions``,
``deletions`` or ``changed_files`` (only the single-PR endpoint has them), so reading size
from the list left every row at 0 lines: the "flag the largest PRs" baseline, its lift and
the size AUC were computed over ties, and the churn baseline was a constant 0 too.
"""

import argparse
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from forge import github_history
from forge.commands import shadow
from forge.outcomes import Outcome

DAY = 86_400
START = 1_700_000_000


def _git(repo: Path, *args: str, day: int = 0) -> str:
    stamp = f"@{START + day * DAY} +0000"
    env = {**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, env=env).stdout.strip()  # fmt: skip


def _commit(repo: Path, day: int, message: str, files: dict[str, str]) -> str:
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A", day=day)
    _git(repo, "commit", "-q", "-m", message, day=day)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def clone(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A small history: a squash-merged PR and a merge-commit PR, after some churn."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    s: dict[str, str] = {}
    _commit(repo, 0, "Initial (#1)", {"src/app.py": "a = 1\n"})
    _commit(repo, 1, "Tweak (#2)", {"src/app.py": "a = 2\n"})
    _commit(repo, 2, "Tweak again (#3)", {"src/app.py": "a = 3\n"})
    # PR #4, squash-merged: one commit on main, 1 file, 3 added + 1 removed lines.
    s["squash"] = _commit(repo, 3, "Grow app (#4)", {"src/app.py": "a = 4\nb = 1\nc = 2\n"})
    # PR #5, merged with a merge commit: 2 files, 2 + 1 added lines.
    _git(repo, "checkout", "-q", "-b", "feature", day=4)
    _commit(repo, 4, "wip", {"src/new.py": "x = 1\ny = 2\n"})
    _commit(repo, 5, "wip 2", {"src/other.py": "z = 1\n"})
    _git(repo, "checkout", "-q", "main", day=6)
    _git(repo, "merge", "-q", "--no-ff", "feature", "-m",
         "Merge pull request #5 from me/feature", day=6)  # fmt: skip
    s["merge"] = _git(repo, "rev-parse", "HEAD")
    return repo, s


def _listed(number: int, sha: str) -> dict[str, Any]:
    """A PR as GitHub's list endpoint returns it: no additions, deletions or changed_files."""
    return {"number": number, "merge_commit_sha": sha, "title": f"PR {number}",
            "merged_at": "2023-11-15T00:00:00Z"}  # fmt: skip


def _outcome(sha: str) -> Outcome:
    return Outcome(sha=sha, pr="", title="t", merged_at=0, censored=False, labels=[])


def test_rows_measure_size_and_churn_in_the_clone(clone: tuple[Path, dict[str, str]]) -> None:
    repo, s = clone
    prs = [_listed(4, s["squash"]), _listed(5, s["merge"])]
    ledger = {s["squash"]: _outcome(s["squash"]), s["merge"]: _outcome(s["merge"])}
    got = shadow.rows(prs, {4: "pass", 5: "review"}, ledger, repo)
    sizes = [(r.pr, r.files_changed, r.lines_changed) for r in got]
    assert sizes == [("#4", 1, 4), ("#5", 2, 3)]
    churn = {r.pr: r.churn for r in got}
    # src/app.py was touched by #1, #2 and #3 before #4; the new files had no history.
    assert churn == {"#4": 3, "#5": 0}


def test_rows_without_a_clone_still_read_pr_fields() -> None:
    prs = [{"number": 1, "merge_commit_sha": "1" * 40, "title": "a", "additions": 5,
            "deletions": None, "changed_files": 2}]  # fmt: skip
    got = shadow.rows(prs, {1: "pass"}, {"1" * 40: _outcome("1" * 40)})
    assert [(r.files_changed, r.lines_changed, r.churn) for r in got] == [(2, 5, 0)]


def test_shadow_report_json_has_real_sizes(
    clone: tuple[Path, dict[str, str]], monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    repo, s = clone
    prs = [_listed(4, s["squash"]), _listed(5, s["merge"])]
    tags = {4: f"<!-- forge-verdict gate=pass sha={s['squash']} -->",
            5: f"<!-- forge-verdict gate=review sha={s['merge']} -->"}  # fmt: skip
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setattr(github_history, "merged_prs", lambda token, repository, limit: prs)
    monkeypatch.setattr(github_history, "pr_comments",
                        lambda token, repository, pr: [{"body": tags[pr]}])  # fmt: skip
    monkeypatch.setattr(github_history, "issues_with_label", lambda token, repository, label: [])
    args = argparse.Namespace(command="shadow-report", repo=repo, repository="o/r", limit=10,
                              window_days=0, json=True)  # fmt: skip
    assert shadow.run(args) == 0
    data = json.loads(capsys.readouterr().out)
    lines = {row["pr"]: row["lines_changed"] for row in data["prs"]}
    assert lines == {"#4": 4, "#5": 3}
