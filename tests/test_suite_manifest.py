"""suite.load turns a suite.yaml of the wrong shape into SuiteError, not a traceback."""

from __future__ import annotations

from pathlib import Path

import pytest

from forge import cli, suite


def _suite_dir(tmp_path: Path, text: str) -> Path:
    directory = tmp_path / "s.v1"
    directory.mkdir()
    (directory / "suite.yaml").write_text(text, encoding="utf-8")
    return directory


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("- name: s\n- version: 1\n", "list"),
        ("just a sentence\n", "str"),
        ("42\n", "int"),
        ("true\n", "bool"),
    ],
)
def test_a_top_level_that_is_not_a_mapping_is_a_suite_error(
    tmp_path: Path, text: str, kind: str
) -> None:
    with pytest.raises(suite.SuiteError, match=f"top level must be a mapping, not a {kind}"):
        suite.load(_suite_dir(tmp_path, text))


def test_invalid_yaml_is_a_suite_error(tmp_path: Path) -> None:
    with pytest.raises(suite.SuiteError, match="s.v1/suite.yaml: not valid YAML"):
        suite.load(_suite_dir(tmp_path, "name: [unclosed\n"))


def test_an_empty_manifest_still_fails_validation_as_before(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="name"):
        suite.load(_suite_dir(tmp_path, ""))


def test_a_valid_mapping_still_loads(tmp_path: Path) -> None:
    text = "name: s\nversion: 1\ncases:\n  - {id: n1, set: noop, repo: r, base: b, task: t}\n"
    loaded = suite.load(_suite_dir(tmp_path, text))
    assert (loaded.name, loaded.version, [c.id for c in loaded.cases]) == ("s", 1, ["n1"])


def test_suite_show_reports_a_list_manifest_instead_of_crashing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    directory = _suite_dir(tmp_path, "- a\n- b\n")
    assert cli.main(["suite", "show", str(directory)]) == 2
    assert "top level must be a mapping, not a list" in capsys.readouterr().err
