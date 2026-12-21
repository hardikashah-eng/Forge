"""Fluff groups (FRG-06b): added code is grouped on the syntax tree, a new unit with its
call sites, else per function or per file; every group can be taken out and the file still
parses (or the group is reported); the result is deterministic and changes no score."""

import ast
import json
from pathlib import Path

import pytest

from forge import cli, fluffgroups
from forge.context import open_context
from forge.fluffgroups import FileChange, Group, Hunk
from tests.test_compliance import _commit, _repo

LIB = (
    "def add(a: int, b: int) -> int:\n"
    "    return a + b\n"
    "\n"
    "\n"
    "def main() -> None:\n"
    "    print(add(1, 2))\n"
)


def _one(path: str, before: str | None, after: str) -> fluffgroups.Grouping:
    return fluffgroups.group([FileChange.of(path, before, after)])


def _assert_partition(result: fluffgroups.Grouping, changes: list[FileChange]) -> None:
    """Every added line of every grouped file is in exactly one group."""
    seen: dict[tuple[str, int], str] = {}
    for g in result.groups:
        for path, lines in g.lines.items():
            for line in lines:
                assert (path, line) not in seen, f"{path}:{line} in {seen[(path, line)]} and {g.id}"
                seen[(path, line)] = g.id
    grouped = {n.path for n in result.not_grouped}
    expected = {(c.path, ln) for c in changes if c.path not in grouped for ln in c.added}
    assert set(seen) == expected


def _assert_removable(result: fluffgroups.Grouping, changes: list[FileChange]) -> None:
    """Taking any one group out leaves files that parse."""
    for g in result.groups:
        assert g.removal == "parses", (g.id, g.removal_errors)
        for text in fluffgroups.without(changes, g).values():
            ast.parse(text)


# ── a new unit and its call sites ────────────────────────────────────────────────────


def test_new_function_and_its_call_sites_are_one_group() -> None:
    after = (
        "def add(a: int, b: int) -> int:\n"
        "    return a + b\n"
        "\n"
        "\n"
        "def double(x: int) -> int:\n"  # 5: new
        "    return add(x, x)\n"
        "\n"
        "\n"
        "def main() -> None:\n"
        "    print(add(1, 2))\n"
        "    print(double(\n"  # 11-13: a multi-line call site
        "        4,\n"
        "    ))\n"
        "    total = double(3)\n"  # 14
    )
    changes = [FileChange.of("lib.py", LIB, after)]
    result = fluffgroups.group(changes)
    assert [g.kind for g in result.groups] == ["new-unit"]
    (g,) = result.groups
    assert g.units == ["double"] and g.path == "lib.py" and g.start == 5
    assert g.call_sites == {"lib.py": [11, 12, 13, 14]}
    assert g.lines["lib.py"] == [5, 6, 7, 8, 11, 12, 13, 14]  # blank lines go with their code
    _assert_partition(result, changes)
    _assert_removable(result, changes)
    # taking it out gives back the base exactly
    assert fluffgroups.without(changes, g)["lib.py"] == LIB


def test_a_call_site_in_another_file_joins_the_group_through_its_import() -> None:
    app_before = "from lib import add\n\nprint(add(1, 2))\n"
    app_after = "from lib import add, double\n\nprint(add(1, 2))\nprint(double(2))\n"
    lib_after = LIB + "\n\ndef double(x: int) -> int:\n    return add(x, x)\n"
    other = "def double(x):\n    return x\n\n\nprint(double(1))\n"  # doesn't import lib
    changes = [
        FileChange.of("lib.py", LIB, lib_after),
        FileChange.of("app.py", app_before, app_after),
        FileChange.of("other.py", None, other),
    ]
    result = fluffgroups.group(changes)
    unit = next(g for g in result.groups if g.path == "lib.py")
    assert unit.kind == "new-unit" and unit.units == ["double"]
    assert sorted(unit.lines) == ["app.py", "lib.py"]
    assert unit.call_sites == {"app.py": [1, 4]}  # the import and the call
    other_group = next(g for g in result.groups if g.path == "other.py")
    assert other_group.units == ["double"] and list(other_group.lines) == ["other.py"]
    _assert_partition(result, changes)
    _assert_removable(result, changes)
    assert fluffgroups.without(changes, unit) == {"app.py": app_before, "lib.py": LIB}


def test_a_new_unit_that_names_another_records_the_dependency() -> None:
    after = LIB + (
        "\n\ndef helper(x: int) -> int:\n    return x\n"  # 9
        "\n\ndef user(x: int) -> int:\n    return helper(x) + 1\n"  # 13
    )
    result = _one("lib.py", LIB, after)
    helper, user = result.groups
    assert (helper.units, user.units) == (["helper"], ["user"])
    assert user.uses == [helper.id] and helper.uses == []
    assert helper.call_sites == {}  # the call inside `user` stays with `user`


def test_a_line_naming_two_new_units_merges_them() -> None:
    after = LIB.replace(
        "    print(add(1, 2))\n", "    print(add(1, 2))\n    print(one() + two())\n"
    ) + ("\n\ndef one() -> int:\n    return 1\n\n\ndef two() -> int:\n    return 2\n")
    changes = [FileChange.of("lib.py", LIB, after)]
    result = fluffgroups.group(changes)
    assert len(result.groups) == 1
    assert result.groups[0].units == ["one", "two"]
    _assert_removable(result, changes)


def test_a_new_method_and_its_attribute_calls() -> None:
    before = "class Box:\n    def get(self) -> int:\n        return 1\n\n\nprint(Box().get())\n"
    after = (
        "class Box:\n    def get(self) -> int:\n        return 1\n\n"
        "    def twice(self) -> int:\n        return self.get() * 2\n"
        "\n\nprint(Box().get())\nprint(Box().twice())\n"
    )
    changes = [FileChange.of("box.py", before, after)]
    result = fluffgroups.group(changes)
    (g,) = result.groups
    assert g.kind == "new-unit" and g.units == ["Box.twice"]
    assert g.call_sites == {"box.py": [10]}
    _assert_removable(result, changes)


def test_a_new_block_around_a_call_site_goes_with_it() -> None:
    after = LIB + (
        '\n\ndef helper() -> None:\n    pass\n\n\nif __name__ == "__main__":\n    helper()\n'
    )
    changes = [FileChange.of("lib.py", LIB, after)]
    result = fluffgroups.group(changes)
    (g,) = result.groups
    assert g.call_sites == {"lib.py": [13, 14]}  # the whole new `if`, not just the call
    _assert_removable(result, changes)


# ── edits, module level, decorators, nesting, renames ────────────────────────────────


def test_edits_inside_two_functions_are_two_groups() -> None:
    after = (
        "def add(a: int, b: int) -> int:\n"
        "    assert a >= 0\n"  # added in add
        "    return a + b + 0\n"  # modified in add
        "\n"
        "\n"
        "def main() -> None:\n"
        "    print(add(1, 2))\n"
        '    print("done")\n'  # added in main
    )
    changes = [FileChange.of("lib.py", LIB, after)]
    result = fluffgroups.group(changes)
    assert [(g.kind, g.units, g.lines["lib.py"]) for g in result.groups] == [
        ("edit", ["add"], [2, 3]),
        ("edit", ["main"], [8]),
    ]
    assert result.groups[0].restored == 1  # the old `return a + b` comes back
    _assert_partition(result, changes)
    _assert_removable(result, changes)
    reverted = fluffgroups.without(changes, result.groups[0])["lib.py"]
    assert "return a + b\n" in reverted and "assert a" not in reverted


def test_a_module_level_hunk_is_one_group_per_file() -> None:
    after = "import os\nimport sys\n\n" + LIB + "\n\nVERBOSE = os.environ.get('V')\n"
    changes = [FileChange.of("lib.py", LIB, after)]
    result = fluffgroups.group(changes)
    (g,) = result.groups
    assert g.kind == "module" and g.units == []
    assert g.lines["lib.py"] == [1, 2, 3, 10, 11, 12]
    assert g.code_lines == 3
    _assert_removable(result, changes)


def test_decorators() -> None:
    before = "import functools\n\n\ndef old() -> int:\n    return 1\n"
    after = (
        "import functools\n\n\n"
        "@functools.cache\n"  # 4: added to an existing function
        "def old() -> int:\n    return 1\n\n\n"
        "@functools.cache\n"  # 9-11: a new decorated function, multi-line decorator
        "@functools.wraps(\n    old,\n)\n"
        "def new() -> int:\n    return 2\n\n\n"
        "@new_deco\n"  # 17: a new function's decorator starts its group
        "def third() -> int:\n    return 3\n"
    )
    changes = [FileChange.of("d.py", before, after)]
    result = fluffgroups.group(changes)
    kinds = [(g.kind, g.units, g.start) for g in result.groups]
    assert kinds == [("edit", ["old"], 4), ("new-unit", ["new"], 9), ("new-unit", ["third"], 17)]
    assert result.groups[1].lines["d.py"][:4] == [7, 8, 9, 10]
    _assert_partition(result, changes)
    _assert_removable(result, changes)


def test_a_decorator_naming_a_new_unit_joins_its_group() -> None:
    before = "def f() -> int:\n    return 1\n"
    after = (
        "def deco(fn):  # type: ignore[no-untyped-def]\n    return fn\n\n\n"
        "@deco\ndef f() -> int:\n    return 1\n"
    )
    changes = [FileChange.of("d.py", before, after)]
    result = fluffgroups.group(changes)
    (g,) = result.groups
    assert g.units == ["deco"] and g.call_sites == {"d.py": [5]}
    assert fluffgroups.without(changes, g)["d.py"] == before


def test_nested_functions() -> None:
    before = "def outer(x: int) -> int:\n    return x\n"
    nested_in_existing = (
        "def outer(x: int) -> int:\n"
        "    def inner(y: int) -> int:\n"
        "        return y * 2\n"
        "\n"
        "    return inner(x)\n"
    )
    changes = [FileChange.of("n.py", before, nested_in_existing)]
    result = fluffgroups.group(changes)
    (g,) = result.groups
    assert g.kind == "new-unit" and g.units == ["outer.inner"]
    assert g.call_sites == {"n.py": [5]}
    assert g.restored == 1  # `return x` replaced by `return inner(x)` comes back
    _assert_removable(result, changes)
    assert fluffgroups.without(changes, g)["n.py"] == before

    nested_in_new = before + (
        "\n\ndef fresh() -> int:\n    def helper() -> int:\n        return 1\n\n"
        "    return helper()\n"
    )
    changes = [FileChange.of("n.py", before, nested_in_new)]
    result = fluffgroups.group(changes)
    (g,) = result.groups  # the nested new unit is part of the new one
    assert g.units == ["fresh"] and g.call_sites == {}


def test_a_renamed_unit_takes_its_call_sites_and_reverts_to_the_old_name() -> None:
    after = LIB.replace("def add(", "def plus(").replace("print(add(", "print(plus(")
    changes = [FileChange.of("lib.py", LIB, after)]
    result = fluffgroups.group(changes)
    (g,) = result.groups
    assert g.kind == "renamed-unit"
    assert (g.units, g.renamed_from) == (["plus"], ["add"])
    assert g.call_sites == {"lib.py": [6]}
    assert fluffgroups.without(changes, g)["lib.py"] == LIB


def test_a_deleted_only_diff_has_no_groups() -> None:
    after = "def add(a: int, b: int) -> int:\n    return a + b\n"
    assert _one("lib.py", LIB, after).groups == []
    assert fluffgroups.group([FileChange.of("gone.py", LIB, None)]).groups == []


def test_other_languages_and_unparsable_files_are_listed_not_grouped() -> None:
    changes = [
        FileChange.of("main.go", "package main\n", "package main\n\nfunc f() {}\n", "go"),
        FileChange.of("broken.py", None, "def f(:\n"),
        FileChange.of("base_broken.py", "def f(:\n", "def f():\n    pass\n"),
        FileChange.of("lib.pyi", None, "def f() -> int: ...\n"),
        FileChange.of("lib.py", LIB, LIB + "\nX = 1\n"),
    ]
    result = fluffgroups.group(changes)
    assert [g.path for g in result.groups] == ["lib.py"]
    assert [(n.path, n.reason) for n in result.not_grouped] == [
        ("base_broken.py", "does not parse at base"),
        ("broken.py", "does not parse at head"),
        ("lib.pyi", "Python stub or non-.py file: not grouped"),
        ("main.go", "go: not grouped yet"),
    ]


def test_a_group_that_cannot_be_taken_out_cleanly_is_reported_not_dropped() -> None:
    # A diff that claims `return 1` was added on top of `pass`: dropping it empties `f`.
    change = FileChange("f.py", "def f():\n    pass\n", "def f():\n    return 1\n",
                        (Hunk(2, 0, 2, 1),))  # fmt: skip
    result = fluffgroups.group([change])
    (g,) = result.groups
    assert g.removal == "does-not-parse"
    assert g.removal_errors and g.removal_errors[0].startswith("f.py:")
    assert result.unremovable() == [g]
    assert "doesn't parse" in fluffgroups.markdown(result)


# ── determinism ──────────────────────────────────────────────────────────────────────


def _fixture() -> list[FileChange]:
    lib_after = LIB.replace("    print(add(1, 2))\n", "    print(add(1, 2))\n    log()\n") + (
        "\n\ndef log() -> None:\n    print('x')\n"
    )
    return [
        FileChange.of("lib.py", LIB, lib_after),
        FileChange.of("app.py", "import lib\n", "import lib\n\nlib.log()\nY = 2\n"),
        FileChange.of("z.rs", "", "fn f() {}\n", "rust"),
    ]


def test_grouping_is_deterministic_and_ordered() -> None:
    first = fluffgroups.group(_fixture()).model_dump_json()
    for _ in range(5):
        assert fluffgroups.group(list(reversed(_fixture()))).model_dump_json() == first
    groups = fluffgroups.group(_fixture()).groups
    assert [(g.path, g.start) for g in groups] == sorted((g.path, g.start) for g in groups)
    _assert_partition(fluffgroups.group(_fixture()), _fixture())
    _assert_removable(fluffgroups.group(_fixture()), _fixture())


def test_ids_survive_a_push_that_only_moves_lines() -> None:
    after = LIB + "\n\ndef double(x: int) -> int:\n    return add(x, x)\n"
    moved = "import os\n\n" + after  # an unrelated module-level line above
    ids = {g.units[0]: g.id for g in _one("lib.py", LIB, after).groups}
    moved_ids = {g.units[0]: g.id for g in _one("lib.py", LIB, moved).groups if g.units}
    assert ids == moved_ids


def test_parse_diff_reads_git_hunks() -> None:
    text = "diff --git a/x b/x\n@@ -3 +3,2 @@ def f\n-a\n+b\n+c\n@@ -9,0 +11 @@\n+d\n"
    assert fluffgroups.parse_diff(text) == [Hunk(3, 1, 3, 2), Hunk(9, 0, 11, 1)]


# ── from a PR ────────────────────────────────────────────────────────────────────────


def _pr(tmp_path: Path) -> tuple[Path, str, str]:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": "def test_x() -> None:\n    pass\n",
                          "README.md": "# x\n"}, "base")  # fmt: skip
    head = _commit(repo, {
        "lib.py": LIB + "\n\ndef double(x: int) -> int:\n    return add(x, x)\n",
        "app.py": "from lib import double\n\nprint(double(2))\n",
        "tests/test_lib.py": "def test_x() -> None:\n    assert True\n",
        "main.go": "package main\n",
        "README.md": "# y\n",
    }, "head")  # fmt: skip
    return repo, base, head


def test_collect_from_a_pr(tmp_path: Path) -> None:
    repo, base, head = _pr(tmp_path)
    with open_context(repo, base, head) as ctx:
        report = fluffgroups.collect(ctx)
        again = fluffgroups.collect(ctx)
    assert report.fingerprint and report.fingerprint == again.fingerprint
    assert report.base == base and report.head == head
    (g,) = report.groups
    assert g.kind == "new-unit" and sorted(g.lines) == ["app.py", "lib.py"]
    assert {n.path: n.reason for n in report.not_grouped} == {
        "main.go": "go: not grouped yet",
        "tests/test_lib.py": "tests: the removal test's oracle, never fluff",
    }


def test_cli_prints_groups_and_writes_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, head = _pr(tmp_path)
    out = tmp_path / "groups.json"
    code = cli.main(["fluff-groups", "--repo", str(repo), "--base", base, "--head", head,
                     "--json", str(out)])  # fmt: skip
    assert code == 0
    printed = capsys.readouterr()
    assert "| new-unit |" in printed.out and "`double`" in printed.out
    assert "1 group(s)" in printed.err
    loaded = fluffgroups.load(out)
    assert loaded.groups[0].units == ["double"]
    assert json.loads(out.read_text())["fingerprint"] == loaded.fingerprint


def test_grouping_changes_no_score(tmp_path: Path) -> None:
    """The groups are input for later removal tests: nothing in scoring reads them."""
    import forge

    src = Path(forge.__file__).parent
    readers = [p.relative_to(src).as_posix() for p in src.rglob("*.py")
               if "fluffgroups" in p.read_text(encoding="utf-8")]  # fmt: skip
    assert readers == ["commands/fluff_groups.py"]


def test_group_model_size() -> None:
    g = Group(id="fg-x", kind="module", path="a.py", start=1, lines={"a.py": [1, 2], "b.py": [3]})
    assert g.size == 3
