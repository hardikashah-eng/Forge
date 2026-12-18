"""Onboarding agents: suites, qualification, the registry and the gate's check."""

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from forge import cli, qualify, registry, suite
from forge.registry import Identity, RegistryError

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "suites" / "example.v1"
AGENTS = Path(__file__).resolve().parent / "fixtures" / "agents"
LOOSE = qualify.Thresholds(require_isolation=False)


@pytest.fixture(scope="module", autouse=True)
def _this_python_first() -> Iterator[None]:
    """The example suite's checks run `python -m pytest`: make that this interpreter, which
    has pytest, even where the first `python` on PATH doesn't (as in the gate's test job)."""
    before = os.environ["PATH"]
    os.environ["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{before}"
    yield
    os.environ["PATH"] = before


def _agent(kind: str, version: str = "1") -> qualify.AgentSpec:
    return qualify.AgentSpec(name=f"{kind}-agent", version=version,
                             command=f"{sys.executable} {AGENTS / f'{kind}_agent.py'}")  # fmt: skip


@pytest.fixture(scope="module")
def good_report(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("good")
    qualify.qualify(_agent("good"), suite.load(EXAMPLE), out, thresholds=LOOSE)
    return out


@pytest.fixture(scope="module")
def bad_report(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("bad")
    qualify.qualify(_agent("bad"), suite.load(EXAMPLE), out, thresholds=LOOSE)
    return out


# ── suites ──────────────────────────────────────────────────────────────────────────


def test_example_suite_loads_with_a_stable_fingerprint() -> None:
    s = suite.load(EXAMPLE)
    assert [c.set for c in s.cases] == ["regression", "improvement", "noop"]
    assert s.fingerprint == suite.fingerprint(EXAMPLE)


def test_suite_needs_checks_and_its_hidden_files(tmp_path: Path) -> None:
    broken = tmp_path / "broken.v1"
    shutil.copytree(EXAMPLE, broken)
    (broken / "suite.yaml").write_text(
        (broken / "suite.yaml").read_text().replace("name: example", "name: broken")
    )
    (broken / "hidden" / "test_hidden_mean.py").unlink()
    with pytest.raises(suite.SuiteError, match="missing"):
        suite.load(broken)


def test_checkout_hides_later_history(tmp_path: Path) -> None:
    s = suite.load(EXAMPLE)
    dest = tmp_path / "repo"
    qualify.checkout(s, s.cases[0], dest)
    log = subprocess.run(["git", "-C", str(dest), "log", "--all", "--oneline"],
                         capture_output=True, text=True, check=True).stdout  # fmt: skip
    assert len(log.splitlines()) == 1
    remotes = subprocess.run(["git", "-C", str(dest), "remote"], capture_output=True, text=True)
    assert remotes.stdout.strip() == ""


# ── qualification ───────────────────────────────────────────────────────────────────


def test_a_careful_agent_qualifies(good_report: Path) -> None:
    report = qualify.load_report(good_report / "report.json")
    assert report.qualified, report.reasons
    assert {k: (v.passed, v.total) for k, v in report.sets.items()} == {
        "regression": (1, 1),
        "improvement": (1, 1),
        "noop": (1, 1),
    }
    assert (good_report / "patches" / "calc-median.patch").is_file()
    assert report.cases[0].effort.reported == {"turns": 1}  # the agent's own numbers, kept apart


def test_a_careless_agent_fails_on_the_known_regression_and_the_noop(bad_report: Path) -> None:
    report = qualify.load_report(bad_report / "report.json")
    assert not report.qualified
    results = {c.id: c for c in report.cases}
    regression = results["calc-single-pass-mean"]
    assert not regression.passed
    assert regression.check_exit != 0  # the hidden test caught what the scorecard passed
    assert regression.gate == "pass"
    assert "a no-op must leave alone" in results["calc-add-already-correct"].reasons[0]
    assert "regression: 0/1 passed, 100% required" in report.reasons


def test_without_the_sandbox_user_the_report_cannot_qualify(good_report: Path) -> None:
    report = qualify.load_report(good_report / "report.json")
    ok, reasons = qualify.verdict(report.sets, report.isolation, qualify.Thresholds())
    assert not ok
    assert "sandbox user" in reasons[0]


def test_tokens_are_measured_and_caps_hold(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.test_meter import _upstream

    monkeypatch.setenv("FORGE_TEST_MODEL_CALL", "1")
    s = suite.load(EXAMPLE)
    with _upstream() as up:
        report = qualify.qualify(_agent("good"), s, tmp_path / "out", thresholds=LOOSE,
                                 pass_env=["FORGE_TEST_MODEL_CALL"], only=["calc-median"],
                                 upstreams={"anthropic": up})  # fmt: skip
    effort = report.cases[0].effort
    assert effort.tokens["claude-test"].output == 7
    assert effort.source == "measured"
    capped = s.model_copy(update={"limits": s.limits.model_copy(update={"requests": 0})})
    with _upstream() as up:
        report = qualify.qualify(_agent("good"), capped, tmp_path / "capped", thresholds=LOOSE,
                                 pass_env=["FORGE_TEST_MODEL_CALL"], only=["calc-median"],
                                 upstreams={"anthropic": up})  # fmt: skip
    assert not report.cases[0].passed
    assert "cap" in report.cases[0].reasons[0] or "cap" in " ".join(report.cases[0].reasons)


def test_report_tampering_is_detected(good_report: Path, tmp_path: Path) -> None:
    copy = tmp_path / "report.json"
    data = json.loads((good_report / "report.json").read_text())
    data["qualified"] = not data["qualified"]
    copy.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="fingerprint"):
        qualify.load_report(copy)


# ── the registry ────────────────────────────────────────────────────────────────────


def _git(repo: Path, *args: str) -> str:
    command = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args]
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout.strip()


def _registry(tmp_path: Path, isolation: bool = False) -> Path:
    root = tmp_path / "registry"
    registry.init(root, "demo")
    config = (root / "registry.yaml").read_text()
    if not isolation:
        config = config.replace("require_isolation: true", "require_isolation: false")
    (root / "registry.yaml").write_text(config)
    _git(tmp_path, "init", "-q", str(root))
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _identity(version: str = "1") -> Identity:
    return Identity(version=version, owner="platform", logins=["good-agent[bot]"])


def test_onboarding_end_to_end(tmp_path: Path, good_report: Path) -> None:
    root = _registry(tmp_path)
    registry.register(root, "good-agent", _identity(), by="tester")
    with pytest.raises(RegistryError, match="already registered"):
        registry.register(root, "good-agent", _identity(), by="tester")
    registry.onboard(root, good_report, by="tester", tier="standard", risk_budget=40)
    current = registry.status(root, "good-agent")
    assert current is not None and current.status == "onboarded"
    assert current.tier == "standard" and current.expires is not None
    assert current.qualification is not None and current.qualification.rates["regression"] == "1/1"
    assert registry.verify(root) == []

    assert registry.check(root, "good-agent[bot]").allowed
    assert not registry.check(root, "good-agent[bot]", version="2").allowed
    assert not registry.check(root, "good-agent[bot]", today="2099-01-01").allowed
    stranger = registry.check(root, "someone-elses-bot")
    assert (stranger.allowed, stranger.gate) == (False, "block")

    registry.change_status(root, "good-agent", "suspend", "regressions above policy", by="tester")
    assert not registry.check(root, "good-agent[bot]").allowed
    assert [e.kind for e in registry.entries(root, "good-agent")] == [
        "register",
        "qualify",
        "suspend",
    ]


def test_a_failing_report_is_refused_unless_recorded_as_a_rejection(
    tmp_path: Path, bad_report: Path
) -> None:
    root = _registry(tmp_path)
    identity = Identity(version="1", owner="platform", logins=["bad-agent[bot]"])
    registry.register(root, "bad-agent", identity, by="tester")
    with pytest.raises(RegistryError, match="doesn't qualify"):
        registry.onboard(root, bad_report, by="tester")
    registry.onboard(root, bad_report, by="tester", record_rejection=True)
    current = registry.status(root, "bad-agent")
    assert current is not None and current.status == "rejected"
    assert not registry.check(root, "bad-agent[bot]").allowed


def test_registry_thresholds_apply_even_if_the_run_was_looser(
    tmp_path: Path, good_report: Path
) -> None:
    root = _registry(tmp_path, isolation=True)  # this registry requires the sandbox user
    registry.register(root, "good-agent", _identity(), by="tester")
    with pytest.raises(RegistryError, match="sandbox user"):
        registry.onboard(root, good_report, by="tester")


def test_merged_entries_are_append_only(tmp_path: Path, good_report: Path) -> None:
    root = _registry(tmp_path)
    registry.register(root, "good-agent", _identity(), by="tester")
    registry.onboard(root, good_report, by="tester")
    registry.record(root, "good-agent", {"repository": "o/r", "pr": 1, "gate": "pass"})
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "onboard")
    base = _git(root, "rev-parse", "HEAD")

    registry.record(root, "good-agent", {"repository": "o/r", "pr": 2, "gate": "review"})
    _git(root, "commit", "-qam", "track")
    assert registry.verify(root, base) == []  # the track record may grow

    entry = root / "agents" / "good-agent" / "0002-qualify.yaml"
    entry.write_text(entry.read_text().replace("reason: qualified", "reason: approved by me"))
    _git(root, "commit", "-qam", "tamper")
    problems = registry.verify(root, base)
    assert any("0002-qualify.yaml was modified" in p for p in problems)


def test_cli_flow_and_compare(tmp_path: Path, good_report: Path, bad_report: Path,
                              capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    root = _registry(tmp_path)
    assert (
        cli.main(
            [
                "agent",
                "register",
                "--registry",
                str(root),
                "--name",
                "good-agent",
                "--version",
                "1",
                "--owner",
                "platform",
                "--login",
                "good-agent[bot]",
            ]
        )
        == 0
    )
    assert (
        cli.main(
            [
                "agent",
                "register",
                "--registry",
                str(root),
                "--name",
                "bad-agent",
                "--version",
                "1",
                "--owner",
                "platform",
                "--login",
                "bad-agent[bot]",
            ]
        )
        == 0
    )
    assert (
        cli.main(["agent", "onboard", "--registry", str(root), "--report", str(good_report)]) == 0
    )
    assert (
        cli.main(["agent", "onboard", "--registry", str(root), "--report", str(bad_report)]) == 2
    )  # refused: it doesn't qualify
    assert cli.main(["agent", "check", "--registry", str(root), "--login",
                     "good-agent[bot]"]) == 0  # fmt: skip
    capsys.readouterr()
    assert cli.main(["agent", "compare", "--registry", str(root), "good-agent", "bad-agent"]) == 0
    table = capsys.readouterr().out
    assert "| Regression | 1/1 | — |" in table
    assert "| Status | onboarded | registered |" in table


def test_the_gate_raises_for_an_agent_that_is_not_onboarded(tmp_path: Path) -> None:
    from forge.cli import _agent_gate

    check = tmp_path / "agent.json"
    check.write_text(json.dumps({"allowed": False, "gate": "block", "message": "x is suspended"}))
    gate, note = _agent_gate(check, "pass")
    assert gate == "block" and "x is suspended" in note
    check.write_text(json.dumps({"allowed": True, "gate": "pass", "message": "x is onboarded"}))
    assert _agent_gate(check, "review")[0] == "review"
    assert _agent_gate(None, "pass") == ("pass", "")
