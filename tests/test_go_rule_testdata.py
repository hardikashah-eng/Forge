"""The default ``go.no-panic-in-library`` rule leaves out files the go tool never builds.

``go help packages``: directories named ``testdata`` and file or directory names starting
with ``.`` or ``_`` are ignored by the go tool. They hold fixtures (``go/analysis`` inputs,
golden files) and scratch code, not library code, so a ``panic`` there is not a finding.
"""

from pathlib import Path

import pytest

from forge import rulecheck, standards
from forge.standards import Rule

RULE_ID = "go.no-panic-in-library"


def _rule() -> Rule:
    loaded = standards.load("go").standards
    return next(r for r in loaded.rules if r.id == RULE_ID)


@pytest.mark.parametrize(
    "path",
    [
        "pkg/lint/testdata/src/a/a.go",
        "internal/gen/testdata/golden.go",
        "pkg/a/testdata/nested/deeper/x.go",
        "pkg/_scratch/x.go",
        "pkg/a/_gen.go",
        "internal/.cache/x.go",
        "internal/a/.hidden.go",
    ],
)
def test_files_the_go_tool_ignores_are_not_library_code(path: str) -> None:
    assert not _rule().applies_to(path)


@pytest.mark.parametrize(
    "path",
    [
        "pkg/a/a.go",
        "internal/x/y/z.go",
        "pkg/testdatahelper/a.go",  # only a directory named exactly testdata is ignored
        "pkg/a/my_testdata.go",
        "pkg/a/b_c.go",  # an underscore inside a name is fine; only a leading one counts
        "internal/a.b/x.go",
    ],
)
def test_library_code_is_still_covered(path: str) -> None:
    assert _rule().applies_to(path)


def test_tests_are_still_excluded() -> None:
    assert not _rule().applies_to("pkg/a/a_test.go")


def test_rulecheck_reports_no_panic_in_a_testdata_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The Go parser needs tree-sitter; stand in a matcher that finds a panic in every file
    # so the test checks which files the rule is applied to.
    def fake_matches(rule: Rule, path: str, text: str) -> list[tuple[int, str]]:
        return [(4, "uses panic")] if "panic(" in text else []

    monkeypatch.setattr(rulecheck, "_matches", fake_matches)
    body = 'package a\n\nfunc A() {\n\tpanic("no")\n}\n'
    files = ["pkg/a/a.go", "pkg/lint/testdata/src/a/a.go", "pkg/_old/a.go"]
    for name in files:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(body, encoding="utf-8")
    findings = rulecheck.check(tmp_path, files, standards.load("go").standards)
    flagged = sorted({f.path for f in findings if f.rule_id == RULE_ID})
    assert flagged == ["pkg/a/a.go"]
