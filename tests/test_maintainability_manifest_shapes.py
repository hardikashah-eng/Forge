"""Maintainability's dependency readers take any JSON or TOML shape without crashing.

A ``package.json`` or ``vcpkg.json`` anywhere in the tree (a test fixture, a template) whose
top level is an array, a string or null used to raise ``AttributeError`` and take the whole
``forge score`` run down with a traceback. A section of the wrong type (``"dependencies":
"lodash"``) used to be iterated character by character into one-letter dependencies.
"""

from pathlib import Path

import pytest

from forge import scorecard
from forge.dimensions.maintainability import (
    _cargo_dependencies,
    _npm_dependencies,
    _vcpkg_dependencies,
)
from tests.test_compliance import _commit, _repo


@pytest.mark.parametrize("text", ["[]", "null", '"x"', "3", '[{"dependencies": {"a": "1"}}]'])
def test_npm_top_level_not_an_object_declares_nothing(text: str) -> None:
    assert _npm_dependencies(text) == set()


@pytest.mark.parametrize("text", ["[]", "null", '"zlib"', "3", '["zlib"]'])
def test_vcpkg_top_level_not_an_object_declares_nothing(text: str) -> None:
    assert _vcpkg_dependencies(text) == set()


def test_npm_section_that_isnt_an_object_is_skipped() -> None:
    text = '{"dependencies": "lodash", "devDependencies": ["a"], "peerDependencies": {"b": "1"}}'
    assert _npm_dependencies(text) == {"npm:b"}


def test_vcpkg_dependencies_that_arent_a_list_are_skipped() -> None:
    assert _vcpkg_dependencies('{"dependencies": "zlib"}') == set()
    assert _vcpkg_dependencies('{"dependencies": {"zlib": "1"}}') == set()
    assert _vcpkg_dependencies('{"dependencies": ["zlib", {"name": "fmt"}, 3]}') == {
        "vcpkg:zlib",
        "vcpkg:fmt",
    }


@pytest.mark.parametrize("text", ['target = "x"\n', "target = 3\n", "target = []\n"])
def test_cargo_target_that_isnt_a_table_is_skipped(text: str) -> None:
    assert _cargo_dependencies(text + "\n[dependencies]\nserde = '1'\n") == {"cargo:serde"}


def test_well_formed_manifests_read_as_before() -> None:
    npm = '{"dependencies": {"a": "1"}, "devDependencies": {"b": "1"}, "peerDependencies": null}'
    assert _npm_dependencies(npm) == {"npm:a", "npm:b"}
    cargo = "[dependencies]\nserde = '1'\n\n[target.'cfg(unix)'.dependencies]\nlibc = '0.2'\n"
    assert _cargo_dependencies(cargo) == {"cargo:serde", "cargo:libc"}


@pytest.mark.parametrize("name", ["package.json", "vcpkg.json"])
def test_odd_manifest_in_the_tree_scores_instead_of_crashing(tmp_path: Path, name: str) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {f"fixtures/{name}": "[]\n", "src/a.py": "A = 1\n"}, "base")
    head = _commit(repo, {"src/a.py": "A = 2\n"}, "head")
    card = scorecard.score(repo, base, head, only=["maintainability"])
    result = card.dimension("maintainability")
    assert result is not None
    assert [i.message for i in result.items if i.signal == "dependencies"] == []


def test_string_section_adds_no_one_letter_dependencies(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/a.py": "A = 1\n"}, "base")
    head = _commit(
        repo, {"package.json": '{"dependencies": "lodash"}\n', "src/a.py": "A = 2\n"}, "head"
    )
    card = scorecard.score(repo, base, head, only=["maintainability"])
    result = card.dimension("maintainability")
    assert result is not None
    assert [i.message for i in result.items if i.signal == "dependencies"] == []
