"""A revision git can't resolve is an input error, and report tables survive odd text.

`forge explain` and `forge tests run` exit 2 with a one-line message on stderr, like
`forge check` and `forge score`. Markdown tables keep one row per finding when a file
name, rule id or message holds a `|` or a line break.
"""

import json
import re
import subprocess
from pathlib import Path

import pytest

from forge import cli, report
from forge.compliance import LanguageResult, ScoredFinding, Verdict
from forge.dimensions import DimensionResult, Item
from forge.findings import Finding
from forge.scorecard import Scorecard

_CELL_SPLIT = re.compile(r"(?<!\\)\|")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    (path / "app.py").write_text("X = 1\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    return path


@pytest.mark.parametrize(
    "argv",
    [
        ["explain", "complexity", "--base", "no-such-rev"],
        ["tests", "run", "--base", "no-such-rev", "--allow-exec", "--out", "evidence.json"],
    ],
)
def test_bad_revision_is_an_input_error_not_a_traceback(
    repo: Path, argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main([*argv, "--repo", str(repo)]) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith("forge: ") and "no-such-rev" in err


def test_unknown_dimension_is_reported_on_stderr(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["explain", "nope", "--repo", str(repo), "--base", "HEAD"]) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert "unknown dimension 'nope'" in err


def _table_rows(text: str) -> list[list[str]]:
    rows = [line for line in text.splitlines() if line.startswith("|")]
    return [_CELL_SPLIT.split(line)[1:-1] for line in rows]


def _assert_tables_intact(text: str) -> None:
    """Every row of each table has as many cells as its header."""
    width = 0
    for line in text.splitlines():
        if not line.startswith("|"):
            width = 0
            continue
        cells = len(_CELL_SPLIT.split(line)) - 2
        width = width or cells
        assert cells == width, line


_ODD_PATH = "src/a|b.py"
_ODD_MESSAGE = "first line\nsecond | line"


def _finding() -> ScoredFinding:
    finding = Finding(kind="lint", tool="ruff", code="E1|2", path=_ODD_PATH, line=3,
                      message=_ODD_MESSAGE, snippet="x", rule_id="R|1", tier="defect")  # fmt: skip
    return ScoredFinding(finding=finding, penalty_key="lint", penalty=5)


def test_compliance_table_keeps_one_row_per_finding() -> None:
    lang = LanguageResult(language="python", status="scored", score=95, new=[_finding()])
    verdict = Verdict(base="b" * 40, head="h" * 40, policy_revision="p" * 40, score=95,
                      gate="pass", reasons=[], incomplete_evidence=[], languages=[lang],
                      standards_sources={}, fingerprint="f" * 64)  # fmt: skip
    text = report.markdown(verdict)
    _assert_tables_intact(text)
    row = next(r for r in _table_rows(text) if "a\\|b.py" in "".join(r))
    assert row[2].strip() == "`src/a\\|b.py:3`"
    assert row[4].strip() == "first line second \\| line"


def test_explain_and_scorecard_tables_keep_one_row_per_item() -> None:
    dim = DimensionResult(id="scope", title="Scope", direction="lower_is_better", score=10,
                          reasons=["touches a|b\nand more"],
                          items=[Item(signal="files", path=_ODD_PATH, line=0,
                                      message=_ODD_MESSAGE)])  # fmt: skip
    card = Scorecard(base="b" * 40, head="h" * 40, policy_revision="p" * 40, gate="pass",
                     dimensions=[dim], fingerprint="f" * 64)  # fmt: skip
    text = report.scorecard_markdown(card)
    _assert_tables_intact(text)
    assert "| `src/a\\|b.py` | first line second \\| line |" in text
    assert "| touches a\\|b and more |" in text


def test_advisory_table_escapes_tool_rule_path_and_message(tmp_path: Path) -> None:
    result = {"ruleId": "rule|x", "message": {"text": "a | b"},
              "locations": [{"physicalLocation": {"artifactLocation": {"uri": _ODD_PATH},
                                                  "region": {"startLine": 4}}}]}  # fmt: skip
    run = {"tool": {"driver": {"name": "LLM|reviewer"}}, "results": [result]}
    doc = {"version": "2.1.0", "runs": [run]}
    path = tmp_path / "advisory.sarif"
    path.write_text(json.dumps(doc), encoding="utf-8")
    text = report.advisory_markdown([path])
    _assert_tables_intact(text)
    assert "| LLM\\|reviewer | `src/a\\|b.py:4` | rule\\|x | a \\| b |" in text
