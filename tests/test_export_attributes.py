"""Exported trees are the committed trees: ``.gitattributes`` export rules don't apply.

``gitutil.export_tree`` used ``git archive``, which obeys the archived tree's own
``.gitattributes``. A PR that added ``src/bad.py export-ignore`` there removed
``src/bad.py`` from the head tree every dimension reads, so its findings vanished and the
gate passed; ``export-subst`` rewrote files before they were checked.
"""

import os
import subprocess
from pathlib import Path

import pytest

from forge import gitutil, scorecard
from forge.context import open_context

NESTED = (
    "def f(x: int) -> int:\n"
    "    if x:\n"
    "        if x > 1:\n"
    "            if x > 2:\n"
    "                if x > 3:\n"
    "                    if x > 4:\n"
    "                        if x > 5:\n"
    "                            return x\n"
    "    return 0\n"
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "Dev")
    _git(repo, "config", "commit.gpgsign", "false")
    return repo


def _commit(repo: Path, files: dict[str, str], message: str = "change") -> str:
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _export(repo: Path, rev: str, tmp_path: Path) -> Path:
    return gitutil.export_tree(repo, rev, tmp_path / "out" / "tree")


def _blob(repo: Path, rev: str, rel: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(repo), "cat-file", "blob", f"{rev}:{rel}"],
        capture_output=True,
        check=True,
    ).stdout


# ── export rules in .gitattributes ──────────────────────────────────────────────────


def test_a_file_marked_export_ignore_is_still_exported(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    sha = _commit(repo, {"src/bad.py": NESTED, ".gitattributes": "src/bad.py export-ignore\n"})

    tree = _export(repo, sha, tmp_path)

    assert (tree / "src" / "bad.py").read_text(encoding="utf-8") == NESTED


def test_a_folder_marked_export_ignore_is_still_exported(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    test_file = "def test_one() -> None:\n    assert 1\n"
    files = {"tests/test_one.py": test_file, "lib.py": "X = 1\n"}
    sha = _commit(repo, {**files, ".gitattributes": "/tests export-ignore\n"})

    tree = _export(repo, sha, tmp_path)

    assert (tree / "tests" / "test_one.py").read_text(encoding="utf-8") == test_file
    assert (tree / "lib.py").is_file()


def test_a_file_marked_export_subst_keeps_its_committed_bytes(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    text = 'VERSION = "$Format:%H$"\nBLANKS = "$Format:%n%n%n$"\n'
    sha = _commit(repo, {"pkg/version.py": text, ".gitattributes": "*.py export-subst\n"})

    tree = _export(repo, sha, tmp_path)

    assert (tree / "pkg" / "version.py").read_bytes() == _blob(repo, sha, "pkg/version.py")


def test_the_scoring_context_reads_a_file_its_pr_marks_export_ignore(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _commit(repo, {"src/calc.py": "def add(a: int, b: int) -> int:\n    return a + b\n"})
    _git(repo, "checkout", "-q", "-b", "pr")
    _commit(repo, {"src/bad.py": NESTED, ".gitattributes": "src/bad.py export-ignore\n"})

    with open_context(repo, "main", "pr") as ctx:
        assert "src/bad.py" in ctx.changed
        assert ctx.read("head", "src/bad.py") == NESTED


def test_complexity_scores_a_file_its_pr_marks_export_ignore(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _commit(repo, {"src/calc.py": "def add(a: int, b: int) -> int:\n    return a + b\n"})
    _git(repo, "checkout", "-q", "-b", "plain")
    _commit(repo, {"src/bad.py": NESTED})
    _git(repo, "checkout", "-q", "-b", "hidden")
    _commit(repo, {".gitattributes": "src/bad.py export-ignore\n"})

    plain = scorecard.score(repo, "main", "plain", only=["complexity"]).dimension("complexity")
    hidden = scorecard.score(repo, "main", "hidden", only=["complexity"]).dimension("complexity")

    assert plain is not None and hidden is not None
    assert plain.score is not None
    assert (hidden.score, hidden.gate) == (plain.score, plain.gate)
    assert [i.path for i in hidden.items] == [i.path for i in plain.items]


# ── what archive + tar already did, kept ────────────────────────────────────────────


def test_modes_symlinks_and_contents_match_the_commit(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "bin").mkdir()
    (repo / "bin" / "run.sh").write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    (repo / "bin" / "run.sh").chmod(0o755)
    (repo / "docs").mkdir()
    (repo / "docs" / "README.md").symlink_to("../README.md")
    sha = _commit(repo, {"README.md": "hello\n"})

    tree = _export(repo, sha, tmp_path)

    assert (tree / "bin" / "run.sh").stat().st_mode & 0o777 == 0o755
    assert (tree / "README.md").stat().st_mode & 0o777 == 0o644
    assert os.readlink(tree / "docs" / "README.md") == "../README.md"
    assert (tree / "docs" / "README.md").read_text(encoding="utf-8") == "hello\n"
    assert sorted(p.name for p in tree.parent.iterdir()) == ["tree"]  # no scratch files left


def test_line_ending_attributes_no_longer_rewrite_files(tmp_path: Path) -> None:
    """A deliberate change: archive converted to CRLF for ``eol=crlf``; the export is now
    the committed blob, the same bytes ``git diff`` numbered the lines of."""
    repo = _repo(tmp_path)
    sha = _commit(repo, {"app.py": "A = 1\nB = 2\n", ".gitattributes": "*.py text eol=crlf\n"})

    tree = _export(repo, sha, tmp_path)

    assert (tree / "app.py").read_bytes() == _blob(repo, sha, "app.py") == b"A = 1\nB = 2\n"


def test_a_file_name_that_is_not_utf8_is_exported(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    raw = os.fsencode(repo) + b"/caf\xe9.py"
    with open(raw, "wb") as fh:
        fh.write(b"X = 1\n")
    sha = _commit(repo, {})

    tree = _export(repo, sha, tmp_path)

    assert (tree / os.fsdecode(b"caf\xe9.py")).read_bytes() == b"X = 1\n"


def test_a_submodule_is_an_empty_folder(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    first = _commit(repo, {"a.py": "A = 1\n"})
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{first},vendor/lib")
    _git(repo, "commit", "-q", "-m", "submodule")

    tree = _export(repo, "HEAD", tmp_path)

    assert (tree / "vendor" / "lib").is_dir()
    assert list((tree / "vendor" / "lib").iterdir()) == []


@pytest.mark.parametrize(
    ("links", "bad"),
    [
        ({"abs": "/etc/hostname"}, "abs"),
        ({"up": "../outside"}, "up"),
        # each link alone stays inside; together ``d/d/..`` is the folder above the tree
        ({"d": ".", "sub/escape": "../d/d/.."}, "sub/escape"),
    ],
)
def test_a_symlink_out_of_the_tree_is_refused(
    tmp_path: Path, links: dict[str, str], bad: str
) -> None:
    repo = _repo(tmp_path)
    for name, target in links.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).symlink_to(target)
    sha = _commit(repo, {"a.py": "A = 1\n"})

    with pytest.raises(gitutil.GitError, match=f"refusing to export {bad}"):
        _export(repo, sha, tmp_path)


def test_an_unknown_revision_is_a_git_error(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _commit(repo, {"a.py": "A = 1\n"})

    with pytest.raises(gitutil.GitError):
        _export(repo, "no-such-branch", tmp_path)
