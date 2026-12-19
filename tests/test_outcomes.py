"""The outcome ledger and the backtest, on a small synthetic history."""

import os
import subprocess
from pathlib import Path

import pytest

from forge import backtest, cli, outcomes
from forge.backtest import Row

DAY = 86_400
START = 1_700_000_000

APP = "def parse(text):\n    return text.split(',')\n\n\ndef cache(key):\n    return key\n"
BUGGY = "def parse(text):\n    return text.split(';')[1]\n\n\ndef cache(key):\n    return key\n"
FAST = (
    "def parse(text):\n    return text.split(';')[1]\n\n\ndef cache(key):\n    return hash(key)\n"
)
FIXED = "def parse(text):\n    return text.split(';')[-1]\n\n\ndef cache(key):\n    return key\n"


def _git(repo: Path, *args: str, day: int = 0) -> str:
    stamp = f"@{START + day * DAY} +0000"
    env = {**os.environ, "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, env=env).stdout.strip()  # fmt: skip


def _commit(repo: Path, day: int, message: str, files: dict[str, str]) -> str:
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A", day=day)
    _git(repo, "commit", "-q", "--allow-empty", "-m", message, day=day)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def history(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    s: dict[str, str] = {}
    s["init"] = _commit(repo, 0, "Initial (#1)", {"src/app.py": APP})
    s["parser"] = _commit(repo, 10, "Change the parser separator (#2)", {"src/app.py": BUGGY})
    s["docs"] = _commit(repo, 20, "Tidy docs (#3)", {"README.md": "docs\n"})
    s["cache"] = _commit(repo, 30, "Speed up cache (#4)", {"src/app.py": FAST})
    message = f'Revert "Speed up cache" (#5)\n\nThis reverts commit {s["cache"]}.'
    s["revert"] = _commit(repo, 40, message, {"src/app.py": BUGGY})
    s["fix"] = _commit(repo, 50, "Fix parser crash on one field (#6)", {"src/app.py": FIXED})
    s["note"] = _commit(repo, 60, "Add a test, regressed in #2 (#7)", {"tests/t.py": "x = 1\n"})
    # A merge-commit PR, later reverted by title.
    _git(repo, "checkout", "-q", "-b", "feature", day=70)
    _commit(repo, 70, "wip", {"src/extra.py": "def extra():\n    return 1\n"})
    _git(repo, "checkout", "-q", "main", day=71)
    _git(repo, "merge", "-q", "--no-ff", "feature", "-m",
         "Merge pull request #8 from me/feature\n\nAdd extra helper", day=71)  # fmt: skip
    s["merge"] = _git(repo, "rev-parse", "HEAD")
    s["unmerge"] = _commit(repo, 80, 'Revert "Add extra helper" (#9)', {"src/extra.py": ""})
    s["late"] = _commit(repo, 400, "Later change (#10)", {"src/late.py": "y = 2\n"})
    return repo, s


def _by_sha(ledger: list[outcomes.Outcome]) -> dict[str, outcomes.Outcome]:
    return {o.sha: o for o in ledger}


def test_reverts_causes_and_szz(history: tuple[Path, dict[str, str]]) -> None:
    repo, s = history
    ledger = _by_sha(outcomes.label(repo))

    cache = ledger[s["cache"]]
    assert [(lab.level, lab.by) for lab in cache.labels] == [("L1", s["revert"][:12])]
    assert cache.labels[0].days == 10
    assert cache.positive

    parser = ledger[s["parser"]]
    levels = {(lab.level, lab.by) for lab in parser.labels}
    assert ("L2", s["note"][:12]) in levels
    assert ("L3", s["fix"][:12]) in levels
    assert parser.pr == "#2"

    merged = ledger[s["merge"]]
    assert merged.pr == "#8" and merged.title == "Add extra helper"
    assert [lab.level for lab in merged.labels] == ["L1"]

    assert not ledger[s["docs"]].labels
    assert not ledger[s["init"]].positive


def test_censoring_and_windows(history: tuple[Path, dict[str, str]]) -> None:
    repo, s = history
    ledger = _by_sha(outcomes.label(repo, window_days=180))
    assert ledger[s["late"]].censored
    assert not ledger[s["parser"]].censored
    short = _by_sha(outcomes.label(repo, window_days=5, szz=False))
    assert not short[s["cache"]].labels  # reverted after 10 days, outside a 5-day window


def test_ledger_is_deterministic(history: tuple[Path, dict[str, str]]) -> None:
    repo, _ = history
    first = [o.model_dump() for o in outcomes.label(repo)]
    assert first == [o.model_dump() for o in outcomes.label(repo)]


def _row(sha: str, gate: str, lines: int, churn: int, risk: int, positive: bool) -> Row:
    return Row(sha=sha, pr="", title="", lines_changed=lines, files_changed=1, churn=churn,
               gate=gate, fingerprint="f", risk_by_dimension={"risk": risk},
               positive=positive, positive_any=positive)  # fmt: skip


def test_metrics() -> None:
    rows = [
        _row("a", "review", 10, 1, 60, True),
        _row("b", "pass", 500, 9, 5, True),
        _row("c", "pass", 400, 1, 10, False),
        _row("d", "block", 5, 1, 90, False),
        _row("e", "pass", 20, 2, 3, False),
    ]
    m = backtest.metrics(rows)
    assert (m.positives, m.flagged, m.caught) == (2, 2, 1)
    assert m.catch_rate == 0.5 and m.review_load == 0.4 and m.precision == 0.5
    assert m.size_catch_rate == 0.5  # the 2 largest: b (positive) and c
    assert m.churn_catch_rate == 0.5  # the 2 most churned: b and e
    assert m.lift_over_size == 0.0
    # risk: positives 60, 5 vs negatives 10, 90, 3 -> wins 2 + 1 = 3 of 6
    assert m.auc["risk"] == 0.5
    assert backtest.auc([1, 2], [False, True]) == 1.0
    assert backtest.auc([1, 1], [False, True]) == 0.5
    assert backtest.auc([1], [True]) is None
    rows[2] = rows[2].model_copy(update={"positive_any": True})  # an SZZ-only label
    with_szz = backtest.metrics(rows, any_label=True)
    assert with_szz.positives == 3
    # risk: positives 60, 5, 10 vs negatives 90, 3 -> wins 1 + 1 + 1 = 3 of 6
    assert with_szz.auc["risk"] == 0.5
    assert with_szz.auc["size (lines changed)"] == backtest.auc(
        [r.lines_changed for r in rows], [r.positive_any for r in rows]
    )
    assert backtest.metrics(rows).positives == 2


def test_backtest_end_to_end(history: tuple[Path, dict[str, str]], tmp_path: Path) -> None:
    repo, s = history
    out = tmp_path / "out"
    code = cli.main(["backtest", str(repo), "--count", "20", "--only", "risk", "--out", str(out)])
    assert code == 0
    rows = [Row.model_validate_json(line)
            for line in (out / "backtest.jsonl").read_text().splitlines()]  # fmt: skip
    shas = {r.sha for r in rows}
    assert s["cache"][:12] in shas and s["parser"][:12] in shas
    assert s["docs"][:12] not in shas  # no code changed
    assert s["late"][:12] not in shas  # outcome not known yet
    by_sha = {r.sha: r for r in rows}
    assert "risk" in by_sha[s["parser"][:12]].risk_by_dimension
    assert by_sha[s["cache"][:12]].positive
    assert "Catch rate" in (out / "backtest.md").read_text()
