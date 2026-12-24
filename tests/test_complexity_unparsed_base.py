"""Complexity when a touched file's base version exists but can't be parsed.

Forge can't tell whether such a file's touched functions are new or modified, so it must
not call them new, must not fold them into growth, and must say growth wasn't measured.
"""

from pathlib import Path

from forge import report, scorecard
from forge.dimensions import DimensionResult
from tests.test_compliance import _commit, _repo
from tests.test_dim_complexity import SIMPLE, TANGLED

BROKEN = SIMPLE + "\ndef half(:\n    pass\n"  # a syntax error left on the base branch
STEADY = "def other(x: int) -> int:\n    if x:\n        return 2\n    return 0\n"
NOTE = "src/pkg/route.py: base version could not be parsed; growth not measured"


Files = dict[str, str | None]


def _complexity(tmp_path: Path, base: Files, head: Files) -> DimensionResult:
    repo = _repo(tmp_path)
    base_sha = _commit(repo, {"src/pkg/__init__.py": "", **base}, "base")
    head_sha = _commit(repo, head, "head")
    d = scorecard.score(repo, base_sha, head_sha, only=["complexity"]).dimension("complexity")
    assert d is not None
    return d


def test_unparseable_base_is_not_called_new(tmp_path: Path) -> None:
    d = _complexity(tmp_path, {"src/pkg/route.py": BROKEN}, {"src/pkg/route.py": TANGLED})

    assert [(i.signal, i.message) for i in d.items] == [
        ("peak", "route: complexity 18 (base version unparseable)")
    ]
    assert d.incomplete == [NOTE]  # not "only new functions touched"
    growth, peak = d.signals
    assert growth.raw is None
    assert peak.raw == 18


def test_unparseable_base_is_flagged_beside_measured_growth(tmp_path: Path) -> None:
    other = STEADY.replace("return 2", "return 3")
    d = _complexity(
        tmp_path,
        {"src/pkg/route.py": BROKEN, "src/pkg/other.py": STEADY},
        {"src/pkg/route.py": TANGLED, "src/pkg/other.py": other},
    )

    growth, peak = d.signals
    assert growth.raw == 0.0
    assert growth.detail == "1 → 1 in 1 fn"  # route.py's functions stay out of growth
    assert peak.raw == 18
    assert d.incomplete == [NOTE]


def test_scorecard_says_why_growth_is_partial(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base: Files = {
        "src/pkg/__init__.py": "",
        "src/pkg/route.py": BROKEN,
        "src/pkg/other.py": STEADY,
    }
    base_sha = _commit(repo, base, "base")
    head: Files = {"src/pkg/route.py": TANGLED, "src/pkg/other.py": STEADY.replace("2", "3")}
    head_sha = _commit(repo, head, "head")

    card = scorecard.score(repo, base_sha, head_sha, only=["complexity"])

    assert f"partial: {NOTE}" in report.scorecard_markdown(card)


def test_missing_base_still_means_new(tmp_path: Path) -> None:
    d = _complexity(tmp_path, {}, {"src/pkg/route.py": TANGLED})

    assert [i.message for i in d.items] == ["new route: complexity 18"]
    assert d.incomplete == ["only new functions touched; growth not measured"]
