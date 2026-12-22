"""Folded (multi-line) trailer values are read as one line, as git unfolds them."""

from pathlib import Path

from forge import report, scorecard
from forge.context import open_context
from forge.mcp_server import check_tests
from tests.test_compliance import _commit, _git, _repo
from tests.test_dim_breaks import LIB, _base

FOLDED_BREAKS = (
    "Strict parse\n\nForge-Breaks: parse needs strict=,\n  callers are updated in the same PR\n"
)


def _commit_message(repo: Path, path: str, text: str, message: str) -> None:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


def test_folded_trailer_value_is_one_line(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "a\n"}, "base")
    _commit_message(repo, "b.txt", "b\n", "Scope\n\nForge-Scope: src/auth/**,\n  docs/**\nOther: x")

    with open_context(repo, base, "HEAD") as ctx:
        assert ctx.trailers("Forge-Scope") == ["src/auth/**, docs/**"]
        assert ctx.trailers("Other") == ["x"]


def test_trailer_keys_match_case_insensitively(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "a\n"}, "base")
    _commit_message(repo, "b.txt", "b\n", "Lower\n\nforge-test-change: new runner flag")

    with open_context(repo, base, "HEAD") as ctx:
        assert ctx.trailers("Forge-Test-Change") == ["new runner flag"]


def test_folded_breaks_declaration_keeps_the_scorecard_table_intact(tmp_path: Path) -> None:
    repo, base = _base(tmp_path)
    changed = LIB.replace("def parse(text: str)", "def parse(text: str, strict: bool)")
    _commit_message(repo, "src/pkg/lib.py", changed, FOLDED_BREAKS)

    card = scorecard.score(repo, base, "HEAD", only=["breaks"])

    breaks = card.dimension("breaks")
    assert breaks is not None
    assert breaks.gate == "review"  # declared
    reason = breaks.reasons[0]
    assert "\n" not in reason
    assert reason.endswith("declared: parse needs strict=, callers are updated in the same PR")
    rows = [
        line
        for line in report.scorecard_markdown(card).splitlines()
        if line.startswith("| Breaks ") or line.startswith("  callers")
    ]
    assert len(rows) == 1
    assert rows[0].endswith("callers are updated in the same PR |")


def test_check_tests_unfolds_test_change_declarations(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "a\n"}, "base")
    _commit_message(
        repo,
        "b.txt",
        "b\n",
        "Runner\n\nForge-Test-Change: the slow suite moves to nightly,\n  see the CI doc",
    )

    out = check_tests(str(repo), base, "HEAD")

    assert out["declared"] == ["the slow suite moves to nightly, see the CI doc"]
