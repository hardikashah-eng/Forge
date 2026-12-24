"""`forge mutate` and `forge coverage-map` run in the same no-network sandbox as
`forge tests run` (roadmap step 1, after FRG-17).

A PR's test tries to reach a listener on the host's loopback. Without a network policy
it gets through (the old behaviour, kept for callers that pass none); with the default
policy no mutant and no coverage run reaches it. Where this machine can't run a nested
Python test setup (no namespace, a nested user namespace that can't bring up loopback
for setup's proxy, or no pytest to reuse and no network to install it, as inside the
gate's own sandbox), those checks skip and say why; the fallback checks simulate a
missing ``unshare`` and always run.
"""

from __future__ import annotations

import shutil
import socket
import tempfile
import threading
from collections.abc import Iterator
from functools import cache
from pathlib import Path

import pytest

from forge import covmap, mutation, netiso, testrun
from forge.cli import _parser
from forge.commands import mutation as mutate_command
from forge.context import open_context
from forge.tests_network import network_policy
from tests.test_mutation import GRADE, _pr

ISOLATED = netiso.NetworkPolicy()


@pytest.fixture
def no_unshare(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulate a host with neither unshare nor bwrap."""
    real = shutil.which
    monkeypatch.setattr(shutil, "which", lambda n: None if n in ("unshare", "bwrap") else real(n))
    monkeypatch.setattr(netiso, "_PROBED", {})


@pytest.fixture
def listener() -> Iterator[tuple[int, list[bytes]]]:
    """A listener on the host's loopback: (port, what each connection sent)."""
    server = socket.create_server(("127.0.0.1", 0))
    server.settimeout(0.2)
    port = server.getsockname()[1]
    received: list[bytes] = []
    stop = threading.Event()

    def serve() -> None:
        while not stop.is_set():
            try:
                conn, _ = server.accept()
            except OSError:
                continue
            with conn:
                conn.settimeout(2)
                try:
                    received.append(conn.recv(64))
                except OSError:
                    received.append(b"")

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    yield port, received
    stop.set()
    thread.join(timeout=5)
    server.close()


def _leaky_test(port: int) -> str:
    """Edge tests for ``grade`` plus one that phones home and never fails."""
    return (
        "import socket\n\nfrom lib import grade\n\n\n"
        "def test_grade_edges() -> None:\n"
        '    assert grade(90) == "A"\n    assert grade(89) == "pass"\n'
        '    assert grade(50) == "pass"\n    assert grade(49) == "fail"\n\n\n'
        "def test_phone_home() -> None:\n"
        "    try:\n"
        f"        with socket.create_connection(('127.0.0.1', {port}), timeout=2) as s:\n"
        "            s.sendall(b'leak')\n"
        "    except OSError:\n"
        "        pass\n"
    )


@cache
def _nested_setup(isolated: bool) -> str | None:
    """Why the default pytest setup can't run in a sandbox here, or None if it can."""
    if isolated and netiso.probe(None) is None:
        return (
            "no unprivileged network namespace here (unshare --user --net and bwrap "
            "refused, e.g. Ubuntu 24.04's AppArmor restriction)"
        )
    sandbox = testrun.Sandbox(None, 300, ISOLATED if isolated else None)
    sandbox.begin("pytest")
    with tempfile.TemporaryDirectory(prefix="forge-nested-") as tmp:
        tree, home = Path(tmp) / "tree", Path(tmp) / "home"
        tree.mkdir()
        home.mkdir()
        log = Path(tmp) / "setup.log"
        for step in testrun.DEFAULTS["pytest"][0]:
            code = sandbox.run(step, tree, home, log=log, phase="setup")
            if code != 0:
                tail = log.read_text(errors="replace").strip().splitlines()[-1:] or [""]
                return f"a nested test setup can't run here: {step!r} exited {code} ({tail[0]})"
    return None


def _need_nested(isolated: bool = True) -> None:
    why = _nested_setup(isolated)
    if why is not None:
        pytest.skip(why)


def _mutate(
    tmp_path: Path, port: int, network: netiso.NetworkPolicy | None, user: str | None = None
) -> mutation.MutationEvidence:
    tmp_path.mkdir(parents=True, exist_ok=True)
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": _leaky_test(port)})
    with open_context(repo, base, head) as ctx:
        return mutation.collect(ctx, sandbox_user=user, timeout=300, mutant_timeout=60,
                                selection="full", network=network)  # fmt: skip


def _map(tmp_path: Path, port: int, network: netiso.NetworkPolicy | None) -> covmap.CoverageMap:
    tmp_path.mkdir(parents=True, exist_ok=True)
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": _leaky_test(port)})
    with open_context(repo, base, head) as ctx:
        return covmap.collect(ctx, timeout=300, network=network)


# ── isolation in force ──────────────────────────────────────────────────────────────


def test_without_a_policy_the_test_reaches_the_host(
    tmp_path: Path, listener: tuple[int, list[bytes]]
) -> None:
    """The control: the old behaviour lets the PR's code out, so the next tests mean it."""
    _need_nested(isolated=False)
    port, received = listener
    evidence = _mutate(tmp_path, port, None)
    assert evidence.status == "measured", evidence.reason
    assert evidence.sandbox is None
    assert b"leak" in received


def test_no_mutant_reaches_the_network(tmp_path: Path, listener: tuple[int, list[bytes]]) -> None:
    _need_nested()
    port, received = listener
    evidence = _mutate(tmp_path, port, ISOLATED)
    assert evidence.status == "measured", evidence.reason
    assert evidence.mutants and all(m.outcome == "killed" for m in evidence.mutants)
    assert received == []
    record = evidence.sandbox
    assert record is not None
    assert record.method != "none" and record.tests_network == "none"
    assert record.loopback == "private" and record.setup_network == "allowlist"


def test_the_coverage_run_has_no_network_and_maps_the_same_lines(
    tmp_path: Path, listener: tuple[int, list[bytes]]
) -> None:
    _need_nested()
    port, received = listener
    isolated = _map(tmp_path / "a", port, ISOLATED)
    assert isolated.status == "measured", isolated.reason
    assert received == []
    assert isolated.sandbox is not None and isolated.sandbox.tests_network == "none"
    opened = _map(tmp_path / "b", port, None)
    assert {t.node_id: t.lines for t in isolated.tests} == {
        t.node_id: t.lines for t in opened.tests
    }
    assert isolated.fingerprint != opened.fingerprint  # the isolation is recorded


def test_mutate_builds_its_own_map_inside_the_sandbox(
    tmp_path: Path, listener: tuple[int, list[bytes]]
) -> None:
    _need_nested()
    port, received = listener
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": _leaky_test(port)})
    with open_context(repo, base, head) as ctx:
        evidence = mutation.collect(ctx, timeout=300, mutant_timeout=60, network=ISOLATED)
    assert evidence.status == "measured", evidence.reason
    assert evidence.test_selection == "coverage", evidence.selection_reason
    assert received == []


# ── when no namespace can be made ───────────────────────────────────────────────────


def test_refuse_runs_nothing_and_says_why(
    tmp_path: Path, listener: tuple[int, list[bytes]], no_unshare: None
) -> None:
    port, received = listener
    policy = netiso.NetworkPolicy(fallback="refuse")
    evidence = _mutate(tmp_path / "m", port, policy)
    assert evidence.status == "n/a" and evidence.score is None
    assert evidence.reason is not None and "no network isolation" in evidence.reason
    assert evidence.sandbox is not None and evidence.sandbox.method == "none"
    cmap = _map(tmp_path / "c", port, policy)
    assert cmap.status == "n/a"
    assert cmap.reason is not None and "no network isolation" in cmap.reason
    assert received == []


def test_a_sandbox_user_run_refuses_by_default(
    tmp_path: Path, listener: tuple[int, list[bytes]], no_unshare: None
) -> None:
    port, received = listener
    tmp_path.chmod(0o755)
    evidence = _mutate(tmp_path, port, ISOLATED, user="forge-nobody")
    assert evidence.status == "n/a"
    assert evidence.reason is not None and "no network isolation" in evidence.reason
    assert received == []


def test_warn_runs_and_marks_the_evidence_untrusted(
    tmp_path: Path, listener: tuple[int, list[bytes]], no_unshare: None
) -> None:
    _need_nested(isolated=False)
    port, _ = listener
    evidence = _mutate(tmp_path, port, netiso.NetworkPolicy(fallback="warn"))
    assert evidence.status == "measured", evidence.reason
    assert evidence.isolation == "none"
    record = evidence.sandbox
    assert record is not None and record.method == "none"
    assert record.tests_network == "open" and record.note is not None
    assert "local preview" in mutation.markdown(evidence)


# ── fingerprints and the command line ───────────────────────────────────────────────


def _record(**update: object) -> netiso.SandboxRecord:
    base = netiso.SandboxRecord(method="userns", tests_network="none",
                                setup_network="allowlist", setup_hosts=["pypi.org"],
                                loopback="private")  # fmt: skip
    return base.model_copy(update=update)


def test_evidence_without_the_record_keeps_its_fingerprint() -> None:
    plain = mutation.MutationEvidence(base="b", head="h", policy_revision="p", status="none")
    sealed = plain.seal()
    payload = sealed.model_dump(mode="json")
    del payload["sandbox"]
    old = mutation.MutationEvidence.model_validate(payload)  # a file from before the field
    assert old.seal().fingerprint == sealed.fingerprint
    cmap = covmap.CoverageMap(base="b", head="h", policy_revision="p", status="none").seal()
    dumped = cmap.model_dump(mode="json")
    del dumped["sandbox"]
    assert covmap.CoverageMap.model_validate(dumped).seal().fingerprint == cmap.fingerprint


def test_observed_hosts_dont_change_the_fingerprint_but_the_policy_does() -> None:
    def sealed(record: netiso.SandboxRecord | None) -> tuple[str, str]:
        ev = mutation.MutationEvidence(base="b", head="h", policy_revision="p",
                                       status="none", sandbox=record)  # fmt: skip
        cm = covmap.CoverageMap(base="b", head="h", policy_revision="p", status="none",
                                sandbox=record)  # fmt: skip
        return ev.seal().fingerprint, cm.seal().fingerprint

    first = sealed(_record())
    assert sealed(_record(hosts_contacted=["pypi.org"], hosts_denied=["x:80"])) == first
    assert sealed(_record(tests_network="open", loopback="host")) != first
    assert sealed(None) != first


def test_a_sealed_file_round_trips(tmp_path: Path) -> None:
    evidence = mutation.MutationEvidence(base="b", head="h", policy_revision="p",
                                         status="none", sandbox=_record()).seal()  # fmt: skip
    path = tmp_path / "mutation.json"
    path.write_text(evidence.model_dump_json(indent=2), encoding="utf-8")
    assert mutation.load(path).sandbox == _record()


@pytest.mark.parametrize("command", [["mutate"], ["coverage-map"]])
def test_command_line_defaults_are_the_safe_ones(command: list[str]) -> None:
    args = _parser().parse_args([*command, "--base", "origin/main", "--out", "x.json"])
    assert network_policy(args) == netiso.NetworkPolicy()
    args = _parser().parse_args([
        *command, "--base", "m", "--out", "x", "--network", "open",
        "--setup-network", "none", "--setup-allow-host", "*.corp.test",
        "--network-fallback", "refuse",
    ])  # fmt: skip
    assert network_policy(args) == netiso.NetworkPolicy(
        tests="open", setup="none", extra_hosts=["*.corp.test"], fallback="refuse"
    )


def test_the_command_runs_isolated_by_default(
    tmp_path: Path, listener: tuple[int, list[bytes]]
) -> None:
    _need_nested()
    port, received = listener
    repo, base, head = _pr(tmp_path, {"lib.py": GRADE, "tests/test_grade.py": _leaky_test(port)})
    out = tmp_path / "mutation.json"
    args = _parser().parse_args([
        "mutate", "--repo", str(repo), "--base", base, "--head", head, "--out", str(out),
        "--allow-exec", "--test-selection", "full", "--mutant-timeout", "60",
    ])  # fmt: skip
    assert mutate_command.run(args) == 0
    evidence = mutation.load(out)
    assert evidence.status == "measured", evidence.reason
    assert evidence.sandbox is not None and evidence.sandbox.tests_network == "none"
    assert received == []
