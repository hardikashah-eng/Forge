"""A risk profile whose criticality isn't a number between 0 and 1 is refused when it is read.

NaN compares false with every threshold, so before this a ``.nan`` score dropped a critical
path out of a custom dimension's ``profile_min_criticality`` (a block became "doesn't apply")
and crashed Risk with ``Invalid literal for Fraction``; a negative score made Risk negative.
"""

from pathlib import Path

import pytest

from forge import risk_profile, scorecard
from forge.dimensions import DimensionResult
from tests.test_compliance import _commit
from tests.test_custom_dimensions import PROFILE, _base

NAN_RULE = PROFILE.replace("score: 1.0", "score: .nan")
REFUSED = "criticality must be a number between 0 and 1"


def _card(tmp_path: Path, profile: str, change: dict[str, str | None]) -> scorecard.Scorecard:
    repo, base = _base(tmp_path, {".forge/risk-profile.yaml": profile})
    head = _commit(repo, change, "change brakes")
    return scorecard.score(repo, base, head)


def _dim(card: scorecard.Scorecard, dimension_id: str) -> DimensionResult:
    found = card.dimension(dimension_id)
    assert found is not None
    return found


# Not code, so Risk scores nothing.
YAML_ONLY: dict[str, str | None] = {"src/brake/limits.yaml": "max_decel: 9\n"}
CODE: dict[str, str | None] = {"src/brake/b.py": "def f():\n    return 2\n"}


@pytest.mark.parametrize(
    "profile",
    [
        NAN_RULE,
        PROFILE.replace("score: 1.0", "score: nan"),  # a plain string; float() made it NaN
        PROFILE.replace("default: 0.2", "default: .nan").replace("src/brake/**", "docs/**"),
        PROFILE.replace("score: 1.0", "score: -1"),
    ],
    ids=["nan-rule", "nan-string", "nan-default", "negative"],
)
def test_custom_dimension_on_a_critical_path_is_never_a_silent_pass(
    tmp_path: Path, profile: str
) -> None:
    # On main each of these read below profile_min_criticality: "doesn't apply", pass.
    d = _dim(_card(tmp_path, profile, YAML_ONLY), "traceability")
    assert d.gate == "block" and d.score is None
    assert REFUSED in d.reasons[0] and d.reasons[0].startswith("refused to score: ")
    assert d.spec_path == ".forge/dimensions/trace.yaml"


def test_a_valid_profile_still_scores_as_before(tmp_path: Path) -> None:
    card = _card(tmp_path, PROFILE, CODE)
    assert _dim(card, "traceability").score == 0  # critical, untraced: unchanged
    risk = _dim(card, "risk")
    assert (risk.score, risk.gate, risk.extra["max_criticality"]) == (21, "pass", 1.0)


def test_risk_refuses_nan_instead_of_crashing(tmp_path: Path) -> None:
    # On main: ValueError "Invalid literal for Fraction: 'nan'" from scorecard.score.
    card = _card(tmp_path, NAN_RULE, CODE)
    risk = _dim(card, "risk")
    assert risk.gate == "block" and risk.score is None
    assert "rules[0] (src/brake/**) score is nan" in risk.reasons[0]
    assert card.gate == "block"


def test_risk_refuses_a_negative_criticality(tmp_path: Path) -> None:
    # On main: Risk -21, pass.
    risk = _dim(_card(tmp_path, PROFILE.replace("score: 1.0", "score: -1"), CODE), "risk")
    assert risk.gate == "block" and risk.score is None and REFUSED in risk.reasons[0]


def test_risk_refuses_criticality_above_one(tmp_path: Path) -> None:
    # On main: Risk 105, past the 0-100 scale.
    risk = _dim(_card(tmp_path, PROFILE.replace("score: 1.0", "score: 5"), CODE), "risk")
    assert risk.score is None and "score is 5;" in risk.reasons[0]


def test_risk_holds_a_change_that_touches_no_code(tmp_path: Path) -> None:
    # The profile is checked before Risk looks for code, so auto-approval, which needs the
    # gate to pass, can't pass a docs-only PR against an unusable profile either.
    risk = _dim(_card(tmp_path, NAN_RULE, YAML_ONLY), "risk")
    assert risk.gate == "block" and risk.score is None


def test_breaks_refuses_before_weighting_a_break(tmp_path: Path) -> None:
    repo, base = _base(tmp_path, {".forge/risk-profile.yaml": NAN_RULE,
                                  "src/brake/api.py": "def stop(force):\n    return force\n",
                                  "src/ui/u.py": "from api import stop\nstop(1)\n"})  # fmt: skip
    renamed: dict[str, str | None] = {"src/brake/api.py": "def halt(force):\n    return force\n"}
    head = _commit(repo, renamed, "rename")
    breaks = _dim(scorecard.score(repo, base, head, only=["breaks"]), "breaks")
    assert breaks.gate == "block" and breaks.score is None
    assert REFUSED in breaks.reasons[0]


def test_the_refusal_follows_on_check_error(tmp_path: Path) -> None:
    policy = "version: 1\ngate:\n  on_check_error: review\n"
    repo, base = _base(tmp_path, {".forge/risk-profile.yaml": NAN_RULE,
                                  ".forge/policy.yaml": policy})  # fmt: skip
    head = _commit(repo, YAML_ONLY, "change brakes")
    card = scorecard.score(repo, base, head)
    assert _dim(card, "traceability").gate == "review"
    assert _dim(card, "risk").gate == "review"


# --- loading -------------------------------------------------------------------------------


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / ".forge" / "risk-profile.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return tmp_path


def test_load_returns_the_profile_or_none(tmp_path: Path) -> None:
    assert risk_profile.load(tmp_path) is None
    text = "default: 0\nrules:\n  - path: a/**\n    score: 1\n  - path: b/**\n    score: '0.5'\n"
    data = risk_profile.load(_write(tmp_path, text))
    assert data is not None and data["default"] == 0 and len(data["rules"]) == 2
    assert risk_profile.load(_write(tmp_path, "")) == {}  # empty: no rules, spec default
    assert risk_profile.load(_write(tmp_path, "rules:\n  - path: a/**\n")) is not None


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("default: .inf\n", "default is inf"),
        ("default: -.inf\n", "default is -inf"),
        ("rules:\n  - path: a/**\n    score: true\n", "rules[0] (a/**) score is True"),
        ("rules:\n  - path: a/**\n    score: high\n", "rules[0] (a/**) score is 'high'"),
        ("rules:\n  - path: a/**\n    score: 1.01\n", "rules[0] (a/**) score is 1.01"),
        ("default: ~\n", "default is None"),
    ],
)
def test_load_refuses_what_criticality_cannot_be(tmp_path: Path, text: str, said: str) -> None:
    with pytest.raises(risk_profile.ProfileError, match=REFUSED) as caught:
        risk_profile.load(_write(tmp_path, text))
    assert said in str(caught.value)


def test_every_bad_value_is_named_at_once() -> None:
    data = {"default": float("nan"), "rules": [{"path": "a", "score": 0.3},
                                               {"path": "b", "score": -0.1}]}  # fmt: skip
    problems = risk_profile.problems_in(data)
    assert [p.split(" is ")[0] for p in problems] == ["default", "rules[1] (b) score"]


def test_load_refuses_a_file_that_is_not_a_profile(tmp_path: Path) -> None:
    with pytest.raises(risk_profile.ProfileError, match="must be a mapping"):
        risk_profile.load(_write(tmp_path, "- 1\n- 2\n"))
    with pytest.raises(risk_profile.ProfileError, match="doesn't parse"):
        risk_profile.load(_write(tmp_path, "rules: [\n"))


def test_refuse_marks_the_result_with_the_policy_level() -> None:
    result = DimensionResult(id="x", title="X", direction="lower_is_better", score=3)
    out = risk_profile.refuse(result, "review", risk_profile.ProfileError("bad"))
    assert out is result and (out.score, out.gate) == (None, "review")
    assert out.reasons == ["refused to score: bad"] and out.incomplete == ["bad"]
