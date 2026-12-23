"""Scope's spread with a declared scope: count the areas of files outside it, not areas
whose top two directories happen to be wider than a narrow scope glob."""

from pathlib import Path

from forge import scorecard
from forge.dimensions import DimensionResult
from tests.test_compliance import _commit, _git, _repo

LOGIN = "def login() -> int:\n    return 1\n\n\nX = login()\n"


def _scored(tmp_path: Path, scope: str, files: dict[str, str]) -> DimensionResult:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/auth/__init__.py": ""}, "base")
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", f"Change\n\nForge-Scope: {scope}")
    d = scorecard.score(repo, base, "HEAD", only=["scope"]).dimension("scope")
    assert d is not None
    return d


def _raw(d: DimensionResult) -> dict[str, float | None]:
    return {s.id: s.raw for s in d.signals}


def test_scope_narrower_than_its_area_is_not_spread(tmp_path: Path) -> None:
    # The spec's own example: every changed file is inside the declared scope.
    d = _scored(tmp_path, "src/pkg/auth/**, tests/test_auth.py",
                {"src/pkg/auth/login.py": LOGIN,
                 "tests/test_auth.py": "def test_login() -> None:\n    assert True\n"})  # fmt: skip

    assert _raw(d)["fluff"] == 0.0
    assert _raw(d)["spread"] == 0  # main: 1 (area src/pkg isn't inside src/pkg/auth/**)
    assert d.score == 100  # main: 89


def test_single_file_scope_is_not_spread(tmp_path: Path) -> None:
    d = _scored(tmp_path, "src/pkg/auth/login.py", {"src/pkg/auth/login.py": LOGIN})

    assert _raw(d)["spread"] == 0  # main: 1


def test_root_file_in_scope_is_not_spread(tmp_path: Path) -> None:
    d = _scored(tmp_path, "setup.py", {"setup.py": "NAME = 'pkg'\n"})

    assert _raw(d)["spread"] == 0  # main: 1 (area "." never matched a glob)


def test_file_outside_scope_counts_its_area_once(tmp_path: Path) -> None:
    d = _scored(tmp_path, "src/pkg/auth/**",
                {"src/pkg/auth/login.py": "A = 1\n", "src/pkg/billing.py": "B = 2\n",
                 "src/pkg/tax.py": "C = 3\n", "tools/gen/run.py": "D = 4\n"})  # fmt: skip

    assert _raw(d)["fluff"] == 0.75
    assert _raw(d)["spread"] == 2  # src/pkg and tools/gen (main: 2 as well)


def test_file_the_scope_glob_misses_is_spread_like_it_is_fluff(tmp_path: Path) -> None:
    # `*` stops at a slash, so src/pkg/* doesn't cover src/pkg/auth/login.py: that file is
    # outside the scope for fluff, and now for spread too.
    d = _scored(tmp_path, "src/pkg/*", {"src/pkg/auth/login.py": LOGIN})

    assert _raw(d)["fluff"] == 1.0
    assert _raw(d)["spread"] == 1  # main: 0 (the probe src/pkg/x matched src/pkg/*)


def test_test_file_outside_scope_is_fluff_not_spread(tmp_path: Path) -> None:
    d = _scored(tmp_path, "src/pkg/auth/**",
                {"src/pkg/auth/login.py": LOGIN,
                 "tests/test_other.py": "def test_x() -> None:\n    assert True\n"})  # fmt: skip

    fluff = _raw(d)["fluff"]
    assert fluff is not None and fluff > 0
    assert _raw(d)["spread"] == 0  # main: 1, from src/pkg; test files have no area
