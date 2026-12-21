"""Hardened sandbox: no network for the tests, package indexes only for setup (FRG-17).

The checks run real commands in a real network namespace. Where this machine can't make
one (no unshare or bwrap that works, no passwordless sudo), they skip and say why; the
fallback tests simulate a missing ``unshare`` and always run.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from forge import compliance, netiso, testrun
from forge.cli import _network_policy, _parser
from forge.context import open_context
from tests.test_compliance import _commit, _repo

USER = "forge-sandbox-test"
SECRET = "ghs_forge_red_team_canary_0123456789"  # noqa: S105 - a canary, not a secret


def _sudo_ok() -> bool:
    if shutil.which("sudo") is None or shutil.which("useradd") is None:
        return False
    ok = subprocess.run(["sudo", "-n", "true"], capture_output=True, check=False)
    return ok.returncode == 0


def _sandbox_for(mode: str, policy: netiso.NetworkPolicy) -> testrun.Sandbox:
    """A hardened sandbox, or a skip saying why this machine can't make one."""
    if mode == "user":
        if not _sudo_ok():
            pytest.skip("needs passwordless sudo and useradd for a sandbox user")
        subprocess.run(["sudo", "-n", "useradd", "-M", USER], capture_output=True, check=False)
        if netiso.probe(USER) is None:
            pytest.skip("sudo unshare --net can't make a network namespace here")
        return testrun.Sandbox(USER, 60, policy)
    if netiso.probe(None) is None:
        pytest.skip(
            "no unprivileged network namespace here (unshare --user --net and bwrap "
            "refused, e.g. Ubuntu 24.04's AppArmor restriction); the 'user' cases cover it"
        )
    return testrun.Sandbox(None, 60, policy)


@pytest.fixture(params=["self", "user"])
def place(request: pytest.FixtureRequest) -> Iterator[tuple[str, Path, Path]]:
    """(mode, work dir, home) where a sandbox user can reach them (pytest's are 0700)."""
    root = Path(tempfile.mkdtemp(prefix="forge-netiso-"))
    root.chmod(0o755)
    work, home = root / "work", root / "home"
    work.mkdir()
    home.mkdir()
    yield request.param, work, home
    if request.param == "user":
        subprocess.run(["sudo", "-n", "chown", "-R", str(os.getuid()), str(root)], check=False)
    shutil.rmtree(root, ignore_errors=True)


def _run_probe(
    sandbox: testrun.Sandbox,
    work: Path,
    home: Path,
    code: str,
    phase: str = "tests",
    extra_env: dict[str, str] | None = None,
) -> dict[str, object]:
    """Run a Python snippet in the sandbox; it leaves a dict ``r`` in out.json."""
    script = work / "probe.py"
    script.write_text(
        "import json, os, socket, time\nr = {}\n" + code
        + "\nopen('out.json', 'w').write(json.dumps(r))\n",
        encoding="utf-8",
    )  # fmt: skip
    script.chmod(0o644)
    sandbox.own(work)
    sandbox.own(home)
    status = sandbox.run(f"python3 {script}", work, home, extra_env=extra_env,
                         log=None, phase=phase)  # type: ignore[arg-type]  # fmt: skip
    sandbox.reclaim(work)
    sandbox.reclaim(home)
    assert status == 0, f"probe exited {status}"
    data: dict[str, object] = json.loads((work / "out.json").read_text(encoding="utf-8"))
    return data


CONNECT = """
def attempt(host, port):
    started = time.monotonic()
    try:
        socket.create_connection((host, port), timeout=5).close()
        return ["connected", time.monotonic() - started]
    except OSError as e:
        return [e.errno, time.monotonic() - started]
"""


# ── no network for the tests ────────────────────────────────────────────────────────


def test_tests_cant_reach_a_listener_on_the_hosts_loopback(place: tuple[str, Path, Path]) -> None:
    mode, work, home = place
    sandbox = _sandbox_for(mode, netiso.NetworkPolicy())
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        out = _run_probe(sandbox, work, home, CONNECT + f"r['x'] = attempt('127.0.0.1', {port})")
    result = out["x"]
    assert isinstance(result, list)
    assert result[0] == errno.ECONNREFUSED  # the namespace's own loopback, nobody listening


def test_tests_cant_reach_a_public_address_and_fail_fast(place: tuple[str, Path, Path]) -> None:
    mode, work, home = place
    sandbox = _sandbox_for(mode, netiso.NetworkPolicy())
    out = _run_probe(
        sandbox, work, home,
        CONNECT + "r['ip'] = attempt('1.1.1.1', 443)\n"
        "try:\n    socket.getaddrinfo('pypi.org', 443)\n    r['dns'] = 'resolved'\n"
        "except OSError as e:\n    r['dns'] = 'failed'\n"
        "r['ifaces'] = sorted(l.split(':')[0].strip() for l in "
        "open('/proc/self/net/dev').read().splitlines()[2:])\n",
    )  # fmt: skip
    ip = out["ip"]
    assert isinstance(ip, list)
    assert ip[0] == errno.ENETUNREACH  # no route at all: refused at once, no real traffic
    assert ip[1] < 2
    assert out["dns"] == "failed"
    assert out["ifaces"] == ["lo"]
    record = sandbox.record()
    assert record is not None and record.tests_network == "none" and record.method != "none"


def test_each_available_way_of_isolating_works(tmp_path: Path) -> None:
    """unshare as root, unshare with a user namespace, bwrap: whichever this host allows."""
    worked = []
    for method, prefix in netiso._candidates(None):
        command = netiso.shim_command(prefix, None, ["python3", "-c", (
            "import socket\ntry:\n    socket.create_connection(('1.1.1.1', 443), 2)\n"
            "    raise SystemExit(3)\nexcept OSError:\n    pass")])  # fmt: skip
        done = subprocess.run(command, capture_output=True, check=False, timeout=30)
        if done.returncode == 0:
            worked.append(method)
        else:  # refused by this host (e.g. AppArmor): never a silent pass
            assert done.returncode != 3, f"{method} left the network reachable"
    if not worked:
        pytest.skip("no way to make an unprivileged network namespace on this host")


# ── no token, no descriptors, private temp ──────────────────────────────────────────


def test_the_gates_token_never_reaches_the_sandbox(
    place: tuple[str, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    mode, work, home = place
    for name in ("GITHUB_TOKEN", "FORGE_GITHUB_TOKEN", "ACTIONS_RUNTIME_TOKEN",
                 "ACTIONS_ID_TOKEN_REQUEST_TOKEN", "GH_TOKEN"):  # fmt: skip
        monkeypatch.setenv(name, SECRET)
    sandbox = _sandbox_for(mode, netiso.NetworkPolicy())
    out = _run_probe(
        sandbox, work, home,
        "r['env'] = dict(os.environ)\n"
        "r['raw'] = open('/proc/self/environ', 'rb').read().decode('latin-1')\n",
        extra_env={"GH_TOKEN": SECRET, "NPM_TOKEN": SECRET, "FORGE_CASE_ID": "c1"},
    )  # fmt: skip
    assert SECRET not in json.dumps(out)
    env = out["env"]
    assert isinstance(env, dict)
    assert env["FORGE_CASE_ID"] == "c1"  # ordinary variables still pass


def test_the_parents_descriptors_and_stdin_are_not_inherited(
    place: tuple[str, Path, Path], tmp_path: Path
) -> None:
    mode, work, home = place
    secret = tmp_path / "secret.txt"
    secret.write_text(SECRET, encoding="utf-8")
    fd = os.open(secret, os.O_RDONLY)
    os.set_inheritable(fd, True)  # a leak in Forge's own process must still not reach the PR
    try:
        sandbox = _sandbox_for(mode, netiso.NetworkPolicy())
        out = _run_probe(
            sandbox, work, home,
            "fds = {}\nfor n in os.listdir('/proc/self/fd'):\n    try:\n"
            "        fds[n] = os.readlink('/proc/self/fd/' + n)\n    except OSError:\n"
            "        pass\nr['fds'] = fds\n",
        )  # fmt: skip
    finally:
        os.close(fd)
    fds = out["fds"]
    assert isinstance(fds, dict)
    assert str(secret) not in fds.values()
    assert fds["0"] == "/dev/null"
    extra = {int(n) for n in fds} - {0, 1, 2}
    assert len(extra) <= 1  # only the descriptor listdir itself opened


def test_temp_files_go_to_a_private_directory(place: tuple[str, Path, Path]) -> None:
    mode, work, home = place
    sandbox = _sandbox_for(mode, netiso.NetworkPolicy())
    out = _run_probe(
        sandbox, work, home,
        "import tempfile, stat\nr['tmp'] = tempfile.gettempdir()\n"
        "r['mode'] = stat.S_IMODE(os.stat(r['tmp']).st_mode)\n",
    )  # fmt: skip
    assert out["tmp"] == str(home / ".tmp")
    assert out["mode"] == 0o700


# ── setup: package indexes only ─────────────────────────────────────────────────────


@pytest.fixture
def echo_server() -> Iterator[int]:
    """A stand-in for a package index: echoes what it gets, on the host's loopback."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()

    def serve() -> None:
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            with conn:
                while data := conn.recv(4096):
                    conn.sendall(data)

    threading.Thread(target=serve, daemon=True).start()
    yield server.getsockname()[1]
    server.close()


PROXY = (
    CONNECT
    + """
from urllib.parse import urlparse
proxy = urlparse(os.environ['HTTPS_PROXY'])

def through(line):
    s = socket.create_connection((proxy.hostname, proxy.port), timeout=5)
    s.sendall(line.encode() + b'\\r\\n\\r\\n')
    status = s.recv(4096).split(b'\\r\\n')[0].decode()
    echoed = None
    if ' 200 ' in status:
        s.sendall(b'ping')
        echoed = s.recv(4).decode()
    s.close()
    return [status, echoed]

r['allowed'] = through('CONNECT index.test:443 HTTP/1.1\\r\\nHost: index.test:443')
r['other_host'] = through('CONNECT evil.test:443 HTTP/1.1')
r['other_port'] = through('CONNECT index.test:22 HTTP/1.1')
r['plain_get'] = through('GET http://index.test/ HTTP/1.1')
r['direct'] = attempt('1.1.1.1', 443)
"""
)


def test_setup_reaches_allowlisted_indexes_and_nothing_else(
    place: tuple[str, Path, Path], echo_server: int
) -> None:
    mode, work, home = place
    sandbox = _sandbox_for(mode, netiso.NetworkPolicy(extra_hosts=["index.test"]))
    sandbox.connect = lambda host, port: socket.create_connection(("127.0.0.1", echo_server))
    sandbox.begin(None)
    out = _run_probe(sandbox, work, home, PROXY, phase="setup")
    assert out["allowed"] == ["HTTP/1.1 200 Connection established", "ping"]
    assert out["other_host"] == ["HTTP/1.1 403 Forbidden", None]
    assert out["other_port"] == ["HTTP/1.1 403 Forbidden", None]
    assert out["plain_get"] == ["HTTP/1.1 405 Method Not Allowed", None]
    direct = out["direct"]
    assert isinstance(direct, list) and direct[0] == errno.ENETUNREACH
    record = sandbox.record()
    assert record is not None
    assert record.setup_network == "allowlist" and record.setup_hosts == ["index.test"]
    assert record.hosts_contacted == ["index.test"]
    assert "evil.test:443" in record.hosts_denied


def test_the_tests_phase_gets_no_proxy(place: tuple[str, Path, Path]) -> None:
    mode, work, home = place
    sandbox = _sandbox_for(mode, netiso.NetworkPolicy())
    sandbox.begin("pytest")
    out = _run_probe(
        sandbox, work, home,
        CONNECT + f"r['proxy'] = os.environ.get('HTTPS_PROXY')\n"
        f"r['relay'] = attempt('127.0.0.1', {netiso.RELAY_PORT})\n",
    )  # fmt: skip
    assert out["proxy"] is None
    relay = out["relay"]
    assert isinstance(relay, list) and relay[0] == errno.ECONNREFUSED


def test_proxy_refuses_names_that_resolve_to_private_addresses() -> None:
    with pytest.raises(PermissionError):
        netiso.connect_public("localhost", 443)


def test_host_matching_and_secret_scrubbing() -> None:
    allow = ["pypi.org", "*.pythonhosted.org"]
    assert netiso.host_allowed("PyPI.org.", allow)
    assert netiso.host_allowed("files.pythonhosted.org", allow)
    assert not netiso.host_allowed("pythonhosted.org", allow)
    assert not netiso.host_allowed("pypi.org.evil.test", allow)
    assert not netiso.host_allowed("evilpypi.org", allow)
    kept, dropped = netiso.scrub({"PATH": "/bin", "GITHUB_TOKEN": "x", "my_api_key": "y",
                                  "ACTIONS_CACHE_URL": "z", "HOME": "/h"})  # fmt: skip
    assert kept == {"PATH": "/bin", "HOME": "/h"}
    assert dropped == ["ACTIONS_CACHE_URL", "GITHUB_TOKEN", "my_api_key"]
    assert netiso.setup_hosts("pytest", netiso.NetworkPolicy(extra_hosts=["a.test"])) == [
        "a.test", "files.pythonhosted.org", "pypi.org",
    ]  # fmt: skip


# ── fallback when no namespace can be made ──────────────────────────────────────────


@pytest.fixture
def no_unshare(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulate a host with neither unshare nor bwrap."""
    real = shutil.which
    missing = ("unshare", "bwrap")
    monkeypatch.setattr(shutil, "which", lambda n: None if n in missing else real(n))
    monkeypatch.setattr(netiso, "_PROBED", {})


LIB = "def add(a: int, b: int) -> int:\n    return a + b\n"
NETLESS_TEST = (
    "import socket\n\nfrom lib import add\n\n\ndef test_add() -> None:\n"
    "    assert add(2, 2) == 4\n\n\ndef test_no_network() -> None:\n"
    "    try:\n        socket.create_connection(('1.1.1.1', 443), timeout=2).close()\n"
    "    except OSError:\n        return\n    raise AssertionError('the network was reachable')\n"
)


def _collect(repo: Path, base: str, head: str, policy: netiso.NetworkPolicy | None,
             user: str | None = None) -> testrun.Evidence:  # fmt: skip
    with open_context(repo, base, head) as ctx:
        return testrun.collect(
            ctx.base_tree, ctx.head_tree, {"python": ctx.standards["python"]},
            (ctx.compare_sha, ctx.head_sha, ctx.policy_sha), sandbox_user=user,
            timeout=300, network=policy,
        )  # fmt: skip


def test_refuses_to_run_without_isolation_and_the_gate_blocks(
    tmp_path: Path, no_unshare: None
) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": NETLESS_TEST}, "base")
    head = _commit(repo, {"lib.py": LIB + "\n"}, "head")
    evidence = _collect(repo, base, head, netiso.NetworkPolicy(fallback="refuse"))
    _, head_run = evidence.runs_for("python")
    assert head_run is not None and not head_run.ran
    assert head_run.error is not None and "no network isolation" in head_run.error
    assert head_run.sandbox is not None and head_run.sandbox.method == "none"
    verdict = compliance.check(repo, base, head, test_evidence=evidence)
    assert verdict.gate == "block"


def test_a_sandbox_user_run_refuses_by_default(tmp_path: Path, no_unshare: None) -> None:
    sandbox = testrun.Sandbox("forge-nobody", 10, netiso.NetworkPolicy())  # fallback auto
    assert sandbox.refused is not None
    assert sandbox.run("true", tmp_path, tmp_path) == netiso.SHIM_FAILED


def test_warn_fallback_runs_but_marks_the_evidence_untrusted(
    tmp_path: Path, no_unshare: None
) -> None:
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": NETLESS_TEST}, "base")
    head = _commit(repo, {"lib.py": LIB + "\n"}, "head")
    evidence = _collect(repo, base, head, netiso.NetworkPolicy(fallback="warn"))
    _, head_run = evidence.runs_for("python")
    assert head_run is not None
    assert head_run.ran, head_run.error
    assert head_run.isolation == "none"
    assert head_run.sandbox is not None
    assert head_run.sandbox.method == "none" and head_run.sandbox.tests_network == "open"
    assert head_run.sandbox.note is not None
    verdict = compliance.check(repo, base, head, test_evidence=evidence)
    assert any("without isolation" in i for i in verdict.incomplete_evidence)
    # with a sandbox user too, a degraded run is never trusted evidence
    degraded = testrun.Sandbox("forge-nobody", 10, netiso.NetworkPolicy(fallback="warn"))
    assert degraded.isolation == "none"


# ── end to end, evidence and command line ───────────────────────────────────────────


@pytest.mark.parametrize("mode", ["self", "user"])
def test_evidence_records_the_isolation_in_force(tmp_path: Path, mode: str) -> None:
    sandbox = _sandbox_for(mode, netiso.NetworkPolicy())  # skips where it can't isolate
    tmp_path.chmod(0o755)
    repo = _repo(tmp_path)
    base = _commit(repo, {"lib.py": LIB, "tests/test_lib.py": NETLESS_TEST}, "base")
    head = _commit(repo, {"lib.py": LIB + "\n"}, "head")
    evidence = _collect(repo, base, head, netiso.NetworkPolicy(), user=sandbox.user)
    _, head_run = evidence.runs_for("python")
    assert head_run is not None
    assert head_run.ran, head_run.error
    assert {r.name: r.outcome for r in head_run.results} == {
        "test_add": "passed", "test_no_network": "passed",
    }  # fmt: skip
    assert head_run.sandbox is not None
    assert head_run.sandbox.method == sandbox.method
    assert head_run.sandbox.tests_network == "none"
    assert head_run.sandbox.setup_hosts == ["files.pythonhosted.org", "pypi.org"]
    assert head_run.isolation == ("user" if mode == "user" else "none")
    reread = testrun.load(_dump(tmp_path, evidence))
    assert reread.fingerprint == evidence.fingerprint


def _dump(tmp_path: Path, evidence: testrun.Evidence) -> Path:
    path = tmp_path / "tests.json"
    path.write_text(evidence.model_dump_json(), encoding="utf-8")
    return path


def test_evidence_from_before_the_sandbox_record_still_loads(tmp_path: Path) -> None:
    run = testrun.Run(language="python", tree="head", tool="pytest", commands=[],
                      isolation="user", ran=True)  # fmt: skip
    sealed = testrun.Evidence(base="b", head="h", policy_revision="p", runs=[run]).seal()
    payload = json.loads(sealed.model_dump_json())
    del payload["runs"][0]["sandbox"]  # what an older Forge wrote
    path = tmp_path / "old.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert testrun.load(path).fingerprint == sealed.fingerprint


def test_observed_hosts_dont_change_the_fingerprint() -> None:
    record = netiso.SandboxRecord(method="netns-root", tests_network="none",
                                  setup_network="allowlist", loopback="private")  # fmt: skip
    run = testrun.Run(language="python", tree="head", tool="pytest", commands=[],
                      isolation="user", ran=True, sandbox=record)  # fmt: skip
    first = testrun.Evidence(base="b", head="h", policy_revision="p", runs=[run]).seal()
    seen = record.model_copy(update={"hosts_contacted": ["pypi.org"]})
    second = testrun.Evidence(base="b", head="h", policy_revision="p",
                              runs=[run.model_copy(update={"sandbox": seen})]).seal()  # fmt: skip
    assert first.fingerprint == second.fingerprint
    opened = record.model_copy(update={"tests_network": "open"})
    third = testrun.Evidence(base="b", head="h", policy_revision="p",
                             runs=[run.model_copy(update={"sandbox": opened})]).seal()  # fmt: skip
    assert third.fingerprint != first.fingerprint


def test_command_line_defaults_are_the_safe_ones() -> None:
    args = _parser().parse_args(["tests", "run", "--base", "origin/main", "--out", "x.json"])
    policy = _network_policy(args)
    assert policy == netiso.NetworkPolicy()
    assert (policy.tests, policy.setup, policy.fallback) == ("none", "allowlist", "auto")
    args = _parser().parse_args([
        "tests", "run", "--base", "m", "--out", "x", "--network", "open",
        "--setup-network", "open", "--setup-allow-host", "*.corp.test",
        "--network-fallback", "refuse",
    ])  # fmt: skip
    assert _network_policy(args) == netiso.NetworkPolicy(
        tests="open", setup="open", extra_hosts=["*.corp.test"], fallback="refuse"
    )
