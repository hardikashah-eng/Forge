"""Maintainability's dependency count reads package names, not prefixes that look like URLs.

A package whose name starts with "http" (httpx, httplib2, http-ece) is a new dependency
like any other; a bare URL or VCS link in requirements*.txt names no package.
"""

from pathlib import Path

from forge import scorecard
from forge.dimensions import DimensionResult
from tests.test_compliance import _commit, _repo

PYPROJECT = '[project]\nname = "x"\ndependencies = [{deps}]\n'


def _maintainability(repo: Path, base: str, head: str) -> DimensionResult:
    d = scorecard.score(repo, base, head, only=["maintainability"]).dimension("maintainability")
    assert d is not None
    return d


def _new_dependencies(d: DimensionResult) -> list[str]:
    return [i.message for i in d.items if i.signal == "dependencies"]


def _raw(d: DimensionResult) -> float | None:
    return next(s.raw for s in d.signals if s.id == "dependencies")


def test_pyproject_dependencies_named_http_are_counted(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"pyproject.toml": PYPROJECT.format(deps='"requests>=2"')}, "base")
    head = _commit(
        repo,
        {"pyproject.toml": PYPROJECT.format(deps='"requests>=2", "httpx>=0.27", "httplib2"')},
        "head",
    )

    d = _maintainability(repo, base, head)

    assert _new_dependencies(d) == ["new dependency httplib2", "new dependency httpx"]
    assert _raw(d) == 2


def test_requirements_dependency_named_http_is_counted(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"requirements.txt": "requests==2.32.0\n"}, "base")
    head = _commit(repo, {"requirements.txt": "requests==2.32.0\nhttp-ece==1.2.0\n"}, "head")

    d = _maintainability(repo, base, head)

    assert _new_dependencies(d) == ["new dependency http-ece"]
    assert _raw(d) == 1


def test_urls_and_vcs_links_name_no_package(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"requirements.txt": "requests==2.32.0\n"}, "base")
    links = (
        "https://example.com/wheels/pkg-1.0-py3-none-any.whl\n"
        "http://example.com/pkg-1.0.tar.gz\n"
        "git+https://example.com/org/repo.git#egg=repo\n"
        "hg+https://example.com/org/other#egg=other\n"
        "file:///opt/wheels/local-1.0.tar.gz\n"
    )
    head = _commit(repo, {"requirements.txt": "requests==2.32.0\n" + links}, "head")

    d = _maintainability(repo, base, head)

    assert _new_dependencies(d) == []
    assert _raw(d) == 0
