"""TypeScript test files written as ES or CommonJS modules (.mts, .cts) count as tests.

The TypeScript standards cover ``.mts`` and ``.cts`` files, so their ``.test`` and ``.spec``
forms must be test files too: otherwise Compliance never checks them for removed or
weakened tests, the trusted test run takes them from the PR instead of the target branch,
and Maintainability and the other dimensions count them as production code.
"""

from pathlib import Path

import pytest

from forge import compliance, globs, rulecheck, scorecard, standards, testrun
from forge.context import open_context
from forge.dimensions import _langs
from forge.findings import Finding
from tests.test_compliance import _commit, _repo

SUFFIXES = (".ts", ".tsx", ".mts", ".cts")
TEST = "test('area', () => {\n  expect(area(2, 3)).toBe(6);\n});\n"
CODE = "export function area(w: number, h: number): number {\n  return w * h;\n}\n"


@pytest.mark.parametrize("suffix", SUFFIXES)
@pytest.mark.parametrize("kind", ["test", "spec"])
def test_every_typescript_suffix_has_test_and_spec_files(suffix: str, kind: str) -> None:
    ts = standards.load("typescript").standards
    path = f"src/geo.{kind}{suffix}"
    assert ts.covers(path)
    assert globs.match_any(path, ts.tests.paths)
    assert not globs.match_any(f"src/geo{suffix}", ts.tests.paths)


def test_module_test_files_are_not_production_code(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"README.md": "x\n"}, "base")
    head = _commit(
        repo,
        {
            "src/geo.mts": CODE,
            "src/geo.test.mts": TEST,
            "src/geo.spec.cts": TEST,
            "src/geo.test.ts": TEST,
        },
        "head",
    )
    with open_context(repo, base, head) as ctx:
        assert _langs.changed(ctx) == ["src/geo.mts"]
        assert _langs.changed(ctx, tests=True) == [
            "src/geo.spec.cts",
            "src/geo.test.mts",
            "src/geo.test.ts",
        ]
        assert ctx.is_test("src/geo.test.mts", "typescript")


def test_compliance_checks_module_test_files_for_integrity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checked: list[list[str]] = []

    def spy(
        base_root: Path, head_root: Path, changed: list[str], deleted: list[str]
    ) -> list[Finding]:
        checked.append(sorted(changed + deleted))
        return []

    monkeypatch.setattr(compliance, "check_tests", spy)
    monkeypatch.setattr(rulecheck, "check", lambda *a, **k: [])
    repo = _repo(tmp_path)
    files = ["src/a.test.ts", "src/b.test.mts", "src/c.spec.cts"]
    base = _commit(repo, dict.fromkeys(files, TEST), "base")
    head = _commit(repo, dict.fromkeys(files, "\n"), "head")

    compliance.check(repo, base, head)

    assert checked == [files]


def test_trusted_test_run_takes_module_tests_from_the_target_branch(tmp_path: Path) -> None:
    base_tree, head_tree = tmp_path / "base", tmp_path / "head"
    for tree, body in ((base_tree, TEST), (head_tree, "test('area', () => {});\n")):
        (tree / "src").mkdir(parents=True)
        (tree / "src" / "geo.test.mts").write_text(body, encoding="utf-8")
        (tree / "src" / "geo.spec.cts").write_text(body, encoding="utf-8")

    restored, _ = testrun.prepare(
        base_tree, head_tree, tmp_path / "run", standards.load("typescript").standards
    )

    assert restored == ["src/geo.spec.cts", "src/geo.test.mts"]
    assert (tmp_path / "run" / "src" / "geo.test.mts").read_text(encoding="utf-8") == TEST


@pytest.mark.parametrize("suffix", SUFFIXES)
def test_maintainability_counts_module_tests_as_test_lines(
    tmp_path: Path, suffix: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The tests signal is line counts only; parsing (for docs) is beside the point here.
    monkeypatch.setattr(_langs, "_parse", lambda path, text: None)
    repo = _repo(tmp_path)
    base = _commit(repo, {"README.md": "x\n"}, "base")
    head = _commit(repo, {f"src/geo{suffix}": CODE, f"src/geo.test{suffix}": TEST}, "head")

    d = scorecard.score(repo, base, head, only=["maintainability"]).dimension("maintainability")

    assert d is not None
    tests = next(s for s in d.signals if s.id == "tests")
    assert tests.raw == pytest.approx(3 / 3)


def test_emptying_an_mts_test_file_is_a_removed_test(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/geo.mts": CODE, "src/geo.test.mts": TEST}, "base")
    head = _commit(repo, {"src/geo.test.mts": "export {};\n"}, "head")

    verdict = compliance.check(repo, base, head)

    result = next(r for r in verdict.languages if r.language == "typescript")
    assert "test-removed" in {s.finding.code for s in result.new}
