"""File names are passed to git as file names, never as pathspec patterns.

Git reads every path after ``--`` as a pattern, so ``app/[id].ts`` also matched
``app/i.ts`` and ``app/d.ts``, and ``:x.py`` meant ``x.py``. Changed-line sets
(``Context.line_changes``, read by every dimension), Risk's per-file history, custom
dimensions' history metric and fluff groups' per-file diffs then mixed in other files'
hunks and commits.
"""

from pathlib import Path

import pytest

from forge import custom_dimensions, fluffgroups, gitutil, scorecard
from forge.context import open_context
from tests.test_compliance import _commit, _repo

BRACKETS = "web/app/[id].ts"  # a dynamic route, as Next.js names them
TWIN = "web/app/i.ts"  # what [id] matches as a glob
COLON = ":x.py"
PLAIN = "x.py"


def _pr(tmp_path: Path) -> tuple[Path, str, str]:
    """Base has four files; the PR adds one line to the bracketed and colon files and
    rewrites their look-alikes completely."""
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {BRACKETS: "a\n", TWIN: "b\n", COLON: "c\n", PLAIN: "d\n"},
        "base",
    )
    head = _commit(
        repo,
        {
            BRACKETS: "a\na2\n",
            TWIN: "B1\nB2\nB3\nB4\nB5\n",
            COLON: "c\nc2\n",
            PLAIN: "D1\nD2\nD3\nD4\nD5\n",
        },
        "head",
    )
    return repo, base, head


def test_literal_pathspec_prefixes_the_name() -> None:
    assert gitutil.literal_pathspec("a[1].py") == ":(literal)a[1].py"
    assert gitutil.literal_pathspec(":x.py") == ":(literal):x.py"


@pytest.mark.parametrize("value", ["1", "true", "YES", "on", "2"])
def test_literal_pathspec_leaves_names_alone_when_git_already_reads_them_literally(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("GIT_LITERAL_PATHSPECS", value)
    assert gitutil.literal_pathspec("a[1].py") == "a[1].py"


@pytest.mark.parametrize("value", ["", "0", "false", "off", "no"])
def test_literal_pathspec_prefixes_when_the_variable_is_off(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("GIT_LITERAL_PATHSPECS", value)
    assert gitutil.literal_pathspec("a[1].py") == ":(literal)a[1].py"


def test_line_changes_read_only_the_named_file(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path)
    with open_context(repo, base, head) as ctx:
        assert ctx.line_changes(BRACKETS) == ({2}, set())
        assert ctx.line_changes(COLON) == ({2}, set())
        assert ctx.line_changes(TWIN) == ({1, 2, 3, 4, 5}, {1})
        assert ctx.line_changes(PLAIN) == ({1, 2, 3, 4, 5}, {1})


@pytest.mark.parametrize("env", [None, "1"])
def test_line_changes_are_right_whatever_git_literal_pathspecs_says(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: str | None
) -> None:
    if env is None:
        monkeypatch.delenv("GIT_LITERAL_PATHSPECS", raising=False)
    else:
        monkeypatch.setenv("GIT_LITERAL_PATHSPECS", env)
    repo, base, head = _pr(tmp_path)
    with open_context(repo, base, head) as ctx:
        assert ctx.line_changes(BRACKETS) == ({2}, set())


def test_fluff_groups_diff_only_the_named_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"[a].py": "x = 1\n", "a.py": "y = 1\n"}, "base")
    head = _commit(
        repo, {"[a].py": "x = 1\nx2 = 2\n", "a.py": "y = 0\ny1 = 1\ny2 = 2\ny3 = 3\n"}, "head"
    )
    with open_context(repo, base, head) as ctx:
        changes, _ = fluffgroups.changes_of(ctx)
    by_path = {c.path: c for c in changes}
    bracket_lines = {n for h in by_path["[a].py"].hunks for n in h.added}
    assert bracket_lines == {2}


def test_custom_history_counts_only_the_named_files_commits(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _commit(repo, {"[a].py": "x = 1\n", "a.py": "y = 1\n"}, "init")
    for i in range(3):
        _commit(repo, {"a.py": f"y = {i + 2}\n"}, f"fix bug {i} in a")
    base = _commit(repo, {"[a].py": "x = 2\n"}, "fix bug in [a]")
    head = _commit(repo, {"[a].py": "x = 3\n"}, "change")
    with open_context(repo, base, head) as ctx:
        measured = custom_dimensions._history(ctx, ["[a].py"], {"metric": "churn"})
    assert measured.value == 2.0  # init and its own fix, not a.py's three


def test_risk_history_counts_only_the_named_files_commits(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _commit(repo, {"src/car/__init__.py": "", "src/car/[a].py": "X = 1\n", "src/car/a.py": ""},
            "init")  # fmt: skip
    for i in range(5):  # bug fixes to a.py only
        _commit(repo, {"src/car/a.py": f"Y = {i}\n"}, f"fix bug {i} in a")
    base = _commit(repo, {"src/car/[a].py": "X = 2\n"}, "tidy")
    head = _commit(repo, {"src/car/[a].py": "X = 3\n"}, "change")

    risk = scorecard.score(repo, base, head, only=["risk"]).dimension("risk")

    assert risk is not None
    signals = {s.id: s.raw for s in risk.signals}
    assert (signals["bugfix"], signals["churn"]) == (0, 2)  # init and tidy only
