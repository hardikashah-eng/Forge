"""Python standards rules whose ruff codes the lint selection leaves out still fire.

``py.no-print-in-library`` names T201, which the default ruff selection (E, F, B, I, UP, S)
doesn't take in: ruff never reported it, so the rule never fired. It also matched test
files kept under ``src/`` (``src/pkg/tests/test_x.py``, ``src/pkg/conftest.py``).
"""

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from forge import compliance, standards
from forge.runners import python as pyrunner
from forge.runners.python import PythonRunner
from forge.standards import Standards
from tests.test_compliance import _commit, _repo

LIB = "src/pkg/mod.py"
TEST_UNDER_SRC = "src/pkg/tests/test_mod.py"
CONFTEST_UNDER_SRC = "src/pkg/conftest.py"
SUFFIX_TEST_UNDER_SRC = "src/pkg/mod_test.py"
OUTSIDE_SRC = "tools/build.py"


def _defaults() -> Standards:
    return standards.load("python").standards


def _rule(std: Standards, rule_id: str) -> Any:
    return next(r for r in std.active_rules() if r.id == rule_id)


def _lint_only(std: Standards) -> Standards:
    return std.model_copy(update={"checks": {"lint": std.checks["lint"]}})


def _item(path: Path, code: str, line: int = 1) -> dict[str, Any]:
    return {"filename": str(path), "code": code, "location": {"row": line}, "message": code}


class FakeRuff:
    """Stands in for the pinned ruff: records each call and answers from fixed output."""

    def __init__(self, root: Path, findings: list[tuple[str, str]], known: list[Any]) -> None:
        self.root = root
        self.findings = findings
        self.known = known
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        if args[:2] == ("ruff", "rule"):
            if not isinstance(self.known, list):
                return subprocess.CompletedProcess(args, 2, "", "ruff: no such command")
            return subprocess.CompletedProcess(args, 0, json.dumps(self.known), "")
        if args[:2] == ("ruff", "check"):
            items = [_item(self.root / path, code) for path, code in self.findings]
            return subprocess.CompletedProcess(args, 0, json.dumps(items), "")
        return subprocess.CompletedProcess(args, 0, "ruff 0.16.9\n", "")

    def check_args(self) -> tuple[str, ...]:
        return next(c for c in self.calls if c[:2] == ("ruff", "check"))


def _known(*codes: str) -> list[Any]:
    return [{"code": c, "status": {"Stable": {"since": "v0.0.1"}}} for c in codes]


def _run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    std: Standards,
    findings: list[tuple[str, str]],
    known: Any,
) -> tuple[FakeRuff, list[tuple[str, str, str | None]]]:
    fake = FakeRuff(tmp_path, findings, known)
    monkeypatch.setattr(pyrunner, "_tool", fake)
    files = sorted({path for path, _ in findings})
    for path in files:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("print('x')\n", encoding="utf-8")
    result = PythonRunner().run(tmp_path, files, _lint_only(std), tmp_path)
    out = [compliance._classify(f, std) for f in result.findings]
    return fake, [(f.path, f.code, f.rule_id) for f in out]


# --- the rule's paths -----------------------------------------------------------------


@pytest.mark.parametrize("path", [TEST_UNDER_SRC, CONFTEST_UNDER_SRC, SUFFIX_TEST_UNDER_SRC])
def test_print_rule_skips_tests_kept_under_src(path: str) -> None:
    rule = _rule(_defaults(), "py.no-print-in-library")

    assert not rule.applies_to(path)


def test_print_rule_still_covers_library_code() -> None:
    rule = _rule(_defaults(), "py.no-print-in-library")

    assert rule.applies_to(LIB)
    assert rule.applies_to("src/pkg/testing.py")  # not a test file, despite its name
    assert not rule.applies_to(OUTSIDE_SRC)


def test_print_rule_excludes_every_python_test_path() -> None:
    std = _defaults()
    rule = _rule(std, "py.no-print-in-library")

    assert set(std.tests.paths) <= set(rule.exclude)
    assert "**/conftest.py" in rule.exclude


def test_python_standards_version_moved_past_0_1_0() -> None:
    assert _defaults().version != "0.1.0"


# --- the runner asks ruff for rule-only codes -------------------------------------------


def test_ruff_is_asked_for_a_code_only_a_rule_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    std = _defaults()
    assert not any("T201".startswith(s) for s in std.checks["lint"].select)

    fake, _ = _run(tmp_path, monkeypatch, std, [(LIB, "T201")], _known("T201", "E722"))

    args = fake.check_args()
    assert "--extend-select" in args
    assert args[args.index("--extend-select") + 1] == "T201"


def test_print_in_library_code_is_a_rule_finding_and_tests_are_not_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    findings = [
        (LIB, "T201"),
        (TEST_UNDER_SRC, "T201"),
        (CONFTEST_UNDER_SRC, "T201"),
        (OUTSIDE_SRC, "T201"),
        (TEST_UNDER_SRC, "E501"),  # a selected code stays wherever ruff reports it
    ]

    _, out = _run(tmp_path, monkeypatch, _defaults(), findings, _known("T201"))

    assert (LIB, "T201", "py.no-print-in-library") in out
    assert [o for o in out if o[1] == "T201"] == [(LIB, "T201", "py.no-print-in-library")]
    assert (TEST_UNDER_SRC, "E501", None) in out


def test_codes_the_selection_has_are_not_asked_for_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    std = _defaults()
    lint = std.checks["lint"].model_copy(update={"select": ["E", "F", "B", "S", "T20"]})
    std = std.model_copy(update={"checks": {**std.checks, "lint": lint}})

    fake, out = _run(tmp_path, monkeypatch, std, [(TEST_UNDER_SRC, "T201")], _known("T201"))

    assert "--extend-select" not in fake.check_args()
    assert not any(c[:2] == ("ruff", "rule") for c in fake.calls)
    # the repo selected T20 itself, so ruff's report stands (outside the rule, unruled)
    assert out == [(TEST_UNDER_SRC, "T201", None)]


def test_a_code_ruff_does_not_know_is_not_asked_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    std = _defaults()
    made_up = std.rules[0].model_copy(
        update={"id": "py.repo-rule", "check": {"ruff": ["ZZZ999"]}, "status": "active"}
    )
    std = std.model_copy(update={"rules": [*std.rules, made_up]})

    fake, _ = _run(tmp_path, monkeypatch, std, [(LIB, "T201")], _known("T201"))

    args = fake.check_args()
    assert args[args.index("--extend-select") + 1] == "T201"


@pytest.mark.parametrize(
    "known",
    [
        None,  # ruff couldn't list its rules
        [{"code": "T201", "status": {"Removed": {"since": "0.1.0"}}}],
    ],
)
def test_nothing_is_added_when_ruff_cannot_vouch_for_the_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, known: Any
) -> None:
    fake, out = _run(tmp_path, monkeypatch, _defaults(), [(LIB, "E722")], known)

    assert "--extend-select" not in fake.check_args()
    assert out == [(LIB, "E722", "py.no-bare-except")]


# --- end to end with the pinned ruff ----------------------------------------------------


@pytest.fixture
def real_ruff(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the installed ruff; route to its executable when it isn't an importable module."""
    if importlib.util.find_spec("ruff") is not None:
        return
    exe = shutil.which("ruff")
    if exe is None:
        pytest.skip("ruff is not installed")
    original = pyrunner._tool

    def tool(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        if args and args[0] == "ruff":
            cmd = [exe, *args[1:]]
            return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
        return original(*args, cwd=cwd)

    monkeypatch.setattr(pyrunner, "_tool", tool)


@pytest.mark.usefixtures("real_ruff")
def test_compliance_flags_a_new_print_in_library_code_only(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    talk = 'def talk() -> None:\n    print("hi")\n'
    head = _commit(
        repo,
        {
            LIB: talk,
            TEST_UNDER_SRC: 'def test_talk() -> None:\n    print("hi")\n',
            CONFTEST_UNDER_SRC: 'print("collecting")\n',
        },
        "head",
    )

    verdict = compliance.check(repo, base, head)

    (python,) = verdict.languages
    prints = [s.finding for s in python.new if s.finding.code == "T201"]
    assert [(f.path, f.rule_id) for f in prints] == [(LIB, "py.no-print-in-library")]
    assert [s.penalty_key for s in python.new if s.finding.code == "T201"] == ["rule_warning"]
