"""Scanner coverage: file kinds a PR changes that no security scanner covers, never gated."""

import json
from pathlib import Path
from typing import Any

import pytest

from forge import cli, scanner_coverage
from forge.scanner_coverage import (
    AREAS,
    SCANNERS,
    Coverage,
    area_of,
    ci_texts,
    from_ci,
    from_reports,
    known,
    parse_extra,
)
from tests.test_compliance import _commit, _repo

CODEQL_WORKFLOW = """\
name: CodeQL
on: [pull_request]
jobs:
  analyze:
    strategy:
      matrix:
        language: [ 'python', 'javascript-typescript' ]
    steps:
      - uses: github/codeql-action/init@v3
        with:
          languages: ${{ matrix.language }}
      - uses: github/codeql-action/analyze@v3
"""

SECRETS_WORKFLOW = """\
jobs:
  secrets:
    steps:
      - run: gitleaks detect --report-format sarif
      - uses: actions/dependency-review-action@v4
"""


def _sarif(tmp_path: Path, name: str, tool: str, uris: list[str],
           extensions: list[str] | None = None) -> Path:  # fmt: skip
    results = [{"ruleId": "r", "message": {"text": "m"},
                "locations": [{"physicalLocation": {"artifactLocation": {"uri": u}}}]}
               for u in uris]  # fmt: skip
    driver: dict[str, Any] = {"name": tool}
    tool_doc: dict[str, Any] = {"driver": driver}
    if extensions:
        tool_doc["extensions"] = [{"name": e} for e in extensions]
    doc = {"version": "2.1.0", "runs": [{"tool": tool_doc, "results": results}]}
    path = tmp_path / name
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


@pytest.mark.parametrize(("path", "area"), [
    ("app/views.py", "python"),
    ("web/App.tsx", "typescript"),
    ("lib/thing.mjs", "javascript"),
    ("native/x.hpp", "cpp"),
    ("infra/main.tf", "terraform"),
    ("Dockerfile", "dockerfile"),
    ("deploy/api.Dockerfile", "dockerfile"),
    ("requirements-dev.txt", "dependencies"),
    ("web/package-lock.json", "dependencies"),
    (".github/workflows/ci.yml", "github-actions"),
    ("node_modules/x/index.js", None),
    ("vendor/github.com/a/b.go", None),
    ("README.md", None),
    ("config/settings.yaml", None),
])  # fmt: skip
def test_area_of(path: str, area: str | None) -> None:
    assert area_of(path) == area


def test_reports_cover_what_the_table_says_not_what_they_found(tmp_path: Path) -> None:
    codeql = _sarif(tmp_path, "codeql.sarif", "CodeQL", [],
                    extensions=["codeql/python-queries", "codeql/python-all"])  # fmt: skip
    gitleaks = _sarif(tmp_path, "gitleaks.sarif", "gitleaks", ["app/settings.py"])
    covers, unknown = from_reports([codeql, gitleaks], {})
    assert covers == {"CodeQL": {"python"}, "gitleaks": {"secrets"}}  # not python for gitleaks
    assert unknown == []


def test_unknown_tools_cover_only_what_they_reported_on(tmp_path: Path) -> None:
    mine = _sarif(tmp_path, "mine.sarif", "AcmeScan", ["file:///w/repo/svc/main.go"])
    covers, unknown = from_reports([mine], {})
    assert covers == {"AcmeScan": {"go"}}
    assert unknown == ["AcmeScan"]
    covers, unknown = from_reports([mine], parse_extra(["acme-scan=go,rust"]))
    assert covers == {"acme-scan": {"go", "rust"}}
    assert unknown == []


def test_scanner_table_names_only_known_areas() -> None:
    assert all(scanner.covers and scanner.covers <= set(AREAS) for scanner in SCANNERS)
    assert len({scanner.name for scanner in SCANNERS}) == len(SCANNERS)


@pytest.mark.parametrize(("driver", "name"), [
    ("Semgrep OSS", "Semgrep"), ("osv-scanner", "osv-scanner"), ("Gitleaks", "gitleaks"),
    ("Trivy", "Trivy"), ("pip_audit", "pip-audit"), ("SnykCode", "Snyk Code"),
    ("markdownlint", None),
])  # fmt: skip
def test_known_matches_driver_names(driver: str, name: str | None) -> None:
    found = known(driver, {})
    assert (found[0] if found else None) == name


def test_semgrep_driver_names_are_recognised(tmp_path: Path) -> None:
    oss = _sarif(tmp_path, "s.sarif", "Semgrep OSS", [])
    covers, _ = from_reports([oss], {})
    assert {"python", "go", "terraform"} <= covers["Semgrep"]


def test_ci_files_name_scanners_and_codeql_languages() -> None:
    covers, notes = from_ci({".github/workflows/codeql.yml": CODEQL_WORKFLOW,
                             ".github/workflows/security.yml": SECRETS_WORKFLOW})  # fmt: skip
    assert covers == {"CodeQL": {"python", "javascript", "typescript"},
                      "gitleaks": {"secrets"}, "Dependency review": {"dependencies"}}  # fmt: skip
    assert notes == []


def test_codeql_without_readable_languages_covers_nothing_and_says_so() -> None:
    workflow = "steps:\n- uses: github/codeql-action/init@v3\n"
    covers, notes = from_ci({".github/workflows/c.yml": workflow})
    assert covers == {"CodeQL": set()}
    assert notes == [
        "CodeQL is set up in .github/workflows/c.yml but its languages couldn't be read"
    ]


@pytest.mark.parametrize("spec", ["nope", "=go", "x=", "x=cobol"])
def test_bad_scanner_covers_is_refused(spec: str) -> None:
    with pytest.raises(ValueError, match="NAME=area"):
        parse_extra([spec])


@pytest.fixture
def pr(tmp_path: Path) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {".github/workflows/codeql.yml": CODEQL_WORKFLOW,
                          "app/views.py": "x = 1\n",
                          "requirements.txt": "flask\n"}, "base")  # fmt: skip
    head = _commit(repo, {
        "app/views.py": "x = 2\n",
        "svc/main.go": "package main\n",
        "requirements.txt": "flask==3.0\n",
        # A PR can't claim coverage by adding a scanner workflow: CI is read at the base.
        ".github/workflows/gosec.yml": "steps:\n  - run: gosec ./...\n",
    }, "head")  # fmt: skip
    return repo, base, head


def test_collect_reads_ci_at_the_trusted_ref(pr: tuple[Path, str, str], tmp_path: Path) -> None:
    repo, base, head = pr
    codeql = _sarif(tmp_path, "codeql.sarif", "CodeQL", ["app/views.py"])
    cov = scanner_coverage.collect(repo, base, head, [codeql])
    status = {a.area: a.status for a in cov.areas}
    assert status == {"python": "covered", "go": "uncovered", "dependencies": "uncovered",
                      "github-actions": "uncovered", "secrets": "uncovered"}  # fmt: skip
    assert "gosec" not in cov.ci_scanners
    assert cov.ci_scanners == ["CodeQL"]
    assert cov.gaps == ["dependencies", "github-actions", "go", "secrets"]
    # With the workflow trusted (policy ref = head), gosec counts as set up, not as having run.
    trusted = scanner_coverage.collect(repo, base, head, [codeql], policy_ref=head)
    go = next(a for a in trusted.areas if a.area == "go")
    assert (go.status, go.configured, go.reports) == ("configured", ["gosec"], [])


def test_ci_texts_reads_ci_files_only(pr: tuple[Path, str, str]) -> None:
    repo, base, head = pr
    assert list(ci_texts(repo, base)) == [".github/workflows/codeql.yml"]
    assert sorted(ci_texts(repo, head)) == [".github/workflows/codeql.yml",
                                            ".github/workflows/gosec.yml"]  # fmt: skip


def test_markdown_names_gaps_and_says_it_is_not_gated(pr: tuple[Path, str, str]) -> None:
    repo, base, head = pr
    text = scanner_coverage.markdown(scanner_coverage.collect(repo, base, head, []))
    assert "### Scanner coverage (informational)" in text
    assert "Shown only; not scored or gated." in text
    assert "| go | `svc/main.go` | none | **gap** |" in text
    assert "| python | `app/views.py` | CodeQL | set up in CI, no report |" in text


def test_empty_pr_has_no_areas() -> None:
    cov = scanner_coverage.analyse([], {}, {})
    assert cov == Coverage(areas=[], tools=[], ci_scanners=[], unrecognized=[])
    assert cov.gaps == []
    assert scanner_coverage.summary(cov) == "no changed files a scanner would cover"


def test_command_prints_json_and_always_exits_zero(
    pr: tuple[Path, str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, head = pr
    code = cli.main(["scanner-coverage", "--repo", str(repo), "--base", base, "--head", head,
                     "--json"])  # fmt: skip
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert "go" in out["gaps"]
    bad = cli.main(["scanner-coverage", "--repo", str(repo), "--base", base, "--head", head,
                    "--scanner-covers", "x=cobol"])  # fmt: skip
    assert bad == 2


def test_score_shows_it_but_score_gate_and_fingerprint_do_not_change(
    pr: tuple[Path, str, str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, base, head = pr
    monkeypatch.setenv("FORGE_SARIF", "")  # --sarif sets it; restored after the test
    codeql = _sarif(tmp_path, "codeql.sarif", "CodeQL", ["app/views.py"])
    plain, shown = tmp_path / "plain.md", tmp_path / "shown.md"
    args = ["score", "--repo", str(repo), "--base", base, "--head", head, "--json",
            "--fail-on", "never", "--only", "security", "--sarif", str(codeql)]  # fmt: skip
    cli.main([*args, "--markdown-out", str(plain)])
    without = json.loads(capsys.readouterr().out)
    cli.main([*args, "--markdown-out", str(shown), "--scanner-coverage"])
    with_it = json.loads(capsys.readouterr().out)
    assert with_it == without
    assert "Scanner coverage" not in plain.read_text()
    assert "| python | `app/views.py` | CodeQL | scanned |" in shown.read_text()
