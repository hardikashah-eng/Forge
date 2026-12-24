"""The setup proxy copes with clients that stall, hang up or send too much.

These drive ``netiso.IndexProxy`` directly over its Unix socket, with a stand-in for the
upstream connection, so they need no network namespace and run everywhere. Each case
records what the handler thread raised (socketserver would otherwise print it as a
traceback) and waits for the request to finish before checking.
"""

from __future__ import annotations

import socket
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from forge import netiso

CONNECT = b"CONNECT index.test:443 HTTP/1.1\r\nHost: index.test:443\r\n\r\n"


class Upstream:
    """A stand-in connector: each connection is one end of a socket pair."""

    def __init__(self, peer_gone: bool = False) -> None:
        self.peer_gone = peer_gone
        self.made: list[socket.socket] = []
        self.peers: list[socket.socket] = []

    def __call__(self, host: str, port: int) -> socket.socket:
        ours, theirs = socket.socketpair()
        self.made.append(ours)
        if self.peer_gone:
            theirs.close()
        else:
            self.peers.append(theirs)
        return ours

    def close(self) -> None:
        for s in self.made + self.peers:
            s.close()


class Watched:
    """A proxy whose handler errors are recorded and whose finished requests are counted."""

    def __init__(self, proxy: netiso.IndexProxy, monkeypatch: pytest.MonkeyPatch) -> None:
        self.proxy = proxy
        self.errors: list[str] = []
        self.done = threading.Semaphore(0)
        server: Any = proxy._server
        shutdown_request = server.shutdown_request

        def handle_error(request: Any, client_address: Any) -> None:
            self.errors.append(repr(sys.exc_info()[1]))

        def finished(request: Any) -> None:
            shutdown_request(request)
            self.done.release()

        monkeypatch.setattr(server, "handle_error", handle_error)
        monkeypatch.setattr(server, "shutdown_request", finished)

    def client(self) -> socket.socket:
        c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        c.settimeout(10)
        c.connect(str(self.proxy.path))
        return c

    def wait(self, seconds: float = 10) -> None:
        assert self.done.acquire(timeout=seconds), "the proxy never finished the request"


@contextmanager
def watched(
    monkeypatch: pytest.MonkeyPatch, upstream: Upstream, start: bool = True
) -> Iterator[Watched]:
    proxy = netiso.IndexProxy(["index.test"], upstream)
    w = Watched(proxy, monkeypatch)
    try:
        if start:
            with proxy:
                yield w
        else:
            yield w
    finally:
        upstream.close()


def _reply(c: socket.socket) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = c.recv(4096)
        if not chunk:
            break
        data += chunk
    return data.split(b"\r\n", 1)[0]


def test_an_oversized_request_head_is_refused_before_connecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upstream = Upstream()
    with watched(monkeypatch, upstream) as w:
        c = w.client()
        c.sendall(b"CONNECT index.test:443 HTTP/1.1\r\nX-Pad: " + b"a" * 10_000)
        assert _reply(c) == b"HTTP/1.1 431 Request Header Fields Too Large"
        w.wait()
        c.close()
        assert w.errors == []
        assert upstream.made == []  # nothing was opened for a request that was never whole
        assert w.proxy.contacted == set()
        assert w.proxy.denied == {f"request head over {netiso.MAX_HEAD} bytes"}


def test_a_client_that_never_finishes_its_request_is_recorded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(netiso, "CLIENT_TIMEOUT", 0.2)
    upstream = Upstream()
    with watched(monkeypatch, upstream) as w:
        c = w.client()
        c.sendall(b"CONNECT index.test:443 HTTP/1.1\r\n")  # and then nothing
        w.wait(seconds=5)
        c.close()
        assert w.errors == []
        assert upstream.made == []
        assert w.proxy.denied == {"incomplete request (TimeoutError)"}


def test_an_upstream_that_hangs_up_is_closed_without_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upstream = Upstream(peer_gone=True)
    with watched(monkeypatch, upstream) as w:
        c = w.client()
        c.sendall(CONNECT + b"client hello")  # bytes sent ahead of the 200 go upstream
        assert _reply(c) == b"HTTP/1.1 200 Connection established"
        w.wait()
        c.close()
        assert w.errors == []
        assert len(upstream.made) == 1 and upstream.made[0].fileno() == -1
        assert w.proxy.contacted == {"index.test"}


@pytest.mark.parametrize(
    "request_head",
    [b"GET http://index.test/ HTTP/1.1\r\n\r\n", b"CONNECT evil.test:443 HTTP/1.1\r\n\r\n"],
)
def test_a_refusal_to_a_client_that_already_left_is_still_recorded(
    monkeypatch: pytest.MonkeyPatch, request_head: bytes
) -> None:
    upstream = Upstream()
    with watched(monkeypatch, upstream, start=False) as w:
        c = w.client()  # queued by the listening socket; nothing is served yet
        c.sendall(request_head)
        c.close()
        with w.proxy:
            w.wait()
        assert w.errors == []
        assert upstream.made == []
        assert len(w.proxy.denied) == 1


def test_an_ordinary_tunnel_still_relays_both_ways(monkeypatch: pytest.MonkeyPatch) -> None:
    upstream = Upstream()
    with watched(monkeypatch, upstream) as w:
        c = w.client()
        c.sendall(CONNECT + b"early")
        assert _reply(c) == b"HTTP/1.1 200 Connection established"
        far = upstream.peers[0]
        far.settimeout(10)
        assert far.recv(5) == b"early"
        far.sendall(b"pong")
        assert c.recv(4) == b"pong"
        far.close()
        w.wait()
        c.close()
        assert w.errors == []
        assert w.proxy.contacted == {"index.test"} and w.proxy.denied == set()


def test_a_client_that_hangs_up_mid_request_is_dropped_quietly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upstream = Upstream()
    with watched(monkeypatch, upstream) as w:
        c = w.client()
        c.sendall(b"CONNECT index.test:443 HTTP/1.1\r\n")
        c.close()
        w.wait()
        assert w.errors == []
        assert upstream.made == []
        assert w.proxy.contacted == set() and w.proxy.denied == set()
