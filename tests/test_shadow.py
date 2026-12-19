"""Shadow mode, the verdict record and the feedback link."""

import argparse
import json
from pathlib import Path
from typing import Any

import pytest

from forge import cli, github, github_history
from forge.commands import shadow
from forge.outcomes import Label, Outcome


def _args(tmp_path: Path, mode: str | None) -> argparse.Namespace:
    policy = tmp_path / ".forge" / "policy.yaml"
    if mode:
        policy.parent.mkdir(exist_ok=True)
        policy.write_text(f"gate:\n  mode: {mode}\n", encoding="utf-8")
    return argparse.Namespace(policy=policy, repository="o/r", pr=7, sha="a" * 40)


def test_enforce_mode_records_the_verdict_and_offers_feedback(tmp_path: Path) -> None:
    args = _args(tmp_path, None)
    note = shadow.post_note(args, "t", "review")
    assert shadow.recorded_verdict([{"body": note}]) == ("review", "a" * 40)
    assert "Disagree with this verdict?" in note and "labels=forge-feedback" in note
    assert shadow.adjust_status(args, "block", "failure", "Forge: BLOCK") == (
        "failure", "Forge: BLOCK")  # fmt: skip
    assert shadow.post_note(args, "t", None) == ""


def test_shadow_mode_never_holds_the_pr(tmp_path: Path) -> None:
    args = _args(tmp_path, "shadow")
    assert "Shadow mode" in shadow.post_note(args, "t", "block")
    assert shadow.adjust_status(args, "block", "failure", "Forge: BLOCK") == (
        "success", "Forge (shadow): Forge: BLOCK")  # fmt: skip
    assert shadow.adjust_status(args, None, "error", "x") == ("error", "x")  # no verdict: error


def test_forge_post_in_shadow_mode_sets_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _args(tmp_path, "shadow")
    statuses: list[str] = []
    comments: list[str] = []
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setattr(github, "set_status", lambda t, r, s, state, *a: statuses.append(state))

    def comment(token: str, repo: str, pr: int, text: str) -> str:
        comments.append(text)
        return "u"

    monkeypatch.setattr(github, "upsert_pr_comment", comment)
    card = tmp_path / "card.json"
    card.write_text(json.dumps({"gate": "block", "dimensions": []}))
    md = tmp_path / "card.md"
    md.write_text("scorecard")
    code = cli.main(["post", "--repository", "o/r", "--pr", "7", "--sha", "a" * 40,
                     "--scorecard", str(card), "--markdown", str(md),
                     "--policy", str(tmp_path / ".forge" / "policy.yaml")])  # fmt: skip
    assert code == 0 and statuses == ["success"]
    assert "forge-verdict gate=block" in comments[0]


def _outcome(sha: str, positive: bool, censored: bool = False) -> Outcome:
    labels = [Label(level="L1", kind="reverted", by="b" * 12, by_title="Revert", days=3,
                    confidence="high")] if positive else []  # fmt: skip
    return Outcome(sha=sha, pr="", title="t", merged_at=0, censored=censored, labels=labels)


def test_report_rows_join_verdicts_and_outcomes() -> None:
    prs: list[dict[str, Any]] = [
        {"number": 1, "merge_commit_sha": "1" * 40, "title": "a", "additions": 5, "deletions": 1},
        {"number": 2, "merge_commit_sha": "2" * 40, "title": "b"},
        {"number": 3, "merge_commit_sha": "3" * 40, "title": "c"},  # no verdict recorded
        {"number": 4, "merge_commit_sha": "4" * 40, "title": "d"},  # outcome not known yet
    ]
    ledger = {
        "1" * 40: _outcome("1" * 40, True),
        "2" * 40: _outcome("2" * 40, False),
        "3" * 40: _outcome("3" * 40, True),
        "4" * 40: _outcome("4" * 40, True, True),
    }
    rows = shadow.rows(prs, {1: "review", 2: "pass", 4: "block"}, ledger)
    assert [(r.pr, r.gate, r.positive, r.lines_changed) for r in rows] == [
        ("#1", "review", True, 6), ("#2", "pass", False, 0)]  # fmt: skip


def test_history_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    pages = {1: [{"number": 1, "merged_at": "x"}, {"number": 2, "merged_at": None}], 2: []}

    def request(token: str, method: str, url: str, body: Any = None) -> Any:
        if "/pulls?" in url:
            return pages[int(url.rsplit("page=", 1)[1])]
        if url.endswith("&page=1"):
            return [{"title": "wrong", "html_url": "u"}, {"title": "pr", "pull_request": {}}]
        return []

    monkeypatch.setattr(github, "_request", request)
    assert [p["number"] for p in github_history.merged_prs("t", "o/r", 10)] == [1]
    assert [i["title"] for i in github_history.issues_with_label("t", "o/r", "x")] == ["wrong"]
