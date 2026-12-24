"""forge doctor: reads one trusted revision, reports each setup gap with a fix, never gates."""

import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from forge import cli, doctor, doctor_github, http
from tests.test_compliance import _commit, _repo

SHA = "0123456789abcdef0123456789abcdef01234567"

REQUEST = """name: Forge request
on:
  pull_request:
permissions: {}
jobs:
  request:
    runs-on: ubuntu-latest
    steps:
      - run: echo ok
"""

GOOD_GATE = f"""name: Forge gate
on:
  workflow_run:
    workflows: ["Forge request"]
    types: [completed]
permissions: {{}}
jobs:
  score:
    runs-on: ubuntu-latest
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@{SHA} # v4
        with:
          persist-credentials: false
      - run: forge score --base origin/main --sarif semgrep.sarif --json
  report:
    runs-on: ubuntu-latest
    permissions:
      pull-requests: write
      statuses: write
    steps:
      - uses: ./local-action
      - run: forge post --scorecard out/scorecard.json
"""

BAD_GATE = """name: Forge gate
on: pull_request
permissions:
  contents: write
  id-token: write
jobs:
  score:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: hardikashah-eng/forge@main
"""

POLICY = "version: 1\ngate:\n  review_below: 80\n"
OWNERS = "/.github/ @owner\n/.forge/ @owner\n"


def _setup(tmp_path: Path, files: dict[str, str | None]) -> doctor.Setup:
    tmp_path.mkdir(parents=True, exist_ok=True)
    repo = _repo(tmp_path)
    _commit(repo, {"README.md": "x\n", **files}, "setup")
    return doctor.Setup(repo, "HEAD", "main")


def _by_id(checks: list[doctor.Check]) -> dict[str, list[doctor.Check]]:
    found: dict[str, list[doctor.Check]] = {}
    for check in checks:
        found.setdefault(check.id, []).append(check)
    return found


def _good_files() -> dict[str, str | None]:
    return {
        ".forge/policy.yaml": POLICY,
        ".github/CODEOWNERS": OWNERS,
        ".github/workflows/forge-request.yml": REQUEST,
        ".github/workflows/forge-gate.yml": GOOD_GATE,
    }


def test_a_good_setup_has_no_warnings(tmp_path: Path) -> None:
    checks = doctor.run(_setup(tmp_path, _good_files()))
    statuses = {c.id: c.status for c in checks}
    assert statuses == {
        "policy": "ok",
        "gate.workflow": "ok",
        "gate.trigger": "ok",
        "gate.pins": "ok",
        "gate.permissions": "ok",
        "scanners.sarif": "ok",
        "codeowners": "ok",
        "required.check": "skip",  # no repository or token: nothing is fetched
    }


def test_a_bad_gate_gets_a_fix_for_each_gap(tmp_path: Path) -> None:
    found = _by_id(doctor.run(_setup(tmp_path, {".github/workflows/gate.yml": BAD_GATE})))
    assert found["policy"][0].status == "warn"
    assert found["gate.trigger"][0].status == "fail"
    assert "workflow_run" in found["gate.trigger"][0].fix
    pins = found["gate.pins"][0]
    assert pins.status == "warn"
    assert "line 10: actions/checkout@v4" in pins.message
    assert "hardikashah-eng/forge@main" in pins.message
    messages = " ".join(c.message for c in found["gate.permissions"])
    assert "contents: write" in messages and "OIDC" in messages
    assert found["gate.checkout"][0].status == "warn"
    assert found["scanners.sarif"][0].status == "warn"
    assert found["codeowners"][0].status == "warn"
    assert all(c.fix for c in doctor.run(_setup(tmp_path / "b", {})) if c.status != "ok")


def test_no_gate_workflow_fails_and_missing_permissions_fail(tmp_path: Path) -> None:
    found = _by_id(doctor.run(_setup(tmp_path, {})))
    assert found["gate.workflow"][0].status == "fail"
    no_perms = GOOD_GATE.replace("permissions: {}\n", "")
    found = _by_id(doctor.run(_setup(tmp_path / "b", {".github/workflows/g.yml": no_perms})))
    assert [c.status for c in found["gate.permissions"]] == ["fail"]


def test_workflow_run_must_name_an_existing_workflow(tmp_path: Path) -> None:
    files = _good_files()
    files[".github/workflows/forge-request.yml"] = REQUEST.replace("Forge request", "Other")
    found = _by_id(doctor.run(_setup(tmp_path, files)))
    assert found["gate.trigger"][0].status == "fail"


def test_policy_that_does_not_load_fails(tmp_path: Path) -> None:
    files = _good_files()
    files[".forge/policy.yaml"] = "gate:\n  nonsense: 1\n"
    found = _by_id(doctor.run(_setup(tmp_path, files)))
    assert found["policy"][0].status == "fail"
    files[".forge/policy.yaml"] = "gate:\n  mode: shadow\n"
    found = _by_id(doctor.run(_setup(tmp_path / "b", files)))
    assert [c.status for c in found["policy"] + found["policy.mode"]] == ["ok", "info"]


def test_reads_the_trusted_revision_not_the_working_tree(tmp_path: Path) -> None:
    setup = _setup(tmp_path, _good_files())
    (setup.repo / ".forge" / "policy.yaml").write_text("gate:\n  nonsense: 1\n")
    assert _by_id(doctor.run(setup))["policy"][0].status == "ok"


def test_sarif_without_the_gate_reading_it_is_named(tmp_path: Path) -> None:
    files = _good_files()
    files[".github/workflows/forge-gate.yml"] = GOOD_GATE.replace(" --sarif semgrep.sarif", "")
    files[".github/workflows/sec.yml"] = "name: Sec\non: push\njobs: {}\n# report.sarif\n"
    check = _by_id(doctor.run(_setup(tmp_path, files)))["scanners.sarif"][0]
    assert check.status == "warn" and ".github/workflows/sec.yml" in check.message


def test_classic_and_ruleset_contexts_are_both_read() -> None:
    branch = {"protection": {"required_status_checks": {
        "contexts": ["CI"], "checks": [{"context": "Forge compliance gate"}]}}}  # fmt: skip
    rules: list[dict[str, Any]] = [{"type": "pull_request"},
             {"type": "required_status_checks",
              "parameters": {"required_status_checks": [{"context": "Sec"}]}}]  # fmt: skip
    assert doctor_github.classic_contexts(branch) == {"CI", "Forge compliance gate"}
    assert doctor_github.ruleset_contexts(rules) == {"Sec"}


def _with_contexts(monkeypatch: pytest.MonkeyPatch, contexts: set[str], error: str) -> None:
    def fake(token: str, repository: str, branch: str) -> tuple[set[str], str]:
        assert (token, repository, branch) == ("t", "o/r", "main")
        return contexts, error

    monkeypatch.setattr(doctor_github, "required_contexts", fake)


def test_required_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    setup = _setup(tmp_path, _good_files())
    setup.repository, setup.token = "o/r", "t"
    _with_contexts(monkeypatch, {"CI"}, "")
    assert doctor.check_required(setup)[0].status == "fail"
    _with_contexts(monkeypatch, {"CI", "Forge compliance gate"}, "")
    assert doctor.check_required(setup)[0].status == "ok"
    _with_contexts(monkeypatch, set(), "HTTP 403 from the GitHub API")
    assert doctor.check_required(setup)[0].status == "skip"


def test_api_errors_become_a_message(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args: Any, **kwargs: Any) -> Any:
        raise urllib.error.HTTPError("u", 404, "nope", None, None)  # type: ignore[arg-type]

    monkeypatch.setattr(http, "request_json", boom)
    assert doctor_github.required_contexts("t", "o/r", "main") == (set(), "HTTP 404 from the "
                                                                  "GitHub API")  # fmt: skip


def test_cli_never_fails_unless_strict(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                       monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.delenv("FORGE_GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    setup = _setup(tmp_path, {})
    argv = ["doctor", "--repo", str(setup.repo), "--rev", "HEAD", "--branch", "main"]
    assert cli.main(argv) == 0
    assert "FAIL" in capsys.readouterr().out
    assert cli.main([*argv, "--strict"]) == 1
    capsys.readouterr()
    assert cli.main([*argv, "--json"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["branch"] == "main" and body["summary"]["fail"] >= 1
    assert cli.main(["doctor", "--repo", str(setup.repo), "--rev", "nope"]) == 2


def test_a_gitlab_gate_is_named_not_failed(tmp_path: Path) -> None:
    files: dict[str, str | None] = {".gitlab-ci.yml": "gate:\n  script: forge score --json\n"}
    check = _by_id(doctor.run(_setup(tmp_path, files)))["gate.workflow"][0]
    assert check.status == "info" and ".gitlab-ci.yml" in check.message
    files[".gitlab-ci.yml"] = "gate:\n  script: forge score --sarif s.sarif\n"
    sarif = _by_id(doctor.run(_setup(tmp_path / "b", files)))["scanners.sarif"][0]
    assert sarif.status == "ok"
