"""Fixed-forward (FF) and broke-main (L4) outcome labels, and CI history."""

import json
from pathlib import Path

import pytest

from forge import ci_history, cli, github, outcomes
from tests.test_outcomes import _commit, _git

V1 = "def area(w, h):\n    return w * h\n"
V2 = "def area(w, h):\n    return w + h\n"  # a bug
V3 = "def area(w, h):\n    return w * h  # fixed\n"


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@e.com"],
                 ["config", "user.name", "t"]):  # fmt: skip
        _git(repo, *args)
    s = {"init": _commit(repo, 0, "Initial (#1)", {"geo.py": V1, "ui.py": "x = 1\n"})}
    s["bug"] = _commit(repo, 10, "Faster area (#2)", {"geo.py": V2})
    s["other"] = _commit(repo, 11, "Tweak ui (#3)", {"ui.py": "x = 2\n"})
    s["fix"] = _commit(repo, 12, "Fix area for squares (#4)", {"geo.py": V3})
    s["late"] = _commit(repo, 40, "Rename ui value (#5)", {"ui.py": "y = 2\n"})
    s["late_fix"] = _commit(repo, 60, "Fix ui crash (#6)", {"ui.py": "y = 3\n"})
    return repo, s


def _labels(ledger: list[outcomes.Outcome], sha: str) -> set[tuple[str, str]]:
    return {(lab.level, lab.by) for o in ledger if o.sha == sha for lab in o.labels}


def test_a_fix_within_days_marks_the_pr_fixed_forward(repo: tuple[Path, dict[str, str]]) -> None:
    path, s = repo
    ledger = outcomes.label(path, window_days=1, szz=False)
    assert ("FF", s["fix"][:12]) in _labels(ledger, s["bug"])
    # 20 days apart: SZZ territory, not fixed forward.
    assert not {lvl for lvl, _ in _labels(ledger, s["late"])} & {"FF"}
    with_szz = outcomes.label(path, window_days=1)
    assert ("L3", s["late_fix"][:12]) in _labels(with_szz, s["late"])
    assert not outcomes.label(path, window_days=1, szz=False, fixed_forward_days=0)[1].labels


def test_fixed_forward_is_not_a_headline_positive(repo: tuple[Path, dict[str, str]]) -> None:
    path, s = repo
    bug = next(o for o in outcomes.label(path, window_days=1, szz=False) if o.sha == s["bug"])
    assert bug.positive_any and not bug.positive
    assert {lab.confidence for lab in bug.labels} == {"medium"}


def test_red_after_green_and_a_fix_on_the_same_files_is_broke_main(
    repo: tuple[Path, dict[str, str]],
) -> None:
    path, s = repo
    ci = {s["init"]: "success", s["bug"]: "failure", s["other"]: "failure", s["fix"]: "success"}
    ledger = outcomes.label(path, window_days=1, szz=False, fixed_forward_days=0, ci=ci)
    assert _labels(ledger, s["bug"]) == {("L4", s["fix"][:12])}
    assert not _labels(ledger, s["other"])  # already red before it: not its breakage
    flaky = {s["init"]: "success", s["other"]: "failure", s["fix"]: "success"}
    ledger = outcomes.label(path, window_days=1, szz=False, fixed_forward_days=0, ci=flaky)
    assert not any(o.labels for o in ledger)  # the next green PR didn't touch ui.py


def test_runs_reduce_to_one_result_per_commit() -> None:
    runs = [
        {"head_sha": "a", "name": "CI", "conclusion": "success"},
        {"head_sha": "a", "name": "Docs", "conclusion": "failure"},
        {"head_sha": "b", "name": "CI", "conclusion": "cancelled"},
        {"head_sha": "c", "name": "CI", "conclusion": "timed_out"},
    ]
    assert ci_history.reduce_runs(runs) == {"a": "failure", "c": "failure"}
    assert ci_history.reduce_runs(runs, workflow="CI") == {"a": "success", "c": "failure"}


def test_fetch_pages_until_a_short_page(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake(token: str, method: str, url: str) -> dict[str, object]:
        calls.append(url)
        size = 100 if url.endswith("page=1") else 3
        return {"workflow_runs": [{"head_sha": f"{len(calls)}-{i}", "conclusion": "success"}
                                  for i in range(size)]}  # fmt: skip

    monkeypatch.setattr(github, "_request", fake)
    assert len(ci_history.fetch_github("t", "o/r")) == 103
    assert len(calls) == 2 and "event=push" in calls[0] and "branch=main" in calls[0]


def test_cli_reads_ci_history_into_outcomes(
    repo: tuple[Path, dict[str, str]], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path, s = repo
    hist = tmp_path / "ci.jsonl"
    ci_history.save({s["init"]: "success", s["bug"]: "failure", s["fix"]: "success"}, hist)
    assert ci_history.load(hist)[s["bug"]] == "failure"
    args = ["outcomes", str(path), "--window-days", "1", "--no-szz", "--positives",
            "--ci-history", str(hist), "--fixed-forward-days", "0"]  # fmt: skip
    assert cli.main(args) == 0
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(r["sha"], r["labels"][0]["level"]) for r in rows] == [(s["bug"], "L4")]
    monkey_env = {"GITHUB_TOKEN": "", "FORGE_GITHUB_TOKEN": ""}
    with pytest.MonkeyPatch.context() as mp:
        for key, value in monkey_env.items():
            mp.setenv(key, value)
        assert cli.main(["ci-history", "o/r", "--out", str(tmp_path / "x.jsonl")]) == 2
