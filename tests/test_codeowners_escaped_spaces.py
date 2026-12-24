"""CODEOWNERS paths with escaped spaces (``My\\ Folder/``) are owned, not split in two."""

import subprocess
from pathlib import Path

from forge import codeowners, globs, profiling

CODEOWNERS = "/My\\ Folder/ @team\nsrc/Payment\\ Service/** @pay\n"


def _owned(text: str, paths: list[str]) -> list[str]:
    patterns = codeowners.globs(text)
    return [p for p in paths if globs.match_any(p, patterns)]


def test_an_escaped_space_is_part_of_the_path() -> None:
    paths = ["My Folder/a.py", "src/Payment Service/x/y.py", "My/a.py", "Folder/a.py"]
    assert _owned(CODEOWNERS, paths) == ["My Folder/a.py", "src/Payment Service/x/y.py"]


def test_fields_split_on_unescaped_whitespace_only() -> None:
    assert codeowners.fields("/My\\ Folder/  @a\t@b") == ["/My Folder/", "@a", "@b"]
    assert codeowners.fields("docs/ @a") == ["docs/", "@a"]
    assert codeowners.fields("") == []


def test_an_escaped_path_with_no_owner_owns_nothing() -> None:
    assert codeowners.globs("/My\\ Folder/\n") == []


def test_unescaped_patterns_are_unchanged() -> None:
    text = "# x\n/src/auth/ @a\n*.sql @b\ndocs/api/ @c\n[Section]\nlonely\n"
    assert codeowners.globs(text) == [
        "src/auth",
        "src/auth/**",
        "**/*.sql",
        "**/*.sql/**",
        "docs/api",
        "docs/api/**",
    ]


def test_scan_marks_files_in_an_escaped_folder_as_owned(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    files = {
        "My Folder/pay.py": "def pay():\n    return 1\n",
        "app/ui.py": "x = 1\n",
        ".github/CODEOWNERS": "/My\\ Folder/ @payments\n",
    }
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    for args in (
        ["init", "-q", "-b", "main"],
        ["config", "user.email", "t@e.com"],
        ["config", "user.name", "t"],
        ["add", "-A"],
        ["commit", "-q", "-m", "init"],
    ):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    by = {f.path: f for f in profiling.scan(repo).files}
    assert by["My Folder/pay.py"].owned
    assert not by["app/ui.py"].owned
