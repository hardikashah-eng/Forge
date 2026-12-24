"""``forge linked-merge --min-approvals``: a member is never ready with no approval at all."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from forge import cli, github
from forge.changeset import Changeset, Member, MemberResult
from forge.commands import linked_merge as command
from forge.scorecard import Scorecard

A1, B1 = "a" * 40, "b" * 40


def _verdict(tmp_path: Path) -> str:
    members = [
        MemberResult(
            member=Member(name=name, repo=Path("."), base="main", repository=repo, pr=pr),
            changed_lines=10,
            scorecard=Scorecard(
                base="b0",
                head=head,
                policy_revision="p",
                gate="pass",
                dimensions=[],
                fingerprint="card",
            ),
        )
        for name, repo, pr, head in (("api", "org/api", 1, A1), ("web", "org/web", 2, B1))
    ]
    cs = Changeset(
        link="JIRA-7",
        gate="pass",
        members=members,
        dimensions=[],
        spec_sha256="s",
        fingerprint="f" * 64,
    )
    path = tmp_path / "changeset.json"
    path.write_text(cs.model_dump_json())
    return str(path)


class Unreviewed:
    """Two open, green, mergeable PRs that nobody has reviewed; records every call."""

    def __init__(self, approvals: int = 0) -> None:
        self.approvals = approvals
        self.calls: list[tuple[str, str]] = []

    def __call__(self, token: str, method: str, url: str, body: Any = None) -> Any:
        self.calls.append((method, url))
        path = url.split("/repos/", 1)[1].split("?", 1)[0]
        parts = path.split("/")
        first_page = "page=1" in url or "?" not in url
        if method != "GET":
            return {}
        if parts[2] == "pulls" and len(parts) == 4:
            head = A1 if parts[1] == "api" else B1
            return {"head": {"sha": head}, "user": {"login": "dev"}, "state": "open",
                    "merged": False, "draft": False, "mergeable": True,
                    "mergeable_state": "blocked"}  # fmt: skip
        if parts[-1] == "reviews":
            if not first_page:
                return []
            head = A1 if parts[1] == "api" else B1
            return [
                {"user": {"login": f"rev{i}"}, "state": "APPROVED", "commit_id": head}
                for i in range(self.approvals)
            ]
        if parts[-1] == "check-runs":
            return {"check_runs": []}
        return []  # statuses, comments


@pytest.fixture
def unreviewed(monkeypatch: pytest.MonkeyPatch) -> Unreviewed:
    fake = Unreviewed()
    monkeypatch.setenv("FORGE_GITHUB_TOKEN", "t")
    monkeypatch.setattr(github, "_request", fake)
    return fake


@pytest.mark.parametrize("value", ["0", "-1", "-5"])
def test_below_one_is_refused_before_any_call(
    tmp_path: Path, unreviewed: Unreviewed, capsys: pytest.CaptureFixture[str], value: str
) -> None:
    verdict = _verdict(tmp_path)

    with pytest.raises(SystemExit) as exc:
        cli.main(["linked-merge", verdict, f"--min-approvals={value}", "--post"])

    assert exc.value.code == 2
    assert "--min-approvals" in capsys.readouterr().err
    assert unreviewed.calls == []  # nothing read, no status set


def test_not_a_number_is_refused(tmp_path: Path, unreviewed: Unreviewed) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["linked-merge", _verdict(tmp_path), "--min-approvals", "one"])

    assert exc.value.code == 2
    assert unreviewed.calls == []


def test_default_still_waits_for_one_approval(
    tmp_path: Path, unreviewed: Unreviewed, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["linked-merge", _verdict(tmp_path)]) == 1
    assert "needs 1 more approval" in capsys.readouterr().out


def test_one_and_above_act_as_before(tmp_path: Path, unreviewed: Unreviewed) -> None:
    unreviewed.approvals = 1
    verdict = _verdict(tmp_path)

    assert cli.main(["linked-merge", verdict, "--min-approvals", "1"]) == 0
    assert cli.main(["linked-merge", verdict, "--min-approvals", "2"]) == 1
    unreviewed.approvals = 2
    assert cli.main(["linked-merge", verdict, "--min-approvals", "2"]) == 0


def test_the_option_type() -> None:
    assert command._min_approvals("1") == 1
    assert command._min_approvals(" 3 ") == 3
    for bad in ("0", "-1", "1.5", "", "x"):
        with pytest.raises(Exception, match="at least 1|whole number"):
            command._min_approvals(bad)
