"""End-to-end: a temporary git repo, a base commit and a head commit with new failures."""

import subprocess
from pathlib import Path

from forge import compliance

BASE_MOD = """import os


def add(a: int, b: int) -> int:
    return a + b
"""

HEAD_MOD = """import os


def add(a: int, b: int) -> int:
    return a + b


def parse(text: str) -> int:
    try:
        return int(text)
    except:
        return 0


def name() -> int:
    return "forge"
"""


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _commit(repo: Path, files: dict[str, str | None], message: str) -> str:
    for rel, text in files.items():
        if text is None:
            (repo / rel).unlink()
            continue
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    out = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "test")
    return repo


def test_new_findings_cost_points_and_old_ones_do_not(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/mod.py": BASE_MOD}, "base")
    head = _commit(repo, {"src/pkg/mod.py": HEAD_MOD}, "head")

    verdict = compliance.check(repo, base, head)

    (python,) = verdict.languages
    assert python.status == "scored"
    codes = sorted((s.finding.kind, s.finding.code, s.penalty) for s in python.new)
    # bare except is a standards rule (error, 10); returning str from an int function is a
    # type error (10). The unused `import os` was already there at base, so it is free.
    assert codes == [("rule", "E722", 10), ("type", "return-value", 10)]
    assert python.preexisting == 1
    assert verdict.score == 80
    assert verdict.gate == "pass"


def test_blocking_rule_blocks(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    head = _commit(
        repo,
        {"src/pkg/calc.py": "def calc(expr: str) -> object:\n    return eval(expr)\n"},
        "head",
    )

    verdict = compliance.check(repo, base, head)

    assert verdict.gate == "block"
    assert "py.no-eval" in verdict.languages[0].blocking_rules


def test_same_inputs_give_the_same_fingerprint(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/mod.py": BASE_MOD}, "base")
    head = _commit(repo, {"src/pkg/mod.py": HEAD_MOD}, "head")

    first = compliance.check(repo, base, head)
    second = compliance.check(repo, base, head)

    assert first.fingerprint == second.fingerprint
    assert first.score == second.score


def test_pr_cannot_relax_its_own_standards(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    relax = (
        "language: python\nrules:\n  - id: py.no-eval\n    title: t\n    description: d\n"
        "    rationale: r\n    severity: info\n    check: { ruff: [S307] }\n    status: disabled\n"
    )
    head = _commit(
        repo,
        {
            ".forge/standards/python.yaml": relax,
            "src/pkg/calc.py": "def calc(expr: str) -> object:\n    return eval(expr)\n",
        },
        "head",
    )

    verdict = compliance.check(repo, base, head)

    assert verdict.gate == "block"


def test_unformatted_file_costs_one_point(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": ""}, "base")
    head = _commit(repo, {"src/pkg/fmt.py": "VALUE = {'a':1}\n\n\n"}, "head")

    verdict = compliance.check(repo, base, head)

    (python,) = verdict.languages
    assert [(s.finding.kind, s.penalty) for s in python.new] == [("format", 1)]
    assert verdict.score == 99


def test_errors_from_unresolved_imports_are_evidence_not_defects() -> None:
    from forge.findings import Finding
    from forge.runners.python import unseen_import_effects

    def f(code: str, path: str = "a.py", message: str = "m") -> Finding:
        return Finding(kind="type", tool="mypy", code=code, path=path, line=1, message=message,
                       snippet="")  # fmt: skip

    out = unseen_import_effects(
        [
            f("import-not-found"),
            f("untyped-decorator"),
            f("misc", message='Class cannot subclass "X" (has type "Any")'),
            f("arg-type"),  # a real error stays a real error
            f("untyped-decorator", path="b.py"),  # b.py resolved all its imports
        ]
    )
    assert [x.code for x in out] == [
        "import-not-found",
        "import-not-found/untyped-decorator",
        "import-not-found/misc",
        "arg-type",
        "untyped-decorator",
    ]
