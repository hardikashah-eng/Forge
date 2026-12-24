"""Git output that isn't UTF-8 (old commit messages, Latin-1 sources) must not stop scoring."""

import subprocess
from pathlib import Path

from forge import fluffgroups, scorecard
from forge.context import open_context
from tests.test_compliance import _commit, _git, _repo

LATIN1_E = bytes([0xE9])  # "é" in Latin-1; never valid UTF-8 on its own


def _out(repo: Path, *args: str, data: bytes | None = None) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], input=data, capture_output=True, check=True
    )
    return proc.stdout.decode().strip()


def _raw_commit(repo: Path, files: dict[str, str], message: bytes) -> str:
    """Commit ``files`` with ``message`` stored byte for byte.

    ``git commit`` re-encodes a message that isn't UTF-8, but history imported with
    fast-import (from SVN, CVS or an old git) keeps the raw bytes, so build the object.
    """
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    tree = _out(repo, "write-tree")
    parent = _out(repo, "rev-parse", "HEAD")
    who = "test <test@example.com> 1700000000 +0000"
    head = f"tree {tree}\nparent {parent}\nauthor {who}\ncommitter {who}\n\n"
    sha = _out(repo, "hash-object", "-t", "commit", "-w", "--stdin", data=head.encode() + message)
    _git(repo, "update-ref", "HEAD", sha)
    return sha


def test_risk_reads_history_with_a_latin1_commit_message(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/a.py": "X = 1\n"}, "init")
    _raw_commit(repo, {"src/pkg/a.py": "X = 2\n"}, b"Fix caf" + LATIN1_E + b" rounding\n")
    base = _commit(repo, {"README.md": "docs\n"}, "docs")
    head = _commit(repo, {"src/pkg/a.py": "X = 3\n"}, "change a")

    d = scorecard.score(repo, base, head, only=["risk"]).dimension("risk")

    assert d is not None
    assert d.score is not None


def test_fluff_groups_read_a_latin1_source_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/a.py": "X = 1\n"}, "base")
    (repo / "src/pkg/a.py").write_bytes(
        b"# -*- coding: latin-1 -*-\n# caf" + LATIN1_E + b"\nX = 1\nY = 2\n"
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "latin-1 source")

    with open_context(repo, base, "HEAD") as ctx:
        result = fluffgroups.collect(ctx)

    assert result.head == ctx.head_sha
    assert any("src/pkg/a.py" in g.lines for g in result.groups)  # Y = 2 is grouped


def test_context_git_replaces_undecodable_bytes(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.txt": "a\n"}, "base")
    _raw_commit(repo, {"a.txt": "b\n"}, b"caf" + LATIN1_E + b"\n")

    with open_context(repo, base, "HEAD") as ctx:
        subject = ctx.git("log", "-1", "--format=%s", ctx.head_sha).strip()

    assert subject == "caf\N{REPLACEMENT CHARACTER}"
