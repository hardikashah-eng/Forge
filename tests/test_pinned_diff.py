"""Scores read from ``git diff`` don't depend on the machine's git config or environment.

Each test scores the same two commits twice: with git's defaults, and with a setting a
developer's laptop might have and CI doesn't. The changed lines must be the same.
"""

import subprocess
from pathlib import Path

import pytest

from forge import gitdiff, provenance
from forge.context import open_context
from tests.test_compliance import _commit, _repo

BASE = "".join(f"{c}\n" for c in "abcdefgh")
HEAD = BASE.replace("b\n", "B\n").replace("g\n", "G\n")  # lines 2 and 7 change

# A pair whose hunks differ between git's diff algorithms: myers (the default) adds
# lines 1, 5 and 8; histogram and patience add lines 1 and 3-7.
ALGO_BASE = "".join(f"{c}\n" for c in ["b", "}", "a", "c", "a", "d", "d", "d"])
ALGO_HEAD = "".join(f"{c}\n" for c in ["d", "b", "a", "d", "a", "d", "d", "}"])


def _user_config(monkeypatch: pytest.MonkeyPatch, settings: dict[str, str]) -> None:
    """Git config as if from the user's ~/.gitconfig, for every git run in the test."""
    monkeypatch.setenv("GIT_CONFIG_COUNT", str(len(settings)))
    for i, (key, value) in enumerate(settings.items()):
        monkeypatch.setenv(f"GIT_CONFIG_KEY_{i}", key)
        monkeypatch.setenv(f"GIT_CONFIG_VALUE_{i}", value)


def _external_diff(tmp_path: Path) -> str:
    script = tmp_path / "ext-diff.sh"
    script.write_text("#!/bin/sh\necho external diff for $1\n", encoding="utf-8")
    script.chmod(0o755)
    return str(script)


def _line_changes(repo: Path, base: str, head: str, path: str) -> tuple[set[int], set[int]]:
    with open_context(repo, base, head) as ctx:
        return ctx.line_changes(path)


def _pr(tmp_path: Path, before: str, after: str, path: str = "f.txt") -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {path: before}, "base")
    head = _commit(repo, {path: after}, "head")
    return repo, base, head


def test_changed_lines_with_git_defaults(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, BASE, HEAD)
    assert _line_changes(repo, base, head, "f.txt") == ({2, 7}, {2, 7})


@pytest.mark.parametrize(
    "settings",
    [
        {"color.diff": "always"},  # escape codes before every @@: no lines changed
        {"color.ui": "always"},
        {"diff.interHunkContext": "10"},  # one hunk over lines 2-7: 3-6 read as changed
        {"diff.context": "5"},
        {"diff.noprefix": "true", "diff.mnemonicPrefix": "true"},
        {"diff.suppressBlankEmpty": "true", "diff.indentHeuristic": "false"},
    ],
    ids=lambda s: ",".join(s),
)
def test_changed_lines_ignore_user_diff_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settings: dict[str, str]
) -> None:
    repo, base, head = _pr(tmp_path, BASE, HEAD)
    _user_config(monkeypatch, settings)
    assert _line_changes(repo, base, head, "f.txt") == ({2, 7}, {2, 7})


def test_changed_lines_ignore_an_external_diff_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, head = _pr(tmp_path, BASE, HEAD)
    _user_config(monkeypatch, {"diff.external": _external_diff(tmp_path)})
    assert _line_changes(repo, base, head, "f.txt") == ({2, 7}, {2, 7})


@pytest.mark.parametrize(
    "variable, value",
    [("GIT_DIFF_OPTS", "--unified=5"), ("GIT_EXTERNAL_DIFF", None)],
)
def test_changed_lines_ignore_git_diff_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variable: str, value: str | None
) -> None:
    repo, base, head = _pr(tmp_path, BASE, HEAD)
    monkeypatch.setenv(variable, value or _external_diff(tmp_path))
    assert _line_changes(repo, base, head, "f.txt") == ({2, 7}, {2, 7})


def test_changed_lines_ignore_a_local_textconv_driver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A machine-local attribute (not committed) sends the file through an upper-casing
    # filter: base and head then read the same and the change disappears.
    repo, base, head = _pr(tmp_path, BASE, HEAD)
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "attributes").write_text("*.txt diff=upper\n", encoding="utf-8")
    _user_config(monkeypatch, {"diff.upper.textconv": "tr a-z A-Z <"})
    assert _line_changes(repo, base, head, "f.txt") == ({2, 7}, {2, 7})


@pytest.mark.parametrize("algorithm", ["histogram", "patience", "minimal"])
def test_changed_lines_use_one_diff_algorithm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, algorithm: str
) -> None:
    repo, base, head = _pr(tmp_path, ALGO_BASE, ALGO_HEAD)
    expected = ({1, 5, 8}, {2, 3, 4})
    assert _line_changes(repo, base, head, "f.txt") == expected
    _user_config(monkeypatch, {"diff.algorithm": algorithm})
    assert _line_changes(repo, base, head, "f.txt") == expected


def test_changed_lines_of_a_file_that_is_not_utf8(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"f.txt": "a = 1\n"}, "base")
    (repo / "f.txt").write_bytes(b"a = 1\nb = '\xe9t\xe9'\n")  # Latin-1
    subprocess.run(["git", "-C", str(repo), "commit", "-qam", "latin-1"], check=True)
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    assert _line_changes(repo, base, head, "f.txt") == ({2}, set())


# ── provenance reads file names from the patch ────────────────────────────────────────


def _added(repo: Path, base: str, head: str) -> dict[str, int]:
    summary = provenance.attribute(repo, base, head, provenance.Sources())
    return {path: sum(counts.values()) for path, counts in summary.files.items()}


@pytest.mark.parametrize(
    "settings",
    [
        {"diff.noprefix": "true"},  # "+++ f.txt": no b/, so no file was read
        {"diff.mnemonicPrefix": "true"},
        {"color.diff": "always"},
        {"diff.interHunkContext": "10"},
        {"core.quotePath": "true"},
    ],
    ids=lambda s: ",".join(s),
)
def test_provenance_ignores_user_diff_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settings: dict[str, str]
) -> None:
    repo, base, head = _pr(tmp_path, BASE, HEAD)
    assert _added(repo, base, head) == {"f.txt": 2}
    _user_config(monkeypatch, settings)
    assert _added(repo, base, head) == {"f.txt": 2}


def test_provenance_reads_non_ascii_file_names(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path, "a = 1\n", "a = 1\nb = 2\n", path="caf\u00e9.py")
    assert _added(repo, base, head) == {"caf\u00e9.py": 1}


# ── the pinned command itself ─────────────────────────────────────────────────────────


def test_patch_environment_drops_diff_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_DIFF_OPTS", "--unified=5")
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", "/bin/false")
    monkeypatch.setenv("FORGE_KEEP_ME", "1")
    env = gitdiff.environment()
    assert "GIT_DIFF_OPTS" not in env and "GIT_EXTERNAL_DIFF" not in env
    assert env["FORGE_KEEP_ME"] == "1"


def test_caller_arguments_come_after_the_pinned_options() -> None:
    cmd = gitdiff.command(Path("/r"), "-U0", "a", "b", "--", "x.py")
    assert cmd[:3] == ["git", "-C", "/r"]
    assert cmd[cmd.index("diff") + 1 :][-5:] == ["-U0", "a", "b", "--", "x.py"]
    assert "--no-ext-diff" in cmd and "--no-textconv" in cmd and "--no-color" in cmd
