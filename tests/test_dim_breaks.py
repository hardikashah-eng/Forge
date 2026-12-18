from pathlib import Path

from forge import scorecard
from tests.test_compliance import _commit, _git, _repo

LIB = (
    "def fetch(url: str) -> str:\n    return url\n\n\n"
    "def parse(text: str) -> int:\n    return len(text)\n\n\n"
    "def unused_helper() -> None:\n    pass\n"
)
USER = "from pkg.lib import fetch, parse\n\nX = parse(fetch('a'))\n"


def _base(tmp_path: Path) -> tuple[Path, str]:
    repo = _repo(tmp_path)
    base = _commit(
        repo,
        {"src/pkg/__init__.py": "", "src/pkg/lib.py": LIB, "src/pkg/app.py": USER},
        "base",
    )
    return repo, base


def test_removing_a_used_function_blocks(tmp_path: Path) -> None:
    repo, base = _base(tmp_path)
    head = _commit(repo, {"src/pkg/lib.py": LIB.replace("def fetch", "def _fetch")}, "head")

    d = scorecard.score(repo, base, head, only=["breaks"]).dimension("breaks")

    assert d is not None
    assert d.gate == "block"
    assert d.extra["count"] == 1
    assert d.score == 30  # 30 points x (0.5 + default criticality 0.5)
    assert any("public fetch was removed (used in src/pkg/app.py)" in i.message for i in d.items)


def test_signature_change_and_declared_break(tmp_path: Path) -> None:
    repo, base = _base(tmp_path)
    (repo / "src/pkg/lib.py").write_text(
        LIB.replace("def parse(text: str)", "def parse(text: str, strict: bool)"),
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "Strict parse\n\nForge-Breaks: parse needs strict=")

    d = scorecard.score(repo, base, "HEAD", only=["breaks"]).dimension("breaks")

    assert d is not None
    assert d.gate == "review"  # declared
    assert any("new required parameter strict" in i.message for i in d.items)


def test_unused_api_removal_goes_to_review(tmp_path: Path) -> None:
    repo, base = _base(tmp_path)
    head = _commit(repo, {"src/pkg/lib.py": LIB.replace("def unused_helper", "def _gone")}, "head")

    d = scorecard.score(repo, base, head, only=["breaks"]).dimension("breaks")

    assert d is not None
    assert d.gate == "review"
    assert d.score == 10


def test_criticality_from_risk_profile_scales_severity(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    profile = "rules:\n  - path: src/pkg/**\n    score: 1.0\n"
    base = _commit(
        repo,
        {
            ".forge/risk-profile.yaml": profile,
            "src/pkg/__init__.py": "",
            "src/pkg/lib.py": LIB,
            "src/pkg/app.py": USER,
        },
        "base",
    )
    head = _commit(repo, {"src/pkg/lib.py": LIB.replace("def fetch", "def _fetch")}, "head")

    d = scorecard.score(repo, base, head, only=["breaks"]).dimension("breaks")

    assert d is not None
    assert d.score == 45  # 30 x (0.5 + 1.0)
