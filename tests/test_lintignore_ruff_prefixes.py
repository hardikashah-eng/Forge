"""An adopted ruff ignore drops only what ruff itself would ignore.

Ruff reads ``E`` as pycodestyle's errors, not as every code that starts with the letter E:
``ignore = ["E"]`` leaves eradicate's ``ERA001`` on, and no ignore, ``ALL`` included, switches
off ruff's syntax errors. Compliance filters Forge's own ruff run with the repo's adopted
``checks.lint.ignore``, so a wider reading silently drops findings ruff would report.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from forge import lintignore, standards
from forge.findings import Finding, Kind

# Entries a repo's ruff config commonly ignores, and codes of other linters that share
# their first letters. Ruff keeps every one of these on.
_OTHER_LINTERS = [
    ("E", "ERA001"),  # eradicate
    ("E", "EM101"),  # flake8-errmsg
    ("E", "EXE001"),  # flake8-executable
    ("A", "ASYNC230"),  # flake8-async
    ("A", "ARG001"),  # flake8-unused-arguments
    ("A", "ANN001"),  # flake8-annotations
    ("D", "DTZ005"),  # flake8-datetimez
    ("D", "DJ001"),  # flake8-django
    ("D", "DOC201"),  # pydoclint
    ("PT", "PTH118"),  # flake8-use-pathlib
    ("S", "SIM102"),  # flake8-simplify
    ("S", "SLF001"),  # flake8-self
    ("B", "BLE001"),  # flake8-blind-except
    ("F", "FBT001"),  # flake8-boolean-trap
    ("F", "FURB101"),  # refurb
    ("I", "INP001"),  # flake8-no-pep420
    ("I", "ISC001"),  # flake8-implicit-str-concat
    ("N", "NPY002"),  # numpy
    ("C", "CPY001"),  # flake8-copyright
    ("T", "TRY003"),  # tryceratops
    ("T", "TID252"),  # flake8-tidy-imports
]

# Entries that do cover the code, as ruff reads them.
_SAME_LINTER = [
    ("ALL", "RUF100"),
    ("E", "E501"),
    ("E5", "E501"),
    ("E501", "E501"),
    ("A", "A001"),
    ("D", "D100"),
    ("PT", "PT009"),
    ("PL", "PLR0913"),  # pylint's codes carry a category letter after PL
    ("PLR", "PLR0913"),
    ("PLR09", "PLR0913"),
    ("C", "C901"),  # C selects mccabe (C90) and flake8-comprehensions (C4)
    ("C4", "C401"),
    ("T", "T201"),  # T selects flake8-debugger (T10) and flake8-print (T20)
    ("UP", "UP006"),
]


@pytest.mark.parametrize(("entry", "code"), _OTHER_LINTERS)
def test_a_ruff_prefix_stops_at_the_linter_name(entry: str, code: str) -> None:
    assert not lintignore.covers(entry, code, "ruff")


@pytest.mark.parametrize(("entry", "code"), _SAME_LINTER)
def test_a_ruff_prefix_still_covers_its_own_linter(entry: str, code: str) -> None:
    assert lintignore.covers(entry, code, "ruff")


@pytest.mark.parametrize("code", ["invalid-syntax", "syntax"])
def test_no_ruff_ignore_covers_a_syntax_error(code: str) -> None:
    # ruff 0.16 reports "invalid-syntax"; older ruff gave no code, which Forge calls "syntax"
    for entry in ("ALL", "i", "in", "s", "syntax"):
        assert not lintignore.covers(entry, code, "ruff")


def test_other_tools_keep_glob_matching() -> None:
    assert lintignore.covers("modernize-*", "modernize-use-auto", "clang-tidy")
    assert lintignore.covers("E", "E", "eslint")
    assert not lintignore.covers("E", "ERA001", "eslint")


def _finding(code: str, kind: Kind = "lint") -> Finding:
    return Finding(kind=kind, tool="ruff", code=code, path="a.py", line=1, message="m", snippet="x")


def test_compliance_filter_keeps_what_ruff_reports() -> None:
    std = standards.with_override(
        "python", {"checks": {"lint": {"select": ["ALL"], "ignore": ["E", "A", "D", "PT"]}}}
    )
    findings = [
        _finding(code)
        for code in ("E501", "A001", "D100", "PT009", "ERA001", "ASYNC230", "DTZ005", "PTH118")
    ]
    findings.append(_finding("invalid-syntax"))
    kept = [f.code for f in lintignore.apply(findings, std)]
    assert kept == ["ERA001", "ASYNC230", "DTZ005", "PTH118", "invalid-syntax"]


_SOURCE = """\
import os


def f(unused, x):
    # print("dead code here")
    return os.path.join("a", x)
"""


@pytest.mark.skipif(shutil.which("ruff") is None, reason="ruff isn't installed")
def test_agrees_with_ruff_itself(tmp_path: Path) -> None:
    """Forge's filter over a select-only run equals ruff's own run with the ignore."""
    (tmp_path / "a.py").write_text(_SOURCE, encoding="utf-8")
    (tmp_path / "b.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
    select, ignore = "E,ERA,ARG,PTH", ["E", "A", "PT"]

    def codes(*extra: str) -> list[str]:
        ruff = shutil.which("ruff")
        assert ruff is not None
        out = subprocess.run(
            [ruff, "check", "--isolated", "--no-cache", "--exit-zero", "--output-format",
             "json", "--select", select, *extra, "a.py", "b.py"],
            cwd=tmp_path, capture_output=True, text=True, check=True,
        ).stdout  # fmt: skip
        return sorted(str(item.get("code") or "syntax") for item in json.loads(out))

    std = standards.with_override("python", {"checks": {"lint": {"ignore": ignore}}})
    filtered = [f.code for f in lintignore.apply([_finding(c) for c in codes()], std)]
    assert sorted(filtered) == codes("--ignore", ",".join(ignore))
    assert {"ERA001", "ARG001", "PTH118"} <= set(filtered)
