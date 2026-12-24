"""Fluff groups for Python files that start with a UTF-8 byte order mark.

Python runs such a file (it drops the mark when it reads the bytes), but ``ast.parse`` on
the decoded text rejects it. Grouping drops the mark first, so a BOM file is grouped like
any other instead of being listed as "does not parse", and taking a group out of it is
checked the same way.
"""

from pathlib import Path

import pytest

from forge import cli, fluffgroups
from forge.context import open_context
from forge.fluffgroups import FileChange
from tests.test_compliance import _commit, _repo

BOM = "\ufeff"

UTIL_BASE = "import os\n\n\ndef old() -> str:\n    return os.sep\n"
UTIL_HEAD = UTIL_BASE + "\n\ndef helper() -> int:\n    return 1\n"
APP_BASE = "from pkg import util\n\n\ndef main() -> int:\n    return 0\n"
APP_HEAD = "from pkg import util\n\n\ndef main() -> int:\n    return util.helper()\n"


def _changes(bom: str) -> list[FileChange]:
    return [
        FileChange.of("pkg/util.py", bom + UTIL_BASE, bom + UTIL_HEAD),
        FileChange.of("pkg/app.py", bom + APP_BASE, bom + APP_HEAD),
    ]


def test_bom_files_group_like_plain_ones() -> None:
    """A new unit and its call site in another file: one group, with or without a mark."""
    plain = fluffgroups.group(_changes(""))
    marked = fluffgroups.group(_changes(BOM))
    assert marked.not_grouped == []
    (g,) = marked.groups
    assert g.kind == "new-unit" and g.units == ["helper"]
    assert g.lines == {"pkg/app.py": [5], "pkg/util.py": [6, 7, 8, 9]}
    assert g.call_sites == {"pkg/app.py": [5]}
    assert g.removal == "parses" and g.removal_errors == []
    assert marked.model_dump() == plain.model_dump()


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (BOM + "x = 1\n", "x = 2\n"),  # the PR drops the mark
        ("x = 1\n", BOM + "x = 2\n"),  # the PR adds it
        (BOM + "x = 1\n", BOM + "x = 2\n"),  # it was there and stays
    ],
)
def test_taking_out_a_first_line_edit_parses(before: str, after: str) -> None:
    """Reverting line 1 puts back the base line, mark and all: the file still parses."""
    result = fluffgroups.group([FileChange.of("a.py", before, after)])
    assert result.not_grouped == []
    (g,) = result.groups
    assert g.kind == "module" and g.lines == {"a.py": [1]} and g.restored == 1
    assert g.removal == "parses" and g.removal_errors == []


def test_comment_on_the_marked_first_line_is_trivia() -> None:
    """A comment on line 1 after the mark goes with the code below it, as without one."""
    head = "# header\n\n\ndef f() -> int:\n    return 1\n"
    plain = fluffgroups.group([FileChange.of("a.py", None, head)])
    marked = fluffgroups.group([FileChange.of("a.py", None, BOM + head)])
    (g,) = marked.groups
    assert g.kind == "new-unit" and g.units == ["f"]
    assert g.lines == {"a.py": [1, 2, 3, 4, 5]} and g.code_lines == 2
    assert marked.model_dump() == plain.model_dump()


def test_a_mark_after_line_one_still_does_not_parse() -> None:
    """Only a leading mark is dropped; one anywhere else is a syntax error, as in Python."""
    head = "x = 1\n" + BOM + "y = 2\n"
    result = fluffgroups.group([FileChange.of("a.py", None, head)])
    assert result.groups == []
    assert [(n.path, n.reason) for n in result.not_grouped] == [("a.py", "does not parse at head")]


def _bom_pr(tmp_path: Path) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {"pkg/__init__.py": "", "pkg/util.py": BOM + UTIL_BASE,
                          "pkg/app.py": BOM + APP_BASE}, "base")  # fmt: skip
    head = _commit(repo, {"pkg/util.py": BOM + UTIL_HEAD, "pkg/app.py": BOM + APP_HEAD}, "head")
    return repo, base, head


def test_collect_reads_bom_files_from_the_trees(tmp_path: Path) -> None:
    repo, base, head = _bom_pr(tmp_path)
    assert (repo / "pkg" / "util.py").read_bytes().startswith(b"\xef\xbb\xbf")
    with open_context(repo, base, head) as ctx:
        report = fluffgroups.collect(ctx)
    assert report.not_grouped == []
    (g,) = report.groups
    assert g.kind == "new-unit" and sorted(g.lines) == ["pkg/app.py", "pkg/util.py"]


def test_cli_lists_no_bom_file_as_unparsable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, head = _bom_pr(tmp_path)
    assert cli.main(["fluff-groups", "--repo", str(repo), "--base", base, "--head", head]) == 0
    printed = capsys.readouterr()
    assert "does not parse" not in printed.out
    assert "| new-unit |" in printed.out and "`helper`" in printed.out
    assert "1 group(s)" in printed.err
