"""detect-drift: a rule is stale only when it matches no file at all, not no code file.

Risk applies the reviewed profile to schema, CI and build files (``build_paths`` in its
spec: ``.sql``, ``.proto``, ``migrations/``, ``.github/``), which ``propose-profile``'s scan
doesn't measure. A reviewed rule for them is live and must never be proposed for removal.
"""

from pathlib import Path

import yaml

from forge import drift
from tests.test_profiling import _commit, repo  # noqa: F401 - a fixture

__all__ = ["repo"]

LIVE_RULES = ["db/migrations/**", "**/*.proto", ".github/workflows/**", "légal/**"]


def _profile(repo: Path) -> Path:  # noqa: F811
    rules = [{"path": p, "score": 0.9, "reviewed_by": "a"} for p in LIVE_RULES]
    rules.append({"path": "gone/**", "score": 0.5, "reviewed_by": "a"})
    _commit(repo, 301, "schema, API, CI and a non-ASCII directory, and their profile", {
        "db/migrations/0001_init.sql": "CREATE TABLE t (id int);\n",
        "api/service.proto": 'syntax = "proto3";\n',
        ".github/workflows/ci.yml": "on: push\n",
        "légal/terms.sql": "CREATE TABLE terms (id int);\n",
        ".forge/risk-profile.yaml": yaml.safe_dump({"version": 1, "default": 0.2,
                                                    "rules": rules}),
    })  # fmt: skip
    return repo


def test_rules_for_files_risk_scores_but_the_draft_does_not_are_not_stale(
    repo: Path,  # noqa: F811
) -> None:
    result = drift.detect(_profile(repo))
    assert result is not None
    stale = {f.path for f in result.findings if f.kind == "stale"}
    assert stale == {"gone/**"}
    rules = {r["path"]: r for r in result.profile["rules"]}
    for pattern in LIVE_RULES:
        assert "status" not in rules[pattern], pattern
    assert rules["gone/**"]["status"] == "proposed: remove"


def test_a_rule_whose_files_were_deleted_is_still_stale(repo: Path) -> None:  # noqa: F811
    _profile(repo)
    (repo / "db" / "migrations" / "0001_init.sql").unlink()
    _commit(repo, 303, "drop the old schema", {})
    result = drift.detect(repo)
    assert result is not None
    stale = {f.path: f.reason for f in result.findings if f.kind == "stale"}
    assert set(stale) == {"db/migrations/**", "gone/**"}
    assert stale["db/migrations/**"] == "matches no file at this revision"
