from pathlib import Path

from forge import scorecard
from tests.test_compliance import _commit, _git, _repo

BASE = "def area(w: int, h: int) -> int:\n    return w * h\n"
REFORMATTED = "def area(w: int,\n         h: int) -> int:\n    return (w * h)\n"


def test_reformatting_only_is_fluff(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/geo.py": BASE}, "base")
    head = _commit(repo, {"src/pkg/geo.py": REFORMATTED}, "head")

    d = scorecard.score(repo, base, head, only=["scope"]).dimension("scope")

    assert d is not None
    by_id = {s.id: s.raw for s in d.signals}
    assert by_id["fluff"] == 1.0
    assert any("formatting" in i.message for i in d.items)


def test_spread_and_dead_code(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    head = _commit(
        repo,
        {
            "src/pkg/used.py": "def helper() -> int:\n    return 1\n\n\nX = helper()\n",
            "src/pkg/unused.py": "def orphan() -> int:\n    return 2\n",
            "tools/gen/run.py": "Y = 1\n",
            "docs/conf/settings.py": "Z = 2\n",
        },
        "head",
    )

    d = scorecard.score(repo, base, head, only=["scope"]).dimension("scope")

    assert d is not None
    by_id = {s.id: s.raw for s in d.signals}
    assert by_id["spread"] == 2  # src/pkg, tools/gen, docs/conf
    assert by_id["dead"] == 0.5  # orphan is unused, helper is used


def test_declared_scope_makes_other_files_incidental(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/auth/__init__.py": "", "src/billing/__init__.py": ""}, "base")
    for rel, text in {"src/auth/login.py": "A = 1\n", "src/billing/tax.py": "B = 2\n"}.items():
        (repo / rel).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "Add login\n\nForge-Scope: src/auth/**")

    d = scorecard.score(repo, base, "HEAD", only=["scope"]).dimension("scope")

    assert d is not None
    by_id = {s.id: s.raw for s in d.signals}
    assert by_id["fluff"] == 0.5
    assert by_id["spread"] == 1


def test_size_uses_history(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _commit(repo, {"src/pkg/__init__.py": ""}, "init")
    for i in range(12):
        _git(repo, "checkout", "-q", "-b", f"f{i}")
        _commit(repo, {f"src/pkg/m{i}.py": "".join(f"V{j} = {j}\n" for j in range(10))}, "f")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--no-ff", f"f{i}", "-m", f"merge {i}")
    base = "main"
    _git(repo, "checkout", "-q", "-b", "big")
    _commit(repo, {"src/pkg/big.py": "".join(f"W{j} = {j}\n" for j in range(40))}, "big")

    d = scorecard.score(repo, base, "big", only=["scope"]).dimension("scope")

    assert d is not None
    by_id = {s.id: s.raw for s in d.signals}
    assert by_id["size"] == 4.0  # 40 lines vs a typical 10
