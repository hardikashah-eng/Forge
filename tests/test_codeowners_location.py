"""Auto-approval reads the CODEOWNERS file GitHub uses (.github/, then root, then docs/)."""

from __future__ import annotations

from pathlib import Path

import pytest

from forge import autoapprove, globs
from forge.autoapprove import decide
from forge.policy import AutoApprovePolicy


def _owners(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _owned(root: Path, paths: list[str]) -> list[str]:
    patterns = autoapprove.codeowners_patterns(root)
    return [p for p in paths if globs.match_any(p, patterns)]


PATHS = ["src/auth/login.py", "README.md", "guide/intro.md"]


def test_github_dir_wins_over_root(tmp_path: Path) -> None:
    _owners(tmp_path, "CODEOWNERS", "/README.md @docs\n")
    _owners(tmp_path, ".github/CODEOWNERS", "/src/auth/ @sec\n")
    assert _owned(tmp_path, PATHS) == ["src/auth/login.py"]


def test_root_wins_over_docs(tmp_path: Path) -> None:
    _owners(tmp_path, "docs/CODEOWNERS", "/guide/ @docs\n")
    _owners(tmp_path, "CODEOWNERS", "/README.md @docs\n")
    assert _owned(tmp_path, PATHS) == ["README.md"]


@pytest.mark.parametrize("rel", [".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS"])
def test_each_location_is_read_alone(tmp_path: Path, rel: str) -> None:
    _owners(tmp_path, rel, "/src/auth/ @sec\n")
    assert _owned(tmp_path, PATHS) == ["src/auth/login.py"]


def test_gitlab_section_headers_own_nothing(tmp_path: Path) -> None:
    _owners(tmp_path, ".github/CODEOWNERS", "[Docs] @docs\n/src/auth/ @sec\n")
    patterns = autoapprove.codeowners_patterns(tmp_path)
    assert patterns == ["src/auth", "src/auth/**"]
    assert not globs.match_any("[Docs]", patterns)


def test_a_pr_owned_only_in_the_github_file_needs_a_person(tmp_path: Path) -> None:
    _owners(tmp_path, "CODEOWNERS", "/README.md @docs\n")
    _owners(tmp_path, ".github/CODEOWNERS", "/src/auth/ @sec\n")
    policy = AutoApprovePolicy(mode="dry_run", authors="anyone")
    d = decide(policy, "pass", ["src/auth/login.py"], 5, "person", True, {"rules": []},
               autoapprove.codeowners_patterns(tmp_path))  # fmt: skip
    assert not d.qualifies
    assert d.reasons == ["touches protected paths: `src/auth/login.py`"]
