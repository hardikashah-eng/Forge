"""detect-drift: the reviewed risk profile against the history since it."""

import subprocess
from pathlib import Path

import yaml

from forge import cli, drift
from tests.test_profiling import _commit, repo  # noqa: F401 - a fixture

__all__ = ["repo"]

REVIEWED = {"version": 1, "default": 0.2, "rules": [
    {"path": "src/app/**", "score": 0.2, "reviewed_by": "a"},
    {"path": "src/auth/**", "score": 0.9, "reviewed_by": "a"},
    {"path": "gone/**", "score": 0.5, "reviewed_by": "a"},
]}  # fmt: skip


def _reviewed(repo: Path) -> Path:  # noqa: F811
    _commit(repo, 301, "review the risk profile", {".forge/risk-profile.yaml": yaml.safe_dump(
        REVIEWED)})  # fmt: skip
    _commit(repo, 302, "add a label feature", {"src/app/labels.py": "TEXT = 3\n"})
    sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True,
                         text=True, check=True).stdout.strip()  # fmt: skip
    _commit(repo, 303, f'Revert "add a label feature"\n\nThis reverts commit {sha}.',
            {"src/app/labels.py": "TEXT = 2\n"})  # fmt: skip
    return repo


def test_no_reviewed_profile_means_nothing_to_compare(repo: Path) -> None:  # noqa: F811
    assert drift.detect(repo) is None
    assert cli.main(["detect-drift", "--repo", str(repo)]) == 2


def test_finds_hot_spots_reverts_cooled_and_stale_rules(repo: Path) -> None:  # noqa: F811
    result = drift.detect(_reviewed(repo))
    assert result is not None
    kinds = {(f.kind, f.path) for f in result.findings}
    assert ("hot spot", "src/app/brakes.py") in kinds
    assert ("reverted", "src/app/labels.py") in kinds
    assert ("stale", "gone/**") in kinds
    assert any(k == "cooled" and "auth" in p for k, p in kinds)
    assert all(f.proposed is None for f in result.findings if f.kind in ("cooled", "stale"))


def test_the_proposal_only_raises_and_keeps_reviewed_rules(repo: Path) -> None:  # noqa: F811
    result = drift.detect(_reviewed(repo))
    assert result is not None
    rules = {r["path"]: r for r in result.profile["rules"]}
    assert rules["src/auth/**"]["score"] == 0.9 and "status" not in rules["src/auth/**"]
    assert rules["gone/**"]["status"] == "proposed: remove"
    brakes = rules["src/app/brakes.py"]
    assert brakes["status"] == "proposed" and brakes["score"] > brakes["was"]
    assert rules["src/app/labels.py"]["score"] == 0.4


def test_reverts_before_the_review_are_already_accounted_for(repo: Path) -> None:  # noqa: F811
    result = drift.detect(_reviewed(repo), since=2_000_000_000)
    assert result is not None
    assert not [f for f in result.findings if f.kind == "reverted"]


def test_cli_writes_a_proposal_never_the_live_profile(repo: Path, tmp_path: Path) -> None:  # noqa: F811
    _reviewed(repo)
    live = repo / ".forge" / "risk-profile.yaml"
    before = live.read_text()
    assert cli.main(["detect-drift", "--repo", str(repo), "--out", str(live)]) == 2
    assert cli.main(["detect-drift", "--repo", str(repo), "--fail-on-drift"]) == 1
    assert live.read_text() == before
    proposal = yaml.safe_load((repo / ".forge/risk-profile.drift.yaml").read_text())
    assert proposal["drift_from"] and proposal["rules"]


def test_no_drift_is_said_plainly() -> None:
    quiet = drift.Drift(revision="a" * 40, since=0, threshold=0.2, findings=[], profile={})
    assert "still fits" in drift.markdown(quiet)
