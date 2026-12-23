"""Auto-approval never approves a PR whose file list GitHub cut short.

GitHub's "list pull request files" API returns at most 3,000 files and then empty pages,
with no sign that it stopped. These tests fake that API at the HTTP layer.
"""

import re
from pathlib import Path
from typing import Any

import pytest

from forge import autoapprove, github
from forge.policy import AutoApprovePolicy

AGENT = {"agent": "coder", "allowed": True}
CAP = 3000  # GitHub's documented limit, not read from Forge


def _empty_files(n: int) -> list[dict[str, Any]]:
    return [{"filename": f"docs/notes/n{i:04d}.md", "additions": 0, "deletions": 0}
            for i in range(n)]  # fmt: skip


def _fake_github(monkeypatch: pytest.MonkeyPatch, files: list[dict[str, Any]]) -> list[str]:
    """Serve ``files`` the way GitHub does (paged, cut at 3,000) and record approvals."""
    approved: list[str] = []

    def request(token: str, method: str, url: str, body: dict[str, Any] | None = None) -> Any:
        if method == "GET" and url.split("?")[0].endswith("/files"):
            page = int(re.search(r"[?&]page=(\d+)", url).group(1))  # type: ignore[union-attr]
            per = int(re.search(r"[?&]per_page=(\d+)", url).group(1))  # type: ignore[union-attr]
            return files[:CAP][(page - 1) * per : page * per]
        if method == "GET" and url.split("?")[0].endswith("/reviews"):
            return []
        if method == "POST" and url.endswith("/reviews") and body is not None:
            approved.append(str(body["commit_id"]))
            return {}
        raise AssertionError(f"unexpected call {method} {url}")

    monkeypatch.setattr(github, "_request", request)
    return approved


def _trusted(tmp_path: Path) -> Path:
    (tmp_path / ".forge").mkdir()
    (tmp_path / ".forge" / "risk-profile.yaml").write_text("default: 0.2\n", encoding="utf-8")
    return tmp_path


def _run(tmp_path: Path, mode: str = "approve") -> tuple[str, autoapprove.Decision]:
    policy = AutoApprovePolicy(mode=mode)  # type: ignore[arg-type]
    return autoapprove.for_pr("t", "o/r", 7, "abc", "pass", policy, _trusted(tmp_path),
                              AGENT, "Bot")  # fmt: skip


@pytest.mark.parametrize(
    "last",
    [
        {"filename": ".github/workflows/gate.yml", "additions": 1, "deletions": 1},
        {"filename": "src/ui/big.py", "additions": 900, "deletions": 0},
    ],
    ids=["protected-path-past-the-cap", "lines-past-the-cap"],
)
def test_a_file_past_githubs_list_is_never_approved(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, last: dict[str, Any]
) -> None:
    approved = _fake_github(monkeypatch, [*_empty_files(CAP), last])
    note, d = _run(tmp_path)
    assert approved == []
    assert not d.qualifies
    assert "GitHub lists only the first 3,000 changed files" in note


def test_a_list_at_githubs_limit_counts_as_cut_short(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # GitHub can't say whether a 3,000-file list is whole, so it fails closed.
    approved = _fake_github(monkeypatch, _empty_files(CAP))
    _, d = _run(tmp_path)
    assert approved == [] and not d.qualifies


def test_dry_run_records_the_hold(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _fake_github(monkeypatch, _empty_files(CAP + 1))
    note, d = _run(tmp_path, mode="dry_run")
    assert autoapprove.recorded(note) is False
    assert d.reasons[-1].startswith("GitHub lists only the first")


def test_a_list_under_the_limit_still_qualifies(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    approved = _fake_github(monkeypatch, _empty_files(CAP - 1))
    _, d = _run(tmp_path)
    assert d.qualifies, d.reasons
    assert approved == ["abc"]
