"""Restoring trusted tests never writes through a symlink the PR put in their place."""

import subprocess
from pathlib import Path

from forge import compliance, testrun
from forge.context import open_context
from tests.test_compliance import _git, _repo

LIB = "def add(a: int, b: int) -> int:\n    return a + b\n"
BROKEN = "def add(a: int, b: int) -> int:\n    return a - b\n"
TEST_A = "from lib_a import add\n\n\ndef test_add() -> None:\n    assert add(2, 2) == 4\n"
TEST_B = "from lib_b import add\n\n\ndef test_add() -> None:\n    assert add(2, 2) == 4\n"


def _commit(
    repo: Path,
    files: dict[str, str],
    links: dict[str, str] | None = None,
    drop: tuple[str, ...] = (),
) -> str:
    """Commit files and symlinks (path -> link text); ``drop`` removes paths first."""
    for rel in drop:
        _git(repo, "rm", "-rq", rel)
    for rel, text in files.items():
        path = repo / rel
        if path.is_symlink() or path.exists():
            path.unlink()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    for rel, target in (links or {}).items():
        path = repo / rel
        if path.is_symlink() or path.exists():
            path.unlink()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(target)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "commit")
    out = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def _prepare(repo: Path, base: str, head: str, dest: Path) -> list[str]:
    with open_context(repo, base, head) as ctx:
        restored, _ = testrun.prepare(ctx.base_tree, ctx.head_tree, dest, ctx.standards["python"])
    return restored


def _regular(path: Path, text: str) -> bool:
    return not path.is_symlink() and path.is_file() and path.read_text() == text


def test_a_trusted_test_linked_to_another_keeps_both_contents(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    files = {"lib_a.py": LIB, "lib_b.py": LIB, "tests/test_a.py": TEST_A, "tests/test_b.py": TEST_B}
    base = _commit(repo, files)
    head = _commit(repo, {"lib_a.py": BROKEN}, {"tests/test_a.py": "test_b.py"})
    dest = tmp_path / "prepared"

    assert _prepare(repo, base, head, dest) == ["tests/test_a.py"]
    assert _regular(dest / "tests/test_a.py", TEST_A)
    assert _regular(dest / "tests/test_b.py", TEST_B)


def test_restoring_doesnt_overwrite_the_file_a_link_points_at(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib_a.py": LIB, "tests/test_a.py": TEST_A})
    head = _commit(repo, {"notes.py": "X = 1\n"}, {"tests/test_a.py": "../notes.py"})
    dest = tmp_path / "prepared"

    assert _prepare(repo, base, head, dest) == ["tests/test_a.py"]
    assert _regular(dest / "tests/test_a.py", TEST_A)
    assert _regular(dest / "notes.py", "X = 1\n")


def test_a_link_already_showing_base_content_is_still_replaced(tmp_path: Path) -> None:
    # test_a.py points at test_z.py, which the PR filled with test_a's base content; restoring
    # test_z.py afterwards would otherwise make test_a.py show test_z's tests.
    repo = _repo(tmp_path)
    files = {"lib_a.py": LIB, "lib_b.py": LIB, "tests/test_a.py": TEST_A, "tests/test_z.py": TEST_B}
    base = _commit(repo, files)
    head = _commit(repo, {"tests/test_z.py": TEST_A}, {"tests/test_a.py": "test_z.py"})
    dest = tmp_path / "prepared"

    assert _prepare(repo, base, head, dest) == ["tests/test_a.py", "tests/test_z.py"]
    assert _regular(dest / "tests/test_a.py", TEST_A)
    assert _regular(dest / "tests/test_z.py", TEST_B)


def test_a_linked_directory_above_trusted_tests_becomes_a_real_one(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    files = {
        "lib_a.py": LIB,
        "lib_b.py": LIB,
        "tests/__init__.py": "",
        "tests/sub/__init__.py": "",
        "tests/sub/test_x.py": TEST_A,
        "tests/test_x.py": TEST_B,
    }
    base = _commit(repo, files)
    head = _commit(repo, {"lib_a.py": BROKEN}, {"tests/sub": "."}, drop=("tests/sub",))
    dest = tmp_path / "prepared"

    _prepare(repo, base, head, dest)
    assert not (dest / "tests/sub").is_symlink()
    assert _regular(dest / "tests/sub/test_x.py", TEST_A)
    assert _regular(dest / "tests/test_x.py", TEST_B)


def test_a_linked_directory_brings_no_runner_config_from_the_pr(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib_a.py": LIB, "tests/sub/test_x.py": TEST_A})
    sneaky = "def pytest_configure(config):\n    pass\n"
    head = _commit(
        repo,
        {"evil/conftest.py": sneaky, "evil/helper.py": "X = 1\n"},
        {"tests/sub": "../evil"},
        drop=("tests/sub",),
    )
    dest = tmp_path / "prepared"

    _prepare(repo, base, head, dest)
    assert not (dest / "tests/sub").is_symlink()
    assert _regular(dest / "tests/sub/test_x.py", TEST_A)
    assert _regular(dest / "tests/sub/helper.py", "X = 1\n")  # the PR's other files stay
    assert not (dest / "tests/sub/conftest.py").exists()
    assert not (dest / "evil/conftest.py").exists()


def test_a_directory_linked_to_its_own_ancestor_is_not_copied_into_itself(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib_a.py": LIB, "tests/sub/test_x.py": TEST_A})
    head = _commit(repo, {"lib_a.py": BROKEN}, {"tests/sub": ".."}, drop=("tests/sub",))
    dest = tmp_path / "prepared"

    assert _prepare(repo, base, head, dest) == ["tests/sub/test_x.py"]
    assert not (dest / "tests/sub").is_symlink()
    assert sorted(p.name for p in (dest / "tests/sub").iterdir()) == ["test_x.py"]
    assert _regular(dest / "tests/sub/test_x.py", TEST_A)


def test_a_directory_in_place_of_a_trusted_test_is_replaced(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib_a.py": LIB, "tests/test_a.py": TEST_A})
    head = _commit(
        repo, {"tests/test_a.py/test_other.py": "def test_other() -> None:\n    pass\n"},
        drop=("tests/test_a.py",),
    )  # fmt: skip
    dest = tmp_path / "prepared"

    assert _prepare(repo, base, head, dest) == ["tests/test_a.py"]
    assert _regular(dest / "tests/test_a.py", TEST_A)


def test_a_linked_trusted_test_still_catches_a_broken_function(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    files = {"lib_a.py": LIB, "lib_b.py": LIB, "tests/test_a.py": TEST_A, "tests/test_b.py": TEST_B}
    base = _commit(repo, files)
    head = _commit(repo, {"lib_a.py": BROKEN}, {"tests/test_a.py": "test_b.py"})
    with open_context(repo, base, head) as ctx:
        evidence = testrun.collect(
            ctx.base_tree,
            ctx.head_tree,
            {"python": ctx.standards["python"]},
            (ctx.compare_sha, ctx.head_sha, ctx.policy_sha),
            timeout=300,
        )
    _, head_run = evidence.runs_for("python")
    assert head_run is not None and head_run.ran
    assert sorted(r.outcome for r in head_run.results) == ["failed", "passed"]

    verdict = compliance.check(repo, base, head, test_evidence=evidence)
    assert any(s.finding.snippet == "test_add" for r in verdict.languages for s in r.new)
