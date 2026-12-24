"""Coverage thresholds are compared place by place, not only the first one of each name.

A codecov.yml has a ``target`` for the project and another for the patch; a Jest config has
``lines`` for ``global`` and again for each path. Lowering or removing any one of them is a
coverage-threshold bypass, while moving or leaving them alone is not.
"""

from pathlib import Path

from forge import bypass, compliance
from tests.test_compliance import _commit, _repo

CODECOV = (
    "coverage:\n"
    "  status:\n"
    "    project:\n"
    "      default:\n"
    "        target: {project}%\n"
    "    patch:\n"
    "      default:\n"
    "        target: {patch}%\n"
)


def _detect(tmp_path: Path, path: str, before: str, after: str) -> list[str]:
    base, head = tmp_path / "base", tmp_path / "head"
    for root, text in ((base, before), (head, after)):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    found = bypass.detect(base, head, [path], [])
    return [f.message for f in found if f.code == "coverage-threshold-lowered"]


def test_lowering_the_second_codecov_target_blocks_the_pr(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"codecov.yml": CODECOV.format(project=80, patch=90)}, "base")
    head = _commit(repo, {"codecov.yml": CODECOV.format(project=80, patch=10)}, "head")
    verdict = compliance.check(repo, base, head)
    messages = [s.finding.message for s in verdict.test_bypass]
    assert messages == [
        "coverage threshold coverage.status.patch.default.target lowered from 90 to 10"
    ]
    assert verdict.test_bypass[0].finding.line == 8
    assert verdict.gate == "block"


def test_removing_the_second_codecov_target_is_caught(tmp_path: Path) -> None:
    before = CODECOV.format(project=80, patch=90)
    after = before.split("    patch:")[0]
    assert _detect(tmp_path, "codecov.yml", before, after) == [
        "coverage threshold coverage.status.patch.default.target (90) removed"
    ]


def test_lowering_a_per_path_jest_threshold_is_caught(tmp_path: Path) -> None:
    config = (
        "module.exports = {{\n"
        "  coverageThreshold: {{\n"
        "    global: {{ lines: 80 }},\n"
        "    './src/core/': {{ lines: {core} }},\n"
        "  }},\n"
        "}};\n"
    )
    found = _detect(tmp_path, "jest.config.js", config.format(core=95), config.format(core=20))
    assert found == [
        "coverage threshold coverageThreshold['./src/core/'].lines lowered from 95 to 20"
    ]


def test_a_repeated_threshold_in_a_makefile_is_compared_with_its_own_counterpart(
    tmp_path: Path,
) -> None:
    makefile = "unit:\n\tpytest --cov-fail-under=90\n\nslow:\n\tpytest --cov-fail-under={slow}\n"
    found = _detect(tmp_path, "Makefile", makefile.format(slow=85), makefile.format(slow=40))
    assert found == ["coverage threshold --cov-fail-under#2 lowered from 85 to 40"]


def test_lowering_the_first_threshold_is_still_caught(tmp_path: Path) -> None:
    found = _detect(
        tmp_path,
        "codecov.yml",
        CODECOV.format(project=80, patch=90),
        CODECOV.format(project=60, patch=90),
    )
    assert len(found) == 1 and found[0].endswith("target lowered from 80 to 60")


def test_unchanged_or_raised_thresholds_pass(tmp_path: Path) -> None:
    before = CODECOV.format(project=80, patch=90)
    assert (
        _detect(tmp_path / "same", "codecov.yml", before, before + "comment:\n  layout: x\n") == []
    )
    raised = CODECOV.format(project=85, patch=95)
    assert _detect(tmp_path / "raised", "codecov.yml", before, raised) == []


def test_moving_a_threshold_without_lowering_it_passes(tmp_path: Path) -> None:
    before = "coverage:\n  status:\n    project:\n      target: 80%\n"
    after = "coverage:\n  status:\n    project:\n      default:\n        target: 80%\n"
    assert _detect(tmp_path, "codecov.yml", before, after) == []


def test_pyproject_thresholds_are_told_apart_by_section(tmp_path: Path) -> None:
    pyproject = (
        "[tool.coverage.report]\nfail_under = 90\n\n"
        '[tool.pytest.ini_options]\naddopts = "--cov-fail-under={opt}"\n'
    )
    found = _detect(tmp_path, "pyproject.toml", pyproject.format(opt=85), pyproject.format(opt=50))
    assert len(found) == 1 and found[0].endswith("--cov-fail-under lowered from 85 to 50")


def test_package_json_thresholds_are_named_by_their_keys(tmp_path: Path) -> None:
    package = (
        '{{"jest": {{"coverageThreshold": {{"global": {{"lines": 80}}, '
        '"./src/": {{"lines": {src}}}}}}}}}\n'
    )
    found = _detect(tmp_path, "package.json", package.format(src=90), package.format(src=30))
    assert found == [
        "coverage threshold jest.coverageThreshold['./src/'].lines lowered from 90 to 30"
    ]
