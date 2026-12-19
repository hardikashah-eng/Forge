"""Custom dimensions from reviewed YAML files in the target branch's .forge/dimensions/."""

from pathlib import Path

import pytest

from forge import cli, scorecard
from tests.test_compliance import _commit, _repo

TRACE = """\
id: traceability
title: Requirement traceability
version: 1
status: active
applies_to:
  paths: ["src/**"]
  profile_min_criticality: 0.8
direction: higher_is_better
scoring:
  method: weighted
  signals:
    - id: requirement_trace
      collector: requirement_ids
      params: { pattern: "REQ-[0-9]+", source: [commits, code_comments] }
      good: 1.0
      bad: 0.0
      weight: 0.7
    - id: safety_doc
      collector: file_present
      params: { require_changed: ["docs/safety/**"] }
      good: 1
      bad: 0
      weight: 0.3
gates:
  block_below: 50
  review_below: 80
"""

PRIVACY = """\
id: privacy
title: No personal data in logs
status: active
direction: higher_is_better
scoring:
  method: penalty
  signals:
    - id: logged_pii
      collector: pattern
      params: { pattern: "log.*(email|ssn)", points: 30, message: "personal data logged" }
gates:
  review_below: 100
"""

PROFILE = "default: 0.2\nrules:\n  - path: src/brake/**\n    score: 1.0\n"


def _base(tmp_path: Path, extra: dict[str, str] | None = None) -> tuple[Path, str]:
    repo = _repo(tmp_path)
    files: dict[str, str | None] = {
        ".forge/dimensions/trace.yaml": TRACE,
        ".forge/dimensions/privacy.yaml": PRIVACY,
        ".forge/risk-profile.yaml": PROFILE,
        "src/brake/b.py": "x = 1\n",
        "src/ui/u.py": "y = 1\n",
        **(extra or {}),
    }
    return repo, _commit(repo, files, "base")


def test_weighted_dimension_scores_only_critical_units(tmp_path: Path) -> None:
    repo, base = _base(tmp_path)
    head = _commit(repo, {"src/brake/b.py": "x = 2  # REQ-12\n", "src/ui/u.py": "y = 2\n"},
                   "change brakes")  # fmt: skip
    card = scorecard.score(repo, base, head)
    d = card.dimension("traceability")
    assert d is not None
    assert d.extra["units"] == 1  # only the brake file is critical enough
    assert d.score == 70  # traced (0.7) but no safety doc (0.3)
    assert d.gate == "review"
    assert d.spec_path == ".forge/dimensions/trace.yaml" and len(d.spec_sha256) == 64


def test_penalty_dimension_and_findings(tmp_path: Path) -> None:
    repo, base = _base(tmp_path)
    head = _commit(repo, {"src/ui/u.py": "y = 2\nlog.info(user.email)\n"}, "log")
    d = scorecard.score(repo, base, head).dimension("privacy")
    assert d is not None
    assert d.score == 70 and d.gate == "review"
    assert [(i.path, i.line) for i in d.items] == [("src/ui/u.py", 2)]


def test_not_applicable_and_unbuilt_collectors(tmp_path: Path) -> None:
    unbuilt = TRACE.replace("collector: file_present", "collector: reviewers").replace(
        "weight: 0.3", "weight: 0.9"
    )
    repo, base = _base(tmp_path, {".forge/dimensions/trace.yaml": unbuilt})
    ui_only = _commit(repo, {"src/ui/u.py": "y = 3\n"}, "ui")
    d = scorecard.score(repo, base, ui_only).dimension("traceability")
    assert d is not None and d.score is None and d.gate == "pass"
    assert "doesn't apply" in d.reasons[0]
    brake = _commit(repo, {"src/brake/b.py": "x = 3\n"}, "brake")
    d = scorecard.score(repo, ui_only, brake).dimension("traceability")
    assert d is not None and d.score is None and d.gate == "review"  # never a silent pass
    assert any("'reviewers' isn't built yet" in i for i in d.incomplete)


def test_definitions_come_from_the_target_branch(tmp_path: Path) -> None:
    repo, base = _base(tmp_path)
    head = _commit(repo, {".forge/dimensions/privacy.yaml": PRIVACY.replace("active", "disabled"),
                          "src/ui/u.py": "log(email)\n"}, "disable it in the PR")  # fmt: skip
    d = scorecard.score(repo, base, head).dimension("privacy")
    assert d is not None and d.score == 70  # the PR can't switch it off


def test_bad_files_fail_closed_and_fingerprint(tmp_path: Path) -> None:
    repo, base = _base(tmp_path, {".forge/dimensions/bad.yaml": "id: risk\ntitle: x\n"})
    head = _commit(repo, {"src/ui/u.py": "y = 4\n"}, "x")
    card = scorecard.score(repo, base, head)
    broken = card.dimension("custom_dimensions")
    assert broken is not None and broken.gate == "block"
    first = card.fingerprint
    assert first == scorecard.score(repo, base, head).fingerprint


def test_check_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo, _ = _base(tmp_path)
    assert cli.main(["dimensions", "check", "--repo", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "traceability v1 (active), 2 signals, weighted" in out
    (repo / ".forge/dimensions/x.yaml").write_text("id: risk\ntitle: r\nscoring: {signals: []}\n")
    assert cli.main(["dimensions", "check", "--repo", str(repo)]) == 1
