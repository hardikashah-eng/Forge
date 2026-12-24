"""propose-standards' Markdown table: every value stays in its own cell, under its header."""

import argparse
import re
from pathlib import Path
from typing import Any

import pytest

from forge import adopt
from forge.commands import standards as cmd
from forge.lintconfig import ConfigFile, LintConfigs, Setting

HEADER = ["Language", "Setting", "Value", "Source", "Status"]


def _cells(row: str) -> list[str]:
    """The cells GitHub sees: any ``|`` not escaped as ``\\|`` ends one."""
    assert row.startswith("|") and row.endswith("|"), row
    return [c.strip() for c in re.split(r"(?<!\\)\|", row[1:-1])]


def _proposal(settings: list[Setting], files: list[ConfigFile] | None = None) -> adopt.Proposal:
    configs = LintConfigs(revision="0" * 40, files=files or [], settings=settings)
    return adopt.propose_from(configs, {})


def _native(key: str, value: Any) -> Setting:
    return Setting("cpp", "clang-tidy", ".clang-tidy", key, value, "native")


def _rows(proposal: adopt.Proposal) -> list[list[str]]:
    lines = cmd._table(proposal)
    assert _cells(lines[0]) == HEADER
    return [_cells(line) for line in lines[2:]]


def test_pipe_in_a_value_stays_in_its_cell() -> None:
    key = "CheckOptions.readability-identifier-naming.VariableIgnoredRegexp"
    (row,) = _rows(_proposal([_native(key, "^(tmp|idx)$")]))
    assert len(row) == len(HEADER)
    assert row[2] == r"`^(tmp\|idx)$`"
    assert row[3:] == ["`.clang-tidy`", "native"]


def test_pipe_in_a_setting_key_stays_in_its_cell() -> None:
    (row,) = _rows(_proposal([_native("CheckOptions.a|b", "1")]))
    assert len(row) == len(HEADER)
    assert row[1] == r"`CheckOptions.a\|b`"
    assert row[4] == "native"


def test_backtick_in_a_value_keeps_the_code_span_whole() -> None:
    (row,) = _rows(_proposal([_native("CheckOptions.quote", "a`b")]))
    assert row[2] == "``a`b``"


def test_line_break_in_a_value_keeps_the_row_on_one_line() -> None:
    lines = cmd._table(_proposal([_native("CheckOptions.multi", "one\ntwo")]))
    assert len(lines) == 3
    assert _cells(lines[2])[2] == "`one two`"


def test_unread_file_lines_up_with_the_headers() -> None:
    files = [ConfigFile("ruff.toml", "ruff", "not-read", "ruff uses .ruff.toml first")]
    (row,) = _rows(_proposal([], files))
    assert row == ["", "(ruff config)", "", "`ruff.toml`", "not-read: ruff uses .ruff.toml first"]


def test_unread_file_without_a_note_shows_its_status_alone() -> None:
    (row,) = _rows(_proposal([], [ConfigFile(".eslintrc.js", "eslint", "not-read")]))
    assert row == ["", "(eslint config)", "", "`.eslintrc.js`", "not-read"]


def test_pipe_in_a_malformed_note_stays_in_its_cell() -> None:
    files = [ConfigFile(".clang-tidy", "clang-tidy", "malformed", "expected a|b here")]
    (row,) = _rows(_proposal([], files))
    assert len(row) == len(HEADER)
    assert row[3] == "`.clang-tidy`"
    assert row[4] == r"malformed: expected a\|b here"


def test_plain_rows_are_unchanged() -> None:
    lines = cmd._table(_proposal([_native("CheckOptions.x", "3")]))
    assert lines[2] == "| cpp | `CheckOptions.x` | `3` | `.clang-tidy` | native |"


def test_no_settings_prints_the_unread_files_under_the_header(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    files = [ConfigFile("eslint.config.mjs", "eslint", "not-read", "JavaScript config")]
    monkeypatch.setattr(adopt, "propose", lambda repo, rev: _proposal([], files))
    args = argparse.Namespace(
        command="propose-standards", repo=Path("."), rev="HEAD", out_dir=Path("-"), json=False
    )
    assert cmd.run(args) == 0
    err = capsys.readouterr().err.splitlines()
    assert err[0].startswith("forge: no linter settings found")
    assert _cells(err[1]) == HEADER
    assert _cells(err[3])[3:] == ["`eslint.config.mjs`", "not-read: JavaScript config"]


def test_no_settings_and_no_files_prints_no_table(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(adopt, "propose", lambda repo, rev: _proposal([]))
    args = argparse.Namespace(
        command="propose-standards", repo=Path("."), rev="HEAD", out_dir=Path("-"), json=False
    )
    assert cmd.run(args) == 0
    assert capsys.readouterr().err.splitlines() == [
        "forge: no linter settings found; Forge's default standards apply"
    ]
