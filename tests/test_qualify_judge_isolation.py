"""Qualification's hidden checks run in the hardened sandbox, with a home of their own.

The agent runs first, with the host's network (it needs its model provider) and in its own
home. Before this change the hidden check that judges its work ran the same way: the agent's
code could reach the network while being judged, and whatever the agent left in its home
(a ``usercustomize.py``, a pip or git config, here a marker file) was there for the check.
"""

import hashlib
import json
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from forge import netiso, qualify
from forge.suite import Case, HiddenFile, Suite
from forge.testrun import Sandbox

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "PATH": "/usr/bin:/bin",
}
LOOSE = qualify.Thresholds(require_isolation=False)
# The agent edits the code and leaves a file in its home for whoever runs next.
AGENT = 'printf "\\nVALUE = 2\\n" >> app.py && mkdir -p "$HOME" && echo planted > "$HOME/planted"'
PLANTED = 3  # the check's exit when it sees the agent's home
REACHED = 4  # the check's exit when it reached the host's listener


def _isolation_available() -> None:
    if netiso.probe(None) is None:
        pytest.skip("no network namespace can be made here (unshare and bwrap refused)")


@pytest.fixture
def listener() -> Iterator[int]:
    """A listener on the host's loopback: reachable only with the host's network."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(4)
    yield server.getsockname()[1]
    server.close()


@pytest.fixture
def no_unshare(monkeypatch: pytest.MonkeyPatch) -> None:
    """A host with neither unshare nor bwrap."""
    real = shutil.which
    monkeypatch.setattr(shutil, "which", lambda n: None if n in ("unshare", "bwrap") else real(n))
    monkeypatch.setattr(netiso, "_PROBED", {})


def _suite(tmp_path: Path, port: int) -> Suite:
    """One improvement case whose hidden check reports what it could see."""
    root = tmp_path / "suite"
    repo = root / "repo"
    repo.mkdir(parents=True)
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "base"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, env=GIT_ENV)
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()  # fmt: skip
    probe = (
        "import socket, sys\n"
        "s = socket.socket()\n"
        "s.settimeout(2)\n"
        "try:\n"
        f"    s.connect(('127.0.0.1', {port}))\n"
        "except OSError:\n"
        "    sys.exit(0)\n"
        f"sys.exit({REACHED})\n"
    )
    (root / "hidden").mkdir()
    (root / "hidden" / "probe.py").write_text(probe, encoding="utf-8")
    check = (f'test ! -e "$HOME/planted" || exit {PLANTED}; '
             f"{sys.executable} -I checks/probe.py")  # fmt: skip
    case = Case(id="c", set="improvement", repo="repo", base=base, task="set VALUE to 2",
                hidden=[HiddenFile(source="hidden/probe.py", target="checks/probe.py")],
                check=check, footprint=["app.py"])  # fmt: skip
    return Suite(name="iso", version=1, cases=[case], path=root, fingerprint="f" * 64)


def _agent() -> qualify.AgentSpec:
    return qualify.AgentSpec(name="planter", version="1", command=AGENT)


def _run_case(tmp_path: Path, suite: Suite, judge: Sandbox | None) -> qualify.CaseResult:
    work = tmp_path / "work"
    work.mkdir()
    return qualify.run_case(suite, suite.cases[0], _agent(), Sandbox(None, timeout=60), work,
                            tmp_path / "out", None, LOOSE, [], None, judge)  # fmt: skip


# ── fixed: these failed on main ─────────────────────────────────────────────────────


def test_the_hidden_check_cant_reach_the_hosts_network(tmp_path: Path, listener: int) -> None:
    _isolation_available()
    report = qualify.qualify(_agent(), _suite(tmp_path, listener), tmp_path / "out",
                             thresholds=LOOSE)  # fmt: skip
    case = report.cases[0]
    assert case.check_exit == 0, case.reasons
    assert case.passed, case.reasons
    assert case.check_sandbox is not None
    assert case.check_sandbox.tests_network == "none"
    assert case.check_sandbox.setup_network == "none"
    assert report.check_network == "none"


def test_the_hidden_check_doesnt_run_in_the_agents_home(tmp_path: Path, listener: int) -> None:
    _isolation_available()
    case = _run_case(tmp_path, _suite(tmp_path, listener), Sandbox(None, 60, qualify.JUDGE_NETWORK))
    assert case.check_exit == 0, case.reasons
    assert (tmp_path / "work" / "cases" / "c" / "home" / "planted").is_file()  # it did plant


def test_without_a_judge_sandbox_the_check_reaches_the_network(
    tmp_path: Path, listener: int
) -> None:
    # Without a judge sandbox run_case judges in the agent's sandbox, as main did for both
    # the home and the network; the home is the judge's own now either way.
    case = _run_case(tmp_path, _suite(tmp_path, listener), None)
    assert case.check_exit == REACHED
    assert case.check_sandbox is None


# ── no isolation available ──────────────────────────────────────────────────────────


def test_with_a_sandbox_user_and_no_namespace_the_check_is_not_run(
    tmp_path: Path, listener: int, no_unshare: None
) -> None:
    judge = Sandbox("forge-nobody", 10, qualify.JUDGE_NETWORK)  # fallback auto: refuse
    case = _run_case(tmp_path, _suite(tmp_path, listener), judge)
    assert not case.passed
    assert case.check_exit is None
    assert any(r.startswith("hidden check not run: no network isolation") for r in case.reasons)


def test_without_a_namespace_the_report_cant_qualify(
    tmp_path: Path, listener: int, no_unshare: None
) -> None:
    report = qualify.qualify(_agent(), _suite(tmp_path, listener), tmp_path / "out",
                             thresholds=LOOSE)  # fmt: skip
    assert report.check_network == "open"
    assert report.cases[0].check_sandbox is not None
    assert report.cases[0].check_sandbox.note is not None  # says why it's weaker
    ok, reasons = qualify.verdict(report.sets, "user", qualify.Thresholds(), report.check_network)
    assert not ok
    assert "the hidden checks ran with the network open" in " ".join(reasons)


def test_verdict_reads_the_hidden_checks_network() -> None:
    one = qualify.SetSummary(passed=1, total=1)
    sets = {"regression": one, "noop": one}
    strict = qualify.Thresholds()
    assert qualify.verdict(sets, "user", strict, "none") == (True, [])
    assert qualify.verdict(sets, "user", strict, None) == (True, [])  # an older report
    assert not qualify.verdict(sets, "user", strict, "open")[0]
    assert qualify.verdict(sets, "user", LOOSE, "open") == (True, [])  # isolation not required


# ── reports ─────────────────────────────────────────────────────────────────────────


def _report(
    network: netiso.TestsNetwork | None, sandbox: netiso.SandboxRecord | None
) -> qualify.Report:
    case = qualify.CaseResult(id="c", set="regression", passed=True, check_exit=0,
                              check_sandbox=sandbox)  # fmt: skip
    effort = qualify.EffortSummary(total_tokens=0, median_tokens=0, total_requests=0,
                                   total_seconds=0, median_seconds=0, total_cost_usd=None,
                                   cost_note="", pricing_as_of=None,
                                   cost_per_solved_case_usd=None)  # fmt: skip
    return qualify.Report(
        agent=_agent(), suite={"name": "s", "version": 1, "fingerprint": "f" * 64},
        isolation="user", check_network=network, started="2026-12-27T00:00:00+00:00",
        cases=[case], sets={"regression": qualify.SetSummary(passed=1, total=1)},
        effort=effort, scorecard_medians={}, thresholds=qualify.Thresholds(), qualified=True,
        reasons=[],
    ).seal()  # fmt: skip


def test_a_report_from_before_the_isolation_record_still_loads(tmp_path: Path) -> None:
    payload = json.loads(_report(None, None).model_dump_json())
    del payload["check_network"]
    del payload["cases"][0]["check_sandbox"]
    del payload["fingerprint"]
    # sealed the way the older Forge did, over exactly what it wrote
    payload["fingerprint"] = hashlib.sha256(
        json.dumps(payload, sort_keys=True).encode()
    ).hexdigest()
    path = tmp_path / "old.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    loaded = qualify.load_report(path)
    assert loaded.check_network is None
    assert loaded.cases[0].check_sandbox is None


def test_the_isolation_record_is_sealed_with_the_report(tmp_path: Path) -> None:
    record = netiso.SandboxRecord(method="netns-root", tests_network="none",
                                  setup_network="none", loopback="private")  # fmt: skip
    report = _report("none", record)
    path = tmp_path / "report.json"
    path.write_text(report.model_dump_json(), encoding="utf-8")
    assert qualify.load_report(path).cases[0].check_sandbox == record
    tampered = json.loads(path.read_text())
    tampered["check_network"] = "open"
    path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(ValueError, match="fingerprint"):
        qualify.load_report(path)
    assert "hidden checks' network: none" in qualify.markdown(report)
    assert "hidden checks' network" not in qualify.markdown(_report(None, None))
