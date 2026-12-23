"""Security evidence: SARIF reports that share a file name in different folders, and a
report named twice. Every report is hashed into the fingerprint and read once."""

import os
from pathlib import Path
from typing import Any

import pytest

from forge import scorecard
from forge.dimensions import security
from tests.test_compliance import _commit, _repo
from tests.test_security import BASE, HEAD, _result, _sarif


@pytest.fixture
def pr(tmp_path: Path) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {"app/views.py": BASE}, "base")
    head = _commit(repo, {"app/views.py": HEAD}, "head")
    return repo, base, head


def _two_named_results(tmp_path: Path) -> tuple[Path, Path]:
    """CodeQL and Semgrep both write ``results.sarif``, each in its own folder."""
    (tmp_path / "codeql").mkdir()
    (tmp_path / "semgrep").mkdir()
    injection = _result("py/command-line-injection", "app/views.py", 5, level="error")
    codeql = _sarif(tmp_path / "codeql", "results.sarif", "CodeQL", [injection])
    system = _result("os-system", "app/views.py", 1, level="warning")
    semgrep = _sarif(tmp_path / "semgrep", "results.sarif", "Semgrep", [system])
    return codeql, semgrep


def _card(repo: Path, base: str, head: str, monkeypatch: pytest.MonkeyPatch,
          *reports: Path) -> Any:  # fmt: skip
    monkeypatch.setenv("FORGE_SARIF", os.pathsep.join(str(p) for p in reports))
    return scorecard.score(repo, base, head, only=["security"])


def test_same_named_reports_each_keep_their_hash(
    pr: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, head = pr
    codeql, semgrep = _two_named_results(tmp_path)
    d = _card(repo, base, head, monkeypatch, codeql, semgrep).dimension("security")
    assert set(d.extra["sarif_sha256"]) == {"codeql/results.sarif", "semgrep/results.sarif"}
    assert d.extra["tools"] == ["CodeQL", "Semgrep"]  # both reports' findings are read
    assert d.score == 25 + 10  # one new high (error) and one new medium (warning)


def test_editing_either_same_named_report_changes_the_fingerprint(
    pr: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, head = pr
    codeql, semgrep = _two_named_results(tmp_path)
    before = _card(repo, base, head, monkeypatch, codeql, semgrep).fingerprint
    # Same findings, different bytes: only the report's hash can tell the two apart.
    codeql.write_text(codeql.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    after = _card(repo, base, head, monkeypatch, codeql, semgrep).fingerprint
    assert before != after


def test_a_report_named_twice_is_counted_once(
    pr: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, head = pr
    _, semgrep = _two_named_results(tmp_path)
    once = _card(repo, base, head, monkeypatch, semgrep).dimension("security")
    twice = _card(repo, base, head, monkeypatch, semgrep, semgrep).dimension("security")
    assert (twice.score, twice.gate) == (once.score, once.gate) == (10, "review")
    assert len(twice.items) == len(once.items) == 1
    assert twice.extra["sarif_sha256"] == once.extra["sarif_sha256"]


def test_a_missing_report_is_named_by_its_folder_when_names_clash(
    pr: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, head = pr
    codeql, _ = _two_named_results(tmp_path)
    missing = tmp_path / "trivy" / "results.sarif"
    d = _card(repo, base, head, monkeypatch, codeql, missing).dimension("security")
    assert d.score is None and d.gate == "block"
    assert d.incomplete == ["SARIF report trivy/results.sarif is missing"]


def test_unique_names_keep_their_base_name(
    pr: tuple[Path, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, head = pr
    (tmp_path / "out").mkdir()
    codeql = _sarif(tmp_path / "out", "codeql.sarif", "CodeQL", [])
    semgrep = _sarif(tmp_path, "semgrep.sarif", "Semgrep", [])
    d = _card(repo, base, head, monkeypatch, codeql, semgrep).dimension("security")
    assert set(d.extra["sarif_sha256"]) == {"codeql.sarif", "semgrep.sarif"}


def test_labels_take_the_shortest_distinct_trailing_path() -> None:
    labels = getattr(security, "_labels", None)
    assert labels is not None, "security._labels is missing"
    reports = [Path("ci/a/x/r.sarif"), Path("ci/b/x/r.sarif"), Path("lone.sarif"),
               Path("/abs/b/x/r.sarif"), Path("ci/a/x/r.sarif")]  # fmt: skip
    assert labels(reports) == {
        Path("/abs/b/x/r.sarif"): "abs/b/x/r.sarif",
        Path("ci/a/x/r.sarif"): "a/x/r.sarif",
        Path("ci/b/x/r.sarif"): "ci/b/x/r.sarif",
        Path("lone.sarif"): "lone.sarif",
    }
