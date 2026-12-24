"""A language name is a key into the shipped standards, never a path to some other file."""

from pathlib import Path

import pytest

from forge import mcp_server, standards

_YAML = "language: python\nfiles: ['*.py']\nnote: {marker}\n"
_MARKER = "outside-" + "standards-file"


def _outside_yaml(tmp_path: Path) -> Path:
    """A standards-shaped .yaml outside the shipped standards directory."""
    path = tmp_path / "elsewhere" / "picked.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(_YAML.format(marker=_MARKER), encoding="utf-8")
    return path


def _traversal_to(path: Path) -> str:
    """``path`` (without .yaml) as a relative name that climbs out of standards/."""
    stem = path.with_suffix("")
    depth = len(standards._source_defaults_dir().resolve().parts)
    return "../" * depth + str(stem).lstrip("/")


def _names(tmp_path: Path) -> list[str]:
    target = _outside_yaml(tmp_path)
    return [str(target.with_suffix("")), _traversal_to(target)]


def test_load_refuses_a_path_as_a_language(tmp_path: Path) -> None:
    for name in _names(tmp_path):
        with pytest.raises(ValueError, match="unknown language"):
            standards.load(name)


def test_with_override_refuses_a_path_as_a_language(tmp_path: Path) -> None:
    for name in _names(tmp_path):
        with pytest.raises(ValueError, match="unknown language"):
            standards.with_override(name, None)


def test_load_names_the_known_languages_for_an_unknown_one() -> None:
    with pytest.raises(ValueError) as err:
        standards.load("cobol")
    assert "cobol" in str(err.value)
    assert "python" in str(err.value)
    assert not isinstance(err.value, FileNotFoundError)


def test_list_standards_tool_returns_an_error_for_a_path(tmp_path: Path) -> None:
    for name in _names(tmp_path):
        out = mcp_server.list_standards(language=name)
        assert set(out) == {"error"}
        assert _MARKER not in str(out)
        assert "python" in out["error"]


def test_list_standards_tool_returns_an_error_for_an_unknown_language() -> None:
    out = mcp_server.list_standards(language="cobol")
    assert "error" in out
    assert "cobol" in out["error"]


def test_list_standards_tool_still_lists_a_known_language_and_all() -> None:
    one = mcp_server.list_standards(language="python")
    assert one["standards"]["language"] == "python"
    every = mcp_server.list_standards()
    assert set(every["languages"]) == set(standards.available_languages())
