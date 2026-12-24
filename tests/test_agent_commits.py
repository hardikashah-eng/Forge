"""Agent commits: which commits in a PR an agent made, and what each did to Compliance."""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from forge import agent_commits, cli, registry, scorecard
from forge.commands import agent_commits as command
from forge.dimensions import DimensionResult, Item
from forge.registry import Identity
from tests.test_compliance import _repo

COPILOT = "copilot-swe-agent[bot] <198982749+Copilot@users.noreply.github.com>"
PERSON = "Pat Lee <pat@example.com>"
CLAUDE = "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"


def _commit(repo: Path, files: dict[str, str], message: str, author: str = PERSON) -> str:
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "--author", author, "-m", message],
                   check=True)  # fmt: skip
    out = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                         check=True, capture_output=True, text=True)  # fmt: skip
    return out.stdout.strip()


def _trace(path: str) -> str:
    return json.dumps({
        "version": "0.1", "id": "00000000-0000-0000-0000-000000000002",
        "timestamp": "2026-12-21T00:00:00Z", "tool": {"name": "claude-code"},
        "files": [{"path": path, "conversations": [{
            "contributor": {"type": "ai", "model_id": "anthropic/claude-opus-5-5"},
            "ranges": [{"start_line": 1, "end_line": 2}]}]}],
    })  # fmt: skip


@pytest.fixture
def pr(tmp_path: Path) -> tuple[Path, str, dict[str, str]]:
    """A person's PR with commits from Copilot, Claude as co-author, Dependabot, a declared
    agent, an agent-recorded commit and a plain one."""
    repo = _repo(tmp_path)
    base = _commit(repo, {"app.py": "a = 1\n"}, "base")
    shas = {
        "plain": _commit(repo, {"app.py": "a = 1\nb = 2\n"}, "a person's change"),
        "copilot": _commit(repo, {"fix.py": "c = 3\n"}, "Fix review comments", COPILOT),
        "claude": _commit(repo, {"d.py": "d = 4\n"}, f"Add d\n\n{CLAUDE}"),
        "bot": _commit(repo, {"req.txt": "x==2\n"}, "Bump x",
                       "dependabot[bot] <49699333+dependabot[bot]@users.noreply.github.com>"),
        "declared": _commit(repo, {"e.py": "e = 5\n"}, "Add e\n\nForge-Agent: acme-coder"),
        "recorded": _commit(repo, {"f.py": "f = 1\ng = 2\n"}, "Add f"),
    }  # fmt: skip
    subprocess.run(["git", "-C", str(repo), "notes", "--ref", "refs/notes/agent-trace", "add",
                    "-m", _trace("f.py"), shas["recorded"]], check=True)  # fmt: skip
    return repo, base, shas


def test_each_commit_gets_a_kind_and_its_evidence(pr: tuple[Path, str, dict[str, str]]) -> None:
    repo, base, shas = pr
    report = agent_commits.classify(repo, base)
    by = {c.sha: c for c in report.commits}
    assert [c.sha for c in report.commits] == list(shas.values())  # oldest first
    assert by[shas["plain"]].kind == "unknown" and by[shas["plain"]].agents == []
    copilot = by[shas["copilot"]]
    assert copilot.kind == "agent" and copilot.agents == ["GitHub Copilot"]
    assert copilot.logins == ["copilot-swe-agent[bot]", "Copilot"]
    assert [s.source for s in copilot.signals] == ["author"]
    claude = by[shas["claude"]]
    assert claude.kind == "mixed" and claude.agents == ["Claude"]
    assert claude.signals[0].source == "co-author"
    assert by[shas["bot"]].kind == "bot"
    declared = by[shas["declared"]]
    assert declared.kind == "agent" and declared.agents == ["acme-coder"]
    recorded = by[shas["recorded"]]
    assert recorded.kind == "mixed"
    assert recorded.agents == ["claude-code / anthropic/claude-opus-5-5"]
    assert recorded.signals[0].detail == "lines in f.py"
    assert report.counts() == {"agent": 2, "mixed": 2, "bot": 1, "unknown": 1}


def test_same_commits_give_the_same_report(pr: tuple[Path, str, dict[str, str]]) -> None:
    repo, base, _ = pr
    runs = [agent_commits.classify(repo, base).model_dump_json() for _ in range(3)]
    assert runs[0] == runs[1] == runs[2]


def test_patterns_treat_brackets_literally() -> None:
    copilot = agent_commits.KNOWN_AGENTS[0]
    assert copilot.matches("copilot-swe-agent[bot]", "")
    assert not copilot.matches("copilot-swe-agentb", "")
    assert agent_commits.KNOWN_AGENTS[-1].matches("Pat Lee (aider)", "pat@example.com")
    assert not any(i.matches("Pat Lee", "pat@example.com") for i in agent_commits.KNOWN_AGENTS)


def test_repo_identities_come_from_the_target_branch(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    ids = "agents:\n  - agent: build-bot\n    emails: ['build-*@corp.example']\n"
    base = _commit(repo, {".forge/agent-identities.yaml": ids}, "base")
    head = _commit(repo, {".forge/agent-identities.yaml": "agents: []\n", "x.py": "x = 1\n"},
                   "drop the table", "Build Agent <build-7@corp.example>")  # fmt: skip
    extra = command.identities(repo, base, None)
    assert [i.agent for i in extra] == ["build-bot"]
    report = agent_commits.classify(repo, base, head, identities=extra)
    assert report.commits[0].kind == "agent" and report.commits[0].agents == ["build-bot"]
    assert command.identities(repo, head, None) == ()  # the PR's own copy isn't used


@pytest.mark.parametrize("text", ["agents: 3\n", "agents:\n  - names: [x]\n",
                                  "agents:\n  - agent: a\n", "agents: [\n"])  # fmt: skip
def test_bad_identity_files_are_refused(text: str) -> None:
    with pytest.raises(ValueError):
        agent_commits.parse_identities(text, "ids.yaml")


def test_registry_says_whether_the_agent_account_is_onboarded(
    pr: tuple[Path, str, dict[str, str]], tmp_path: Path
) -> None:
    repo, base, shas = pr
    root = tmp_path / "registry"
    registry.init(root, "demo")
    registry.register(root, "copilot", Identity(version="1", owner="platform",
                      logins=["copilot-swe-agent[bot]"]), by="tester")  # fmt: skip
    report = agent_commits.classify(repo, base, registry_root=root)
    note = next(c for c in report.commits if c.sha == shas["copilot"]).registry
    assert note is not None and note.agent == "copilot" and not note.allowed
    assert any("no account to look up" in p for p in report.problems)  # the declared agent
    assert "(not onboarded)" in agent_commits.markdown(report)


def _fake_cards(monkeypatch: pytest.MonkeyPatch, findings: dict[str, list[str]]) -> list[str]:
    """scorecard.score returning Compliance with the given findings per head; logs heads."""
    calls: list[str] = []

    class Card:
        def __init__(self, items: list[str]) -> None:
            self.result = DimensionResult(
                id="compliance", title="Compliance", direction="lower_is_better",
                score=10 * len(items), gate="review" if items else "pass",
                items=[Item(signal="python.defect", path="m.py", message=m) for m in items],
            )  # fmt: skip

        def dimension(self, _: str) -> DimensionResult:
            return self.result

    def score(repo: Path, base: str, head: str, **kwargs: Any) -> Card:
        assert kwargs["only"] == ["compliance"] and kwargs["use_merge_base"] is False
        calls.append(head)
        return Card(findings.get(head, []))

    monkeypatch.setattr(scorecard, "score", score)
    return calls


def test_rescore_lists_the_findings_each_agent_commit_added(
    pr: tuple[Path, str, dict[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, shas = pr
    unused, broken = "F401 unused import", "E999 broken"
    calls = _fake_cards(monkeypatch, {shas["copilot"]: [unused], shas["claude"]: [unused],
                                      shas["bot"]: [unused], shas["declared"]: [unused, broken],
                                      shas["recorded"]: [unused, broken]})  # fmt: skip
    report = agent_commits.rescore(repo, agent_commits.classify(repo, base), base)
    by = {r.commit: r for r in report.rescores}
    assert set(by) == {shas[k] for k in ("copilot", "claude", "declared", "recorded")}
    copilot = by[shas["copilot"]]
    assert copilot.status == "scored" and copilot.worse
    assert (copilot.before_gate, copilot.after_gate) == ("pass", "review")
    assert copilot.new_findings == ["m.py: F401 unused import"]
    assert by[shas["claude"]].new_findings == [] and not by[shas["claude"]].worse
    assert by[shas["declared"]].new_findings == ["m.py: E999 broken"]
    assert len(calls) == len(set(calls))  # each revision scored once
    text = agent_commits.markdown(report)
    assert "Compliance after each agent commit" in text and "PASS 0 → REVIEW 10 ⚠️" in text


def test_rescore_stops_at_its_limit_and_says_so(
    pr: tuple[Path, str, dict[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base, shas = pr
    calls = _fake_cards(monkeypatch, {})
    report = agent_commits.rescore(repo, agent_commits.classify(repo, base), base, max_scores=2)
    assert len(calls) == 2
    statuses = [(r.status, r.reason) for r in report.rescores]
    assert statuses[0] == ("scored", "")
    assert all(s == "skipped" and "limit of 2" in why for s, why in statuses[1:])
    assert "not re-scored: over the limit of 2" in agent_commits.markdown(report)


def test_a_first_commit_by_an_agent_is_compared_with_the_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"a.py": "a = 1\n"}, "base")
    head = _commit(repo, {"b.py": "b = 1\n"}, "agent", COPILOT)
    calls = _fake_cards(monkeypatch, {head: ["F401 unused import"]})
    report = agent_commits.rescore(repo, agent_commits.classify(repo, base, head), base)
    (only,) = report.rescores
    assert calls == [head] and only.before_score is None and only.worse


@pytest.mark.skipif(shutil.which("ruff") is None, reason="ruff not installed")
def test_rescore_with_real_compliance(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"src/pkg/__init__.py": "", "src/pkg/m.py": "A = 1\n"}, "base")
    _commit(repo, {"src/pkg/m.py": "A = 1\nB = 2\n"}, "a person's change")
    risky = "A = 1\nB = 2\n\n\ndef run(text: str) -> object:\n    return eval(text)\n"
    head = _commit(repo, {"src/pkg/m.py": risky}, "agent", COPILOT)
    report = agent_commits.rescore(repo, agent_commits.classify(repo, base, head), base)
    (entry,) = report.rescores
    assert entry.status == "scored"
    if entry.incomplete:  # tools other than the pinned versions: nothing to compare
        pytest.skip(f"compliance evidence incomplete here: {entry.incomplete}")
    assert any("S307" in f for f in entry.new_findings), entry


def test_cli_command_and_scorecard_section(
    pr: tuple[Path, str, dict[str, str]], capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, shas = pr
    assert cli.main(["agent-commits", "--repo", str(repo), "--base", base, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [c["kind"] for c in data["commits"]] == [
        "unknown", "agent", "mixed", "bot", "agent", "mixed"]  # fmt: skip
    assert cli.main(["agent-commits", "--repo", str(repo), "--base", base]) == 0
    assert "Agent commits (not scored): 6 commits" in capsys.readouterr().out
    args = ["score", "--repo", str(repo), "--base", base, "--only", "security", "--json"]
    assert cli.main(args) == 0
    plain = json.loads(capsys.readouterr().out)
    assert cli.main([*args[:-1], "--agent-commits"]) == 0
    assert "Agent commits (not scored)" in capsys.readouterr().out
    assert cli.main([*args, "--agent-commits"]) == 0
    assert json.loads(capsys.readouterr().out)["fingerprint"] == plain["fingerprint"]


def test_cli_reports_a_bad_identity_file(
    pr: tuple[Path, str, dict[str, str]], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo, base, _ = pr
    bad = tmp_path / "ids.yaml"
    bad.write_text("agents: 3\n", encoding="utf-8")
    args = ["agent-commits", "--repo", str(repo), "--base", base, "--agent-identities", str(bad)]
    assert cli.main(args) == 2
    assert "expected a list" in capsys.readouterr().err
