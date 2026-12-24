"""Provenance reads each added file's name the way git writes it in a diff and in blame.

git puts a tab after a name with a space in it (``+++ b/my notes.py<TAB>``) and C-quotes a
name with a quote, a backslash or (by default) non-ASCII characters
(``+++ "b/caf\\303\\251.py"``). And under ``-U0`` an added line whose text starts with
``++ `` reads ``+++ …``, like a file header.
"""

import json
import subprocess
from pathlib import Path

import pytest

from forge import cli, provenance
from tests.test_compliance import _commit, _repo


def _agent_note(repo: Path, commit: str, path: str, start: int, end: int) -> None:
    record = {
        "version": "0.1",
        "tool": {"name": "claude-code"},
        "files": [{"path": path, "conversations": [{
            "contributor": {"type": "ai", "model_id": "anthropic/claude-opus-5-5"},
            "ranges": [{"start_line": start, "end_line": end}]}]}],
    }  # fmt: skip
    subprocess.run(
        ["git", "-C", str(repo), "notes", "--ref", "refs/notes/agent-trace", "add",
         "-m", json.dumps(record), commit],
        check=True, capture_output=True,
    )  # fmt: skip


def _summary(repo: Path, base: str, head: str) -> provenance.Summary:
    sources = provenance.load_notes(repo, provenance.commits(repo, base, head))
    return provenance.attribute(repo, base, head, sources)


@pytest.mark.parametrize(
    "name", ["my notes.py", "docs/a b/c.py", "café.py", 'we"ird.py', "back\\slash.py"]
)
def test_special_file_names_are_attributed(tmp_path: Path, name: str) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"keep.py": "k = 1\n"}, "base")
    head = _commit(repo, {name: "a = 1\nb = 2\nc = 3\n"}, "an agent adds a file")
    _agent_note(repo, head, name, 1, 2)
    s = _summary(repo, base, head)
    assert dict(s.files) == {name: {"ai": 2, "unknown": 1}}
    assert s.lines == 3


def test_a_line_starting_with_plus_plus_is_not_a_file_header(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    lines = [f"line {i}\n" for i in range(1, 11)]
    base = _commit(repo, {"notes.md": "".join(lines)}, "base")
    lines[1] = "++ counter\n"  # under -U0 this reads "+++ counter"
    lines[4] = "++ b/ghost.py\n"  # and this one "+++ b/ghost.py"
    head = _commit(repo, {"notes.md": "".join([*lines, "last\n"])}, "edit")
    assert provenance._added_lines(repo, base, head) == {"notes.md": [2, 5, 11]}
    assert _summary(repo, base, head).lines == 3


def test_score_shows_provenance_for_a_file_with_a_space(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"keep.py": "k = 1\n"}, "base")
    head = _commit(repo, {"my notes.py": "a = 1\n"}, "head")
    args = ["score", "--repo", str(repo), "--base", base, "--head", head]
    cli.main([*args, "--only", "complexity", "--provenance"])
    out = capsys.readouterr().out
    assert "Provenance (not scored): 1 added lines" in out
    assert "| `my notes.py` | 0 | 0 | 0 | 1 |" in out


@pytest.mark.parametrize(
    ("printed", "name"),
    [
        ("plain.py", "plain.py"),
        ('"caf\\303\\251.py"', "café.py"),
        ('"a\\tb\\\\c\\"d\\n.py"', 'a\tb\\c"d\n.py'),
    ],
)
def test_git_path_reads_c_quoted_names(printed: str, name: str) -> None:
    assert provenance._git_path(printed) == name
