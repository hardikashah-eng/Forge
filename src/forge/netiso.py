"""Network isolation for the sandbox that runs a PR's code (backlog FRG-17).

The trusted test job runs code the PR controls. Running it as an unprivileged user with
an empty environment (``forge.testrun.Sandbox``) keeps it away from the gate's token and
from the evidence; this module also keeps it off the network:

- **Tests run with no network.** The command starts in a new network namespace that has
  only its own loopback (``sudo unshare --net`` when there is a sandbox user, otherwise an
  unprivileged ``unshare --user --net`` or ``bwrap --unshare-net``). Nothing the PR does
  can reach the internet, the runner's metadata services, or a listener on the host's
  loopback.
- **Setup may reach package indexes only.** Setup (installing dependencies) runs in the
  same kind of namespace. With ``setup="allowlist"`` it gets an HTTPS proxy whose only way
  out is a Unix socket served by Forge, outside the namespace, that allows ``CONNECT`` to
  the listed hosts on port 443 and nothing else.
- **No secrets, no inherited descriptors, private temp.** The environment is an allowlist
  (secret-looking names are dropped even if a caller adds them), descriptors beyond 0-2
  are closed, stdin is ``/dev/null``, and ``TMPDIR`` is inside the run's own home.
- **Fails safe.** If no namespace can be made, the run is refused, or (``fallback="warn"``)
  it runs with the network open and its evidence is marked untrusted (``isolation:
  none``), so the gate never takes it as trusted.

What was in force is recorded with each run as ``sandbox`` in the test evidence.
"""

from __future__ import annotations

import ipaddress
import os
import re
import selectors
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from forge import netshim

Method = Literal["netns-root", "userns", "bwrap", "none"]
TestsNetwork = Literal["none", "open"]
SetupNetwork = Literal["none", "allowlist", "open"]
Fallback = Literal["refuse", "warn", "auto"]

SHIM = Path(netshim.__file__).resolve()
RELAY_PORT = 3128  # inside the private namespace, so it can't clash with anything
SHIM_FAILED = netshim.SHIM_FAILED

# Package indexes each runner's default setup needs; more with --setup-allow-host.
INDEX_HOSTS: dict[str, list[str]] = {
    "pytest": ["pypi.org", "files.pythonhosted.org"],
    "jest": ["registry.npmjs.org"],
    "vitest": ["registry.npmjs.org"],
    "go-test": ["proxy.golang.org", "sum.golang.org"],
    "cargo-test": ["index.crates.io", "static.crates.io"],
    "ctest": [],
}

# Names that never reach the sandbox, even if a caller adds them to its environment.
SECRET_NAMES = re.compile(
    r"TOKEN|SECRET|PASSW|CREDENTIAL|API_?KEY|PRIVATE_KEY|AUTH|COOKIE|SESSION"
    r"|^ACTIONS_|^GITHUB_|^RUNNER_|^AWS_|^AZURE_|^GOOGLE_|^GCP_|^SSH_|^GPG_|^NPM_TOKEN",
    re.IGNORECASE,
)


class NetworkPolicy(BaseModel):
    """How much network a sandboxed run gets. The defaults are the safe ones."""

    tests: TestsNetwork = "none"
    setup: SetupNetwork = "allowlist"
    extra_hosts: list[str] = Field(default_factory=list)  # added to the index allowlist
    # refuse: no isolation, no run. warn: run with the network open, evidence untrusted.
    # auto: refuse for a sandbox-user (trusted) run, warn otherwise (already untrusted).
    fallback: Fallback = "auto"


class SandboxRecord(BaseModel):
    """What isolation was in force for one run; part of the test evidence."""

    method: Method  # how the network namespace was made; "none" = no namespace
    tests_network: TestsNetwork
    setup_network: SetupNetwork
    setup_hosts: list[str] = Field(default_factory=list)  # the allowlist, when used
    loopback: Literal["private", "host"]  # private: the namespace's own 127.0.0.1
    environment: Literal["allowlist"] = "allowlist"
    inherited_fds: Literal["closed"] = "closed"
    private_tmp: bool = True
    note: str | None = None  # why isolation is weaker than asked (fallback)
    # Observations, not configuration: left out of the evidence fingerprint.
    hosts_contacted: list[str] = Field(default_factory=list)
    hosts_denied: list[str] = Field(default_factory=list)


def scrub(env: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """Drop secret-looking variables; returns (kept, names dropped)."""
    dropped = sorted(k for k in env if SECRET_NAMES.search(k))
    return {k: v for k, v in env.items() if k not in dropped}, dropped


def setup_hosts(tool: str | None, policy: NetworkPolicy) -> list[str]:
    """The hosts setup may reach: the runner's package indexes plus the policy's extras."""
    return sorted({*INDEX_HOSTS.get(tool or "", []), *policy.extra_hosts})


def host_allowed(host: str, allowlist: list[str]) -> bool:
    """Exact names, or ``*.example.com`` for any subdomain of example.com."""
    host = host.lower().rstrip(".")
    for entry in allowlist:
        entry = entry.lower().rstrip(".")
        if entry.startswith("*."):
            if host.endswith(entry[1:]) and host != entry[2:]:
                return True
        elif host == entry:
            return True
    return False


# IPv6 ranges that carry an IPv4 address in their last 32 bits. ``ipaddress`` judges the
# IPv6 address, not the IPv4 one inside it: NAT64 ``64:ff9b::7f00:1`` and IPv4-compatible
# ``::7f00:1`` are both "global" there, though the first reaches 127.0.0.1 through a NAT64
# gateway (DNS64 synthesises such answers for any A record).
_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")  # RFC 6052 well-known prefix
_IPV4_COMPATIBLE = ipaddress.IPv6Network("::/96")  # RFC 4291, deprecated


def is_public_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Whether the setup proxy may connect to ``address``: public, also inside IPv6.

    An IPv4-mapped (``::ffff:a.b.c.d``) or NAT64 (``64:ff9b::a.b.c.d``) address is public
    only if the IPv4 address it carries is. Deprecated IPv4-compatible addresses
    (``::a.b.c.d``) never are.
    """
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return address.ipv4_mapped.is_global
        if address in _NAT64:
            return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF).is_global
        if address in _IPV4_COMPATIBLE:
            return False
    return address.is_global


# ── namespaces ──────────────────────────────────────────────────────────────────────


def _candidates(user: str | None) -> list[tuple[Method, list[str]]]:
    """Ways to start a command in a new network namespace, best first."""
    out: list[tuple[Method, list[str]]] = []
    unshare, bwrap = shutil.which("unshare"), shutil.which("bwrap")
    if user is not None:  # root makes the namespace, then sudo drops to the user inside it
        if unshare and shutil.which("sudo"):
            out.append(("netns-root", ["sudo", "-n", unshare, "--net", "--"]))
        return out
    if unshare:
        if os.geteuid() == 0:
            out.append(("netns-root", [unshare, "--net", "--"]))
        out.append(("userns", [unshare, "--user", "--map-current-user", "--net", "--"]))
        out.append(("userns", [unshare, "--user", "--map-root-user", "--net", "--"]))
    if bwrap:
        out.append(("bwrap", [bwrap, "--dev-bind", "/", "/", "--unshare-net",
                              "--die-with-parent", "--"]))  # fmt: skip
    return out


_PROBED: dict[str | None, tuple[Method, list[str]] | None] = {}


def shim_command(prefix: list[str], relay: Path | None, command: list[str]) -> list[str]:
    """``prefix`` + the shim (checks, loopback, optional relay) + the command."""
    options = ["--check"]
    if relay is not None:
        options += ["--relay", f"{RELAY_PORT}={relay}"]
    return [*prefix, sys.executable, "-I", "-S", str(SHIM), *options, "--", *command]


def probe(user: str | None) -> tuple[Method, list[str]] | None:
    """The first way that really makes an isolated namespace here (cached), or None.

    Each candidate is tried for real, because a tool can be installed and still be
    refused (Ubuntu 24.04's AppArmor restriction on unprivileged user namespaces).
    """
    if user in _PROBED:
        return _PROBED[user]
    found: tuple[Method, list[str]] | None = None
    for method, prefix in _candidates(user):
        try:
            done = subprocess.run(  # noqa: S603 - fixed argument lists
                shim_command(prefix, None, ["true"]),
                stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=False,
            )  # fmt: skip
        except (OSError, subprocess.TimeoutExpired):
            continue
        if done.returncode == 0:
            found = (method, prefix)
            break
    _PROBED[user] = found
    return found


# ── the package-index proxy ─────────────────────────────────────────────────────────

Connector = Callable[[str, int], socket.socket]


def connect_public(host: str, port: int) -> socket.socket:
    """Connect to ``host:port`` if every address it resolves to is public.

    The name is resolved once and the connection goes to the addresses that were checked.
    Resolving it again to connect would let a name that answers with a public address
    first and a private one next (DNS rebinding) reach the host's loopback or a metadata
    service through the proxy.
    """
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for *_, sockaddr in infos:
        address = ipaddress.ip_address(sockaddr[0])
        if not is_public_address(address):
            raise PermissionError(f"{host} resolves to a non-public address {address}")
    error: OSError = OSError(f"{host} resolves to no address")
    for family, kind, proto, _, sockaddr in infos:  # in order, like create_connection
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(15)
            sock.connect(sockaddr)
        except OSError as e:
            sock.close()
            error = e
            continue
        return sock
    raise error


_CONNECT = re.compile(rb"^CONNECT ([A-Za-z0-9.-]{1,253}):(\d{1,5}) HTTP/1\.[01]\r\n")
CLIENT_TIMEOUT = 30.0  # seconds a client may take to send its CONNECT request
MAX_HEAD = 8192  # bytes of request line and headers the proxy reads before refusing


class IndexProxy:
    """A ``CONNECT``-only HTTPS proxy on a Unix socket that allows listed hosts on 443."""

    def __init__(self, allowlist: list[str], connect: Connector = connect_public) -> None:
        self.allowlist = allowlist
        self.connect = connect
        self.contacted: set[str] = set()
        self.denied: set[str] = set()
        self._dir = Path(tempfile.mkdtemp(prefix="forge-px-"))  # 0700: only Forge (and root)
        self.path = self._dir / "proxy.sock"
        proxy = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                proxy._handle(self.request)

        class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True

        self._server = Server(str(self.path), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> IndexProxy:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        shutil.rmtree(self._dir, ignore_errors=True)

    def _refuse(self, client: socket.socket, status: str, what: str) -> None:
        self.denied.add(what)
        try:
            client.sendall(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\n\r\n".encode())
        except OSError:
            pass  # the client already hung up; it was refused either way

    def _handle(self, client: socket.socket) -> None:
        client.settimeout(CLIENT_TIMEOUT)
        try:
            head = _read_head(client)
        except OSError as e:  # the client stalled or reset before finishing its request
            self.denied.add(f"incomplete request ({e.__class__.__name__})")
            return
        if not head:
            return
        if b"\r\n\r\n" not in head:
            self._refuse(client, "431 Request Header Fields Too Large",
                         f"request head over {MAX_HEAD} bytes")  # fmt: skip
            return
        match = _CONNECT.match(head)
        if match is None:
            first = head.split(b"\r\n", 1)[0][:80].decode("ascii", "replace")
            self._refuse(client, "405 Method Not Allowed", f"not CONNECT: {first}")
            return
        host, port = match[1].decode().lower(), int(match[2])
        if port != 443 or not host_allowed(host, self.allowlist):
            self._refuse(client, "403 Forbidden", f"{host}:{port}")
            return
        try:
            upstream = self.connect(host, port)
        except OSError as e:
            self._refuse(client, "502 Bad Gateway", f"{host}:{port} ({e.__class__.__name__})")
            return
        self.contacted.add(host)
        try:
            client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            rest = head.split(b"\r\n\r\n", 1)[1]
            if rest:
                upstream.sendall(rest)
        except OSError:  # either side hung up before the tunnel started
            upstream.close()
            return
        _relay(client, upstream)


def _read_head(client: socket.socket) -> bytes:
    """The request line and headers, up to ``MAX_HEAD`` bytes (empty if the client hung up
    first). The result may stop short of the blank line when the head is too large."""
    head = b""
    while b"\r\n\r\n" not in head and len(head) < MAX_HEAD:
        chunk = client.recv(4096)
        if not chunk:
            return b""
        head += chunk
    return head


def _relay(a: socket.socket, b: socket.socket) -> None:
    sel = selectors.DefaultSelector()
    for s in (a, b):
        s.setblocking(False)
        sel.register(s, selectors.EVENT_READ)
    peer = {a: b, b: a}
    try:
        while True:
            events = sel.select(timeout=120)
            if not events:
                return
            for key, _ in events:
                src = key.fileobj
                assert isinstance(src, socket.socket)  # noqa: S101 - registered above
                data = src.recv(65536)
                if not data:
                    return
                peer[src].setblocking(True)
                peer[src].sendall(data)
                peer[src].setblocking(False)
    except OSError:
        return
    finally:
        sel.close()
        for s in (a, b):
            s.close()


@contextmanager
def index_proxy(allowlist: list[str], connect: Connector = connect_public) -> Iterator[IndexProxy]:
    """Run an :class:`IndexProxy` for the duration of a setup step."""
    with IndexProxy(allowlist, connect) as proxy:
        yield proxy


def proxy_env() -> dict[str, str]:
    """Variables that point package managers at the relay inside the namespace."""
    url = f"http://127.0.0.1:{RELAY_PORT}"
    return {
        "HTTPS_PROXY": url, "https_proxy": url, "HTTP_PROXY": url, "http_proxy": url,
        "NO_PROXY": "", "no_proxy": "", "npm_config_proxy": url, "npm_config_https_proxy": url,
        "CARGO_HTTP_PROXY": url, "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    }  # fmt: skip
