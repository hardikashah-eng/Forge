from pathlib import Path

from forge import scorecard
from tests.test_compliance import _commit, _repo

CODE = "def brake(speed: int) -> int:\n    return speed // 2\n"
CHANGED = "def brake(speed: int) -> int:\n    return max(0, speed // 2 - 1)\n"


def test_low_criticality_untested_change_is_low_risk(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/car/__init__.py": "", "src/car/brake.py": CODE}, "base")
    head = _commit(repo, {"src/car/brake.py": CHANGED}, "head")

    d = scorecard.score(repo, base, head, only=["risk"]).dimension("risk")

    assert d is not None
    # c = 0.2 (no profile); p = churn 0.01 + test gap 0.20 = 0.21; r = 0.042 -> 4
    assert d.score == 4
    assert d.gate == "pass"
    assert d.extra["profile"] == "default criticality"


def test_critical_bug_prone_code_goes_to_review(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    profile = "default: 0.2\nrules:\n  - path: src/car/**\n    score: 1.0\n"
    _commit(repo, {"src/car/__init__.py": "", "src/car/brake.py": CODE,
                   ".forge/risk-profile.yaml": profile}, "init")  # fmt: skip
    for i in range(5):
        _commit(repo, {"src/car/brake.py": CODE + f"# fix {i}\n"}, f"fix bug {i}")
    base = _commit(repo, {"src/car/brake.py": CODE}, "tidy")
    head = _commit(repo, {"src/car/brake.py": CHANGED}, "head")

    d = scorecard.score(repo, base, head, only=["risk"]).dimension("risk")

    assert d is not None
    by_id = {s.id: s.raw for s in d.signals}
    assert by_id["bugfix"] == 5
    assert by_id["churn"] == 7
    # c = 1.0; p = 0.30 + 0.2*(7/20) + 0.20 = 0.57 -> 57
    assert d.score == 57
    assert d.extra.get("undemoted_gate", d.gate) == "review"  # informational by default


def test_concurrency_counts_as_risky_change_type(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/car/__init__.py": "", "src/car/brake.py": CODE}, "base")
    head = _commit(repo, {"src/car/brake.py": "import threading\n\n" + CHANGED}, "head")

    d = scorecard.score(repo, base, head, only=["risk"]).dimension("risk")

    assert d is not None
    change = next(s for s in d.signals if s.id == "change_type")
    assert change.raw == 1.0
