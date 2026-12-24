"""Custom dimension files whose collector ``params`` the collector can't use.

Such a file used to load cleanly, pass ``forge dimensions check`` and then crash every
``forge score`` (KeyError, re.error, ValueError) or quietly measure something else. It now
fails closed like a file that doesn't parse.
"""

from pathlib import Path

import pytest

from forge import cli, custom_dimensions, scorecard
from tests.test_compliance import _commit, _repo

ROOT = Path(__file__).resolve().parents[1]


def _file(method: str, collector: str, params: str) -> str:
    return (
        "id: custom\ntitle: Custom\nstatus: active\n"
        f"scoring:\n  method: {method}\n  signals:\n"
        f"    - id: s\n      collector: {collector}\n      params: {params}\n"
    )


def _load(tmp_path: Path, text: str) -> tuple[list[str], list[str]]:
    folder = tmp_path / ".forge" / "dimensions"
    folder.mkdir(parents=True)
    (folder / "custom.yaml").write_text(text, encoding="utf-8")
    loaded, problems = custom_dimensions.load(tmp_path)
    return [item.spec.id for item in loaded], problems


UNUSABLE = [
    ("penalty", "pattern", '{ message: "no debug prints" }', "params.pattern is required"),
    ("penalty", "pattern", '{ pattern: "print(" }', "params.pattern isn't a regular expression"),
    ("weighted", "requirement_ids", '{ pattern: "REQ-(" }', "isn't a regular expression"),
    ("weighted", "requirement_ids", "{ pattern: null }", "params.pattern should be a regular"),
    ("weighted", "requirement_ids", "{ source: commits }", "params.source should be a list"),
    ("weighted", "requirement_ids", "{ source: [comits] }", "params.source has 'comits'"),
    ("weighted", "history", '{ days: "a year" }', "params.days should be a number"),
    ("weighted", "history", "{ days: [30] }", "params.days should be a number"),
    ("weighted", "history", "{ metric: bugfixes }", "params.metric should be one of churn"),
    ("weighted", "diff_stats", "{ metric: file }", "params.metric should be one of lines"),
    ("weighted", "file_present", '{ when_changed: ["src/**"] }', "params.when_changed should"),
    (
        "weighted",
        "file_present",
        "{ when_changed: { profile_min_criticality: high } }",
        "params.when_changed.profile_min_criticality should be a number",
    ),
    ("weighted", "file_present", '{ require_changed: "docs/**" }', "params.require_changed"),
    ("penalty", "diff_stats", "{ points: ten }", "params.points should be a number"),
    ("penalty", "diff_stats", "{ points: -5 }", "params.points can't be negative"),
]


@pytest.mark.parametrize(("method", "collector", "params", "problem"), UNUSABLE)
def test_unusable_params_are_a_problem_with_the_file(
    tmp_path: Path, method: str, collector: str, params: str, problem: str
) -> None:
    loaded, problems = _load(tmp_path, _file(method, collector, params))
    assert loaded == []  # never scored with params its collector can't use
    assert len(problems) == 1
    assert problems[0].startswith(".forge/dimensions/custom.yaml: signal s: ")
    assert problem in problems[0]


USABLE = [
    ("penalty", "pattern", '{ pattern: "print\\\\(", points: 2.5, message: "debug" }'),
    ("weighted", "requirement_ids", "{}"),
    ("weighted", "requirement_ids", "{ source: [commits, code_comments, pr_description] }"),
    ("weighted", "history", '{ metric: reverts, days: "90" }'),
    ("weighted", "diff_stats", "{ metric: files }"),
    ("weighted", "file_present", "{ when_changed: { profile_min_criticality: 1 } }"),
    ("weighted", "profile_criticality", "{ anything: [1, 2] }"),
    ("weighted", "reviewers", "{ require_role: safety-assessor }"),  # not built: scored later
]


@pytest.mark.parametrize(("method", "collector", "params"), USABLE)
def test_usable_params_still_load(tmp_path: Path, method: str, collector: str, params: str) -> None:
    assert _load(tmp_path, _file(method, collector, params)) == (["custom"], [])


def test_the_shipped_example_still_loads(tmp_path: Path) -> None:
    example = ROOT / "dimensions" / "examples" / "iso26262.yaml"
    assert _load(tmp_path, example.read_text(encoding="utf-8")) == (["iso26262"], [])


def test_param_problems_names_every_signal() -> None:
    spec = custom_dimensions.DimensionFile.model_validate(
        {
            "id": "two",
            "title": "Two",
            "scoring": {
                "method": "penalty",
                "signals": [
                    {"id": "a", "collector": "pattern", "params": {"points": "x"}},
                    {"id": "b", "collector": "history", "params": {"metric": None}},
                ],
            },
        }
    )
    assert custom_dimensions.param_problems(spec) == [
        "signal a: params.pattern is required",
        "signal a: params.points should be a number, not 'x'",
        "signal b: params.metric should be one of churn, bugfix, reverts, not None",
    ]


def test_score_fails_closed_instead_of_crashing(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    bad = _file("penalty", "pattern", '{ message: "no debug prints" }')
    base = _commit(repo, {".forge/dimensions/debug.yaml": bad, "src/a.py": "x = 1\n"}, "base")
    head = _commit(repo, {"src/a.py": "x = 1\nprint(x)\n"}, "print")
    card = scorecard.score(repo, base, head, only=["custom", "custom_dimensions"])
    assert card.dimension("custom") is None
    broken = card.dimension("custom_dimensions")
    assert broken is not None and broken.gate == "block"
    assert any("params.pattern is required" in i for i in broken.incomplete)
    assert card.gate == "block"


def test_check_command_reports_unusable_params(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _load(tmp_path, _file("weighted", "history", "{ days: forever }"))
    assert cli.main(["dimensions", "check", "--repo", str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "custom.yaml: signal s: params.days should be a number, not 'forever'" in err
