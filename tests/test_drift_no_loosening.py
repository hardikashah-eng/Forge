"""detect-drift's proposal raises; a rule it adds never lowers a file the reviewer rated higher.

Criticality takes the longest matching pattern, so a new area rule such as ``src/app/**``
outranks a shorter reviewed rule such as ``**/ui*`` for every file both match.
"""

import subprocess
from pathlib import Path

import pytest

from forge import drift
from forge.custom_dimensions import criticality
from tests.test_profiling import _commit

REVIEWED = """version: 1
default: 0.1
rules:
- {path: "**/ui*", score: 0.9, reviewed_by: a}
- {path: "**/*.sql", score: 0.8, reviewed_by: a}
"""


@pytest.fixture
def hot_repo(tmp_path: Path) -> Path:
    """``src/app`` became a hot spot; the reviewed profile has no rule for the area."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@e.com"],
                 ["config", "user.name", "t"]):  # fmt: skip
        subprocess.run(["git", "-C", str(repo), *args], check=True)
    _commit(repo, 0, "init", {
        "src/app/brakes.py": "def stop():\n    return 0\n",
        "src/app/ui.py": "import brakes\n",
        "src/app/labels.py": "TEXT = 1\n",
        "src/app/schema.sql": "create table t (x int);\n",
        "src/auth/tokens.py": "def check():\n    return True\n",
    })  # fmt: skip
    for i in range(9):
        _commit(repo, 10 + i, f"fix brake bug {i}", {
            "src/app/brakes.py": f"def stop():\n    return {i + 1}\n",
            "src/app/ui.py": f"import brakes\n# {i}\n",
            "src/app/labels.py": f"TEXT = {i}\n",
        })  # fmt: skip
    _commit(repo, 301, "review the risk profile",
            {".forge/risk-profile.yaml": REVIEWED})  # fmt: skip
    return repo


def _hot_spot(path: str, live: float, proposed: float) -> drift.Finding:
    return drift.Finding(kind="hot spot", path=path, live=live, proposed=proposed, reason="r")


def test_a_new_area_rule_keeps_files_the_reviewer_rated_higher(hot_repo: Path) -> None:
    result = drift.detect(hot_repo)
    assert result is not None
    assert ("hot spot", "src/app/**") in {(f.kind, f.path) for f in result.findings}
    assert criticality(result.profile, "src/app/ui.py") == 0.9  # main: 0.4
    assert criticality(result.profile, "src/app/labels.py") > 0.1  # still raised


def test_non_code_files_the_profile_scores_are_kept_too(hot_repo: Path) -> None:
    result = drift.detect(hot_repo)
    assert result is not None
    assert criticality(result.profile, "src/app/schema.sql") == 0.8  # main: 0.4


def test_a_kept_file_is_a_proposed_rule_naming_the_rule_that_would_lower_it(
    hot_repo: Path,
) -> None:
    result = drift.detect(hot_repo)
    assert result is not None
    rules = {r["path"]: r for r in result.profile["rules"]}
    kept = rules["src/app/ui.py"]
    assert (kept["score"], kept["was"], kept["status"]) == (0.9, 0.9, "proposed")
    assert "`src/app/**`" in kept["drift"]
    assert "status" not in rules["**/ui*"]  # the reviewed rule itself is untouched


def test_a_pin_level_with_the_new_rule_goes_ahead_of_it() -> None:
    live = {"version": 1, "default": 0.1, "rules": [{"path": "**/xy", "score": 0.9}]}
    files = ["src/ab/xy", "src/ab/zz"]  # "src/ab/xy" and "src/ab/**" are both 9 long
    proposal = drift._apply(live, [_hot_spot("src/ab/**", 0.1, 0.5)], "a" * 40, files)
    assert criticality(proposal, "src/ab/xy") == 0.9  # main: 0.5
    assert criticality(proposal, "src/ab/zz") == 0.5


def test_nothing_is_pinned_when_no_file_would_be_lowered() -> None:
    live = {"version": 1, "default": 0.1, "rules": [{"path": "src/ab/core/**", "score": 0.9}]}
    files = ["src/ab/core/x.py", "src/ab/y.py"]
    proposal = drift._apply(live, [_hot_spot("src/ab/**", 0.1, 0.5)], "a" * 40, files)
    assert [r["path"] for r in proposal["rules"]] == ["src/ab/core/**", "src/ab/**"]
    assert [criticality(proposal, f) for f in files] == [0.9, 0.5]
