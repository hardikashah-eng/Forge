"""``git diff --numstat`` readers see paths as they are on disk and renames as one file.

Without ``-z`` git C-quotes non-ASCII, ``"`` and backslash in paths and writes a rename as
``dir/{old => new}``, so these readers looked up names that aren't on disk.
"""

from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from forge import backtest, baseline, changeset, numstat, scorecard
from forge.scorecard import Scorecard
from tests.test_compliance import _commit, _git, _repo

ACCENTED = "src/caf\u00e9.py"
QUOTED = 'src/q"uote.py'
TEN = "".join(f"V{j} = {j}\n" for j in range(10))
FIVE = "".join(f"A{j} = {j}\n" for j in range(5))


def _rename_pr(tmp_path: Path) -> tuple[Path, str, str]:
    """A PR that edits an accented and a quoted file and renames-with-edit a third one,
    after earlier commits touched all three."""
    repo = _repo(tmp_path)
    _commit(repo, {ACCENTED: "x = 1\n", QUOTED: "y = 1\n", "src/pkg/old.py": TEN}, "first")
    second: dict[str, str | None] = {
        ACCENTED: "x = 2\n",
        QUOTED: "y = 2\n",
        "src/pkg/old.py": TEN + "Z = 0\n",
    }
    base = _commit(repo, second, "second")
    _git(repo, "mv", "src/pkg/old.py", "src/pkg/new.py")
    head = _commit(repo, {ACCENTED: "x = 3\n", QUOTED: "y = 3\n",
                          "src/pkg/new.py": TEN + "Z = 0\nW = 1\n"}, "head")  # fmt: skip
    return repo, base, head


def test_parse_reads_plain_rename_and_binary_records() -> None:
    records = ["1\t0\tsrc/caf\u00e9.py", "2\t1\t", "src/a.py", "lib/b.py", "-\t-\timg/logo.png"]
    raw = "".join(field + "\0" for field in records)
    assert numstat.parse(raw) == [
        numstat.Change("src/caf\u00e9.py", 1, 0),
        numstat.Change("lib/b.py", 2, 1, "src/a.py"),
        numstat.Change("img/logo.png", None, None),
    ]
    assert [c.lines for c in numstat.parse(raw)] == [1, 3, 0]
    assert numstat.parse("") == []


def test_parse_keeps_a_tab_inside_a_path() -> None:
    assert numstat.parse("3\t4\tdocs/a\tb.md\0") == [numstat.Change("docs/a\tb.md", 3, 4)]


def test_parse_rejects_a_truncated_rename() -> None:
    with pytest.raises(ValueError):
        numstat.parse("1\t0\t\0src/a.py\0")


def test_backtest_size_names_files_as_on_disk(tmp_path: Path) -> None:
    repo, base, head = _rename_pr(tmp_path)

    files, lines, paths = backtest._size(repo, base, head)

    assert (files, lines) == (3, 5)  # the rename is one file with its one added line
    assert sorted(paths) == sorted([ACCENTED, QUOTED, "src/pkg/new.py", "src/pkg/old.py"])


def test_backtest_churn_counts_history_of_quoted_and_renamed_files(tmp_path: Path) -> None:
    repo, base, head = _rename_pr(tmp_path)

    _, _, paths = backtest._size(repo, base, head)

    assert backtest._churn(repo, base, paths) == 2  # "first" and "second" touched them


@pytest.mark.parametrize("setting", ["false", "copies"])
def test_sizes_do_not_depend_on_diff_renames_config(tmp_path: Path, setting: str) -> None:
    repo, base, head = _rename_pr(tmp_path)
    member = changeset.Member(name="m", repo=repo, base=base, head=head)
    card = cast(Scorecard, SimpleNamespace(base=base, head=head))
    expected = (
        backtest._size(repo, base, head)[:2],
        baseline._diff_size(repo, base, head),
        changeset._changed_lines(member, card),
    )

    _git(repo, "config", "diff.renames", setting)

    assert expected == ((3, 5), (3, 5), 5)
    assert backtest._size(repo, base, head)[:2] == expected[0]
    assert baseline._diff_size(repo, base, head) == expected[1]
    assert changeset._changed_lines(member, card) == expected[2]


def _merge_history(repo: Path, change: dict[int, dict[str, str | None]]) -> None:
    for i, files in change.items():
        _git(repo, "checkout", "-q", "-b", f"f{i}")
        _commit(repo, files, "f")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--no-ff", f"f{i}", "-m", f"merge {i}")


def _size_signal(repo: Path) -> float | None:
    _git(repo, "checkout", "-q", "-b", "big")
    _commit(repo, {"src/pkg/big.py": "".join(f"W{j} = {j}\n" for j in range(40))}, "big")
    d = scorecard.score(repo, "main", "big", only=["scope"]).dimension("scope")
    assert d is not None
    return {s.id: s.raw for s in d.signals}["size"]


def test_scope_size_counts_history_of_accented_code_files(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _commit(repo, {"src/pkg/__init__.py": ""}, "init")
    _merge_history(repo, {i: {f"src/pkg/m\u00e9{i}.py": TEN} for i in range(12)})

    assert _size_signal(repo) == 4.0  # 40 lines vs a typical 10


@pytest.mark.parametrize("setting", ["true", "false"])
def test_scope_size_counts_renames_like_the_pr_side(tmp_path: Path, setting: str) -> None:
    repo = _repo(tmp_path)
    _git(repo, "config", "diff.renames", setting)
    files: dict[str, str | None] = {"src/pkg/__init__.py": ""}
    files.update({f"src/pkg/a{i}.py": FIVE for i in range(12)})
    _commit(repo, files, "init")
    # each merge renames a 5-line file: 5 lines removed + 5 added, as the PR side counts it
    _merge_history(
        repo, {i: {f"src/pkg/a{i}.py": None, f"src/pkg/b{i}.py": FIVE} for i in range(12)}
    )

    assert _size_signal(repo) == 4.0  # 40 lines vs a typical 10, whatever diff.renames says
