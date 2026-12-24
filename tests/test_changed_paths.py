"""Changed and deleted paths come back as they are on disk, whatever characters they hold.

Without ``-z``, ``git diff --name-only`` C-quotes a path with a non-ASCII byte, a double
quote or a backslash, so ``src/calç.py`` came back as ``"src/cal\\303\\247.py"``: it matched
no language, and Compliance passed a PR whose only change was in that file.
"""

import subprocess
from pathlib import Path

from forge import compliance, gitutil

NAMES = ["plain.py", "with space.py", "café.py", 'quo"te.py', "back\\slash.py", "日本.py"]


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "test")
    return repo


def _commit(repo: Path, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def test_changed_and_deleted_paths_are_not_quoted(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "src").mkdir()
    base = _commit(repo, "base")
    for name in NAMES:
        (repo / "src" / name).write_text("x = 1\n", encoding="utf-8")
    added = _commit(repo, "add")
    for name in NAMES:
        (repo / "src" / name).unlink()
    removed = _commit(repo, "remove")

    expected = sorted(f"src/{name}" for name in NAMES)
    assert gitutil.changed_files(repo, base, added) == expected
    assert gitutil.deleted_files(repo, added, removed) == expected


def test_code_in_a_non_ascii_file_is_scored(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "src" / "pkg").mkdir(parents=True)
    (repo / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    base = _commit(repo, "base")
    code = "def calc(expr: str) -> object:\n    return eval(expr)\n"
    (repo / "src" / "pkg" / "calç.py").write_text(code, encoding="utf-8")
    head = _commit(repo, "head")

    verdict = compliance.check(repo, base, head)

    (python,) = verdict.languages
    assert python.files == ["src/pkg/calç.py"]
    assert "no code files changed, so there is nothing to score" not in verdict.reasons
