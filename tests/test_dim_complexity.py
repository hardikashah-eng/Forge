from pathlib import Path

from forge import scorecard
from tests.test_compliance import _commit, _repo

SIMPLE = "def route(x: int) -> int:\n    if x:\n        return 1\n    return 0\n"
TANGLED = (
    "def route(x: int) -> int:\n"
    "    for i in range(x):\n"
    "        if i and x > 2:\n"
    "            for j in range(i):\n"
    "                if j or i:\n"
    "                    while j:\n"
    "                        j -= 1\n"
    "        elif i:\n"
    "            continue\n"
    "    return 0\n"
)


def test_more_tangled_code_scores_worse(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/route.py": SIMPLE}, "base")
    head = _commit(repo, {"src/pkg/route.py": TANGLED}, "head")

    card = scorecard.score(repo, base, head, only=["complexity"])

    d = card.dimension("complexity")
    assert d is not None
    growth, peak = d.signals
    assert growth.raw is not None and growth.raw > 0.5  # clamped to the bad anchor
    assert peak.raw == 18
    assert d.score is not None and d.score > 50
    # Complexity is informational by default (docs/default-gates.md); its own gate is kept
    assert d.extra.get("undemoted_gate", d.gate) == "review"
    assert any("1 → 18" in i.message for i in d.items)


def test_simplifying_code_scores_well(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/route.py": TANGLED}, "base")
    head = _commit(repo, {"src/pkg/route.py": SIMPLE}, "head")

    d = scorecard.score(repo, base, head, only=["complexity"]).dimension("complexity")

    assert d is not None
    assert d.score == 0
    assert d.gate == "pass"


def test_no_touched_functions_is_not_applicable(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    head = _commit(repo, {"src/pkg/consts.py": "LIMIT = 3\n"}, "head")

    d = scorecard.score(repo, base, head, only=["complexity"]).dimension("complexity")

    assert d is not None
    assert d.score is None
