from pathlib import Path

from forge import scorecard
from tests.test_compliance import _commit, _repo

CLEAR = '''def total(prices: list[int]) -> int:
    """Sum the prices."""
    return sum(prices)
'''

MURKY = (
    "def Total(Prices):\n    X = 0\n"
    + "".join(f"    {'    ' * i}if Prices:\n" for i in range(7))
    + "        "
    + "    " * 7
    + "X = 1\n"
    + "".join(f"    X += {i}\n" for i in range(130))
    + "    return X\n"
)


def test_long_deep_badly_named_code_scores_low(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/calc.py": CLEAR}, "base")
    head = _commit(repo, {"src/pkg/calc.py": MURKY}, "head")

    d = scorecard.score(repo, base, head, only=["readability"]).dimension("readability")

    assert d is not None
    by_id = {s.id: s for s in d.signals}
    assert by_id["length"].raw is not None and by_id["length"].raw > 120
    assert by_id["nesting"].raw == 7
    assert by_id["naming"].raw is not None and by_id["naming"].raw > 0
    assert d.score is not None and d.score < 60
    assert d.extra.get("undemoted_gate", d.gate) == "review"  # informational by default


def test_clear_code_scores_high(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    head = _commit(repo, {"src/pkg/calc.py": CLEAR}, "head")

    d = scorecard.score(repo, base, head, only=["readability"]).dimension("readability")

    assert d is not None
    assert d.score == 100
