"""CODEOWNERS: a GitLab section's default owners own the section's entries that name none."""

import os
import subprocess
from pathlib import Path

import pytest

from forge import codeowners, globs, profiling

GITLAB = """\
# Code owners
[Documentation] @docs-team
docs/
README.md

^[Frontend] @fe-team @design  # optional section
web/

[Backend][2] @be-team
api/
db/ @dba

[Misc]
scratch/
"""


def _owned(text: str, paths: list[str]) -> list[str]:
    patterns = codeowners.globs(text)
    return [p for p in paths if globs.match_any(p, patterns)]


def test_entries_without_owners_take_the_section_default() -> None:
    paths = ["docs/guide.md", "README.md", "web/app.ts", "api/x.py", "db/schema.sql"]
    assert _owned(GITLAB, paths) == paths


def test_a_section_without_default_owners_owns_nothing_by_itself() -> None:
    assert _owned(GITLAB, ["scratch/notes.md", "src/other.py"]) == []


def test_headings_are_not_paths() -> None:
    assert not any("[" in p for p in codeowners.globs(GITLAB))


def test_default_owners_stop_at_the_next_section() -> None:
    text = "[Docs] @docs\ndocs/\n[Loose]\nloose/\n"
    assert _owned(text, ["docs/a.md", "loose/a.md"]) == ["docs/a.md"]


def test_entries_outside_any_section_still_need_their_own_owner() -> None:
    text = "lonely/\n/src/auth/ @security\n[Docs] @docs\n"
    assert _owned(text, ["lonely/a.py", "src/auth/a.py"]) == ["src/auth/a.py"]


def test_section_name_with_a_hash_and_a_trailing_comment() -> None:
    text = "[C#] @dotnet # the C# code\nsrc/cs/\n"
    assert _owned(text, ["src/cs/App.cs"]) == ["src/cs/App.cs"]


@pytest.mark.parametrize("line", ["[Docs]docs/ @x", "[Docs][two] @x", "[] @x"])
def test_lines_that_are_not_headings_set_no_default(line: str) -> None:
    assert _owned(f"{line}\ndocs/\n", ["docs/a.md"]) == []


def test_github_files_are_read_as_before() -> None:
    text = "# x\n/src/auth/ @a\n*.sql @b\ndocs/api/ @c\nunowned/\n"
    assert codeowners.globs(text) == [
        "src/auth", "src/auth/**", "**/*.sql", "**/*.sql/**", "docs/api", "docs/api/**",
    ]  # fmt: skip


def test_scan_counts_files_a_section_default_owns(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    files = {
        "src/billing/charge.py": "def charge():\n    return 1\n",
        "src/ui/view.py": "X = 1\n",
        "CODEOWNERS": "[Billing] @payments\nsrc/billing/\n",
    }
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e.com"}  # fmt: skip
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "init"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, env=env, capture_output=True)
    by = {f.path: f for f in profiling.scan(repo).files}
    assert by["src/billing/charge.py"].owned
    assert not by["src/ui/view.py"].owned
