"""scan-repo and propose-profile: a reviewed risk profile starts from evidence."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

from forge import cli, codeowners, globs, profiling

DAY = 86_400
START = 1_700_000_000


def _commit(repo: Path, day: int, message: str, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    stamp = f"@{START + day * DAY} +0000"
    env = {**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
    for args in (["add", "-A"], ["commit", "-q", "-m", message]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, env=env, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@e.com"],
                 ["config", "user.name", "t"]):  # fmt: skip
        subprocess.run(["git", "-C", str(repo), *args], check=True)
    _commit(repo, 0, "init", {
        "src/app/brakes.py": "def stop():\n    return 0\n",
        "src/app/ui.py": "import brakes\n",
        "src/app/labels.py": "TEXT = 1\n",
        "src/auth/tokens.py": "def check():\n    return True\n",
        "tests/test_brakes.py": "from app import brakes\n",
        ".github/CODEOWNERS": "/src/auth/ @security\n",
        "docs/guide.py": "x = 1\n",
    })  # fmt: skip
    for i in range(9):
        _commit(
            repo,
            10 + i,
            f"fix brake bug {i}",
            {"src/app/brakes.py": f"def stop():\n    return {i + 1}\n"},
        )
    _commit(repo, 300, "tidy labels", {"src/app/labels.py": "TEXT = 2\n"})
    return repo


def test_scan_measures_history_fan_in_tests_and_owners(repo: Path) -> None:
    scan = profiling.scan(repo)
    by = {f.path: f for f in scan.files}
    assert set(by) == {
        "src/app/brakes.py",
        "src/app/ui.py",
        "src/app/labels.py",
        "src/auth/tokens.py",
    }  # tests and docs are not code to profile
    assert (by["src/app/brakes.py"].bugfix, by["src/app/brakes.py"].commits) == (9, 10)
    assert by["src/app/brakes.py"].fan_in == 2  # ui.py and the test name it
    assert by["src/app/brakes.py"].tested and not by["src/app/ui.py"].tested
    assert by["src/auth/tokens.py"].owned and not by["src/app/ui.py"].owned
    assert [a.area for a in scan.areas] == ["src/app", "src/auth"]


def test_proposal_scores_areas_and_outliers_with_reasons(repo: Path) -> None:
    profile = profiling.propose(profiling.scan(repo))
    rules = {r["path"]: r for r in profile["rules"]}
    assert rules["src/app/**"]["score"] == 0.1
    assert rules["src/app/brakes.py"]["score"] >= 0.5  # 9 bug fixes and a sensitive name
    assert "9 bug-fix" in rules["src/app/brakes.py"]["reason"]
    assert rules["src/auth/**"]["score"] >= 0.3  # sensitive name, CODEOWNERS
    assert "CODEOWNERS" in rules["src/auth/**"]["reason"]
    assert all(r["status"] == "proposed" for r in profile["rules"])
    assert {r["confidence"] for r in profile["rules"]} <= {"low", "medium", "high"}


def test_the_proposal_is_reproducible_and_valid_for_risk(repo: Path) -> None:
    first = profiling.to_yaml(profiling.propose(profiling.scan(repo)))
    assert first == profiling.to_yaml(profiling.propose(profiling.scan(repo)))
    from forge.dimensions.risk import Risk

    data = yaml.safe_load(first)
    assert Risk()._criticality(data, "src/app/brakes.py", 0.2) >= 0.5
    assert Risk()._criticality(data, "src/app/labels.py", 0.2) == 0.1


def test_cli_writes_a_proposal_never_the_live_profile(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["propose-profile", "--repo", str(repo)]) == 0
    assert (repo / ".forge" / "risk-profile.proposed.yaml").is_file()
    assert cli.main(["propose-profile", "--repo", str(repo),
                     "--out", ".forge/risk-profile.yaml"]) == 2  # fmt: skip
    assert not (repo / ".forge" / "risk-profile.yaml").exists()
    assert cli.main(["scan-repo", "--repo", str(repo), "--top", "2"]) == 0
    assert "`src/app/brakes.py` | 9 |" in capsys.readouterr().out


def test_codeowners_globs() -> None:
    patterns = codeowners.globs("# x\n/src/auth/ @a\n*.sql @b\ndocs/api/ @c\n[Section]\nlonely\n")
    owned = [p for p in ["src/auth/x.py", "db/a.sql", "docs/api/a.md", "src/ui/b.py"]
             if globs.match_any(p, patterns)]  # fmt: skip
    assert owned == ["src/auth/x.py", "db/a.sql", "docs/api/a.md"]


def test_js_module_suffixes_and_coverage(repo: Path) -> None:
    names = ["src/sample/alpha.js", "src/sample/beta.mjs", "src/sample/gamma.cjs"]
    _commit(repo, 301, "add modules", dict.fromkeys(names, "export const value = 1;\n"))
    _commit(repo, 302, "fix bug", dict.fromkeys(names, "export const value = 2;\n"))
    _commit(
        repo,
        303,
        "add fixtures",
        {
            "src/sample/alpha.test.mjs": "alpha",
            "src/sample/gamma.spec.cjs": "gamma",
            "src/generated/copy.mjs": "copy",
        },
    )
    scan = profiling.scan(repo)
    selected = {f.path: f for f in scan.files}
    assert all(selected[n].commits == 2 and selected[n].bugfix == 1 for n in names)
    assert all(n in selected for n in names)
    assert not any("generated" in n or ".test." in n or ".spec." in n for n in selected)
    assert scan.eligible_files == len(scan.files) == 7
    limited = profiling.scan(repo, max_files=1)
    assert limited.eligible_files == 7 and len(limited.files) == 1
