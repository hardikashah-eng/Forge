"""SARIF URIs are percent-encoded: a finding in a file whose name has a space or a
non-ASCII letter is matched to that file, not counted as pre-existing."""

from pathlib import Path

import pytest

from forge import sarif, scorecard
from tests.test_compliance import _commit, _repo
from tests.test_security import _result, _sarif

REL = "app/my views/handler.py"
BASE = "def handler(req):\n    return 'ok'\n"
HEAD = "import os\n\n\ndef handler(req):\n    os.system(req.args['cmd'])\n    return 'ok'\n"


@pytest.mark.parametrize(
    ("uri", "path"),
    [
        ("app/my%20views/handler.py", "app/my views/handler.py"),
        ("file:///work/repo/app/my%20views/handler.py", "/work/repo/app/my views/handler.py"),
        ("./src/caf%C3%A9.py", "src/café.py"),
        ("src/100%25.py", "src/100%.py"),
        ("src/100%.py", "src/100%.py"),  # not an escape: left as written
        ("src/plain.py", "src/plain.py"),
    ],
)
def test_uri_escapes_are_decoded(tmp_path: Path, uri: str, path: str) -> None:
    report = _sarif(tmp_path, "r.sarif", "CodeQL", [_result("py/x", uri, 3)])
    [finding] = sarif.load(report)
    assert finding.path == path


@pytest.mark.parametrize(
    "uri",
    [
        "app/my%20views/handler.py",
        "file:///work/repo/app/my%20views/handler.py",
        "app/my views/handler.py",
    ],
)
def test_finding_in_a_file_with_a_space_scores_and_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, uri: str
) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {REL: BASE}, "base")
    head = _commit(repo, {REL: HEAD}, "head")
    report = _sarif(tmp_path, "codeql.sarif", "CodeQL", [_result("py/cmd", uri, 5, severity=9.8)])
    monkeypatch.setenv("FORGE_SARIF", str(report))

    d = scorecard.score(repo, base, head, only=["security"]).dimension("security")
    assert d is not None
    assert d.score == 40
    assert d.gate == "block"
    assert d.extra["pre_existing"] == 0
    assert [(i.path, i.line) for i in d.items] == [(REL, 5)]
