"""The setup relay in ``forge.netshim`` passes a half-close on instead of hanging up.

A client that sends its request and then shuts down only its write side (``nc -N``, or
``shutdown(SHUT_WR)`` after the request) still expects the reply. The relay used to tear
both directions down as soon as either one ended, so that client got nothing back.
"""

from __future__ import annotations

import queue
import socket
import subprocess
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from shutil import which

import pytest

from forge import netiso, netshim

Server = Callable[[socket.socket], bytes]


@pytest.fixture
def unix_path(tmp_path: Path) -> Iterator[str]:
    yield str(tmp_path / "up.sock")


def _upstream(path: str, serve: Server) -> queue.Queue[bytes]:
    """A one-connection Unix server; what ``serve`` returns lands in the queue."""
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(path)
    listener.listen(1)
    result: queue.Queue[bytes] = queue.Queue()

    def run() -> None:
        conn, _ = listener.accept()
        listener.close()
        conn.settimeout(10)
        try:
            result.put(serve(conn))
        except OSError:
            result.put(b"<error>")
        finally:
            conn.close()

    threading.Thread(target=run, daemon=True).start()
    return result


def _read_all(s: socket.socket) -> bytes:
    data = b""
    try:
        while chunk := s.recv(4096):
            data += chunk
    except OSError:
        pass
    return data


@pytest.fixture
def relay_port() -> Iterator[Callable[[str], int]]:
    """Start relays on free ports; their listeners close when the test ends."""
    listeners: list[socket.socket] = []

    def start(path: str) -> int:
        listeners.append(netshim.start_relay(0, path))
        port: int = listeners[-1].getsockname()[1]
        return port

    yield start
    for listener in listeners:
        listener.close()


def _connect(port: int) -> socket.socket:
    return socket.create_connection(("127.0.0.1", port), timeout=10)


def test_client_half_close_still_gets_the_reply(
    unix_path: str, relay_port: Callable[[str], int]
) -> None:
    def serve(conn: socket.socket) -> bytes:
        request = _read_all(conn)  # the request ends at the client's half-close
        conn.sendall(b"reply to " + request)
        return request

    seen = _upstream(unix_path, serve)
    with _connect(relay_port(unix_path)) as client:
        client.sendall(b"GET")
        client.shutdown(socket.SHUT_WR)
        assert _read_all(client) == b"reply to GET"
    assert seen.get(timeout=10) == b"GET"


def test_upstream_half_close_still_gets_the_client_data(
    unix_path: str, relay_port: Callable[[str], int]
) -> None:
    def serve(conn: socket.socket) -> bytes:
        conn.sendall(b"banner")
        conn.shutdown(socket.SHUT_WR)
        return _read_all(conn)

    seen = _upstream(unix_path, serve)
    with _connect(relay_port(unix_path)) as client:
        assert _read_all(client) == b"banner"
        try:
            client.sendall(b"late data")
            client.shutdown(socket.SHUT_WR)
        except OSError:
            pass
    assert seen.get(timeout=10) == b"late data"


def test_plain_request_and_close_still_work(
    unix_path: str, relay_port: Callable[[str], int]
) -> None:
    def serve(conn: socket.socket) -> bytes:
        request = conn.recv(4096)
        conn.sendall(b"ok")
        return request

    seen = _upstream(unix_path, serve)
    with _connect(relay_port(unix_path)) as client:
        client.sendall(b"ping")
        assert _read_all(client) == b"ok"  # upstream's close ends the client's read
    assert seen.get(timeout=10) == b"ping"


def test_relay_connection_closes_both_sockets_when_done() -> None:
    client, client_peer = socket.socketpair()
    upstream, upstream_peer = socket.socketpair()
    with client_peer, upstream_peer:
        worker = threading.Thread(target=netshim._relay_connection, args=(client, upstream))
        worker.start()
        client_peer.sendall(b"req")
        client_peer.shutdown(socket.SHUT_WR)
        assert _read_all(upstream_peer) == b"req"
        upstream_peer.sendall(b"resp")
        upstream_peer.shutdown(socket.SHUT_WR)
        assert _read_all(client_peer) == b"resp"
        worker.join(timeout=10)
        assert not worker.is_alive()
    assert client.fileno() == -1
    assert upstream.fileno() == -1


def test_refused_connect_reaches_a_half_closing_client(
    relay_port: Callable[[str], int], monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_network(host: str, port: int) -> socket.socket:
        raise AssertionError(f"tried to connect to {host}:{port}")

    with netiso.index_proxy([], no_network) as proxy:
        refuse = proxy._refuse

        def refuse_after_half_close(client: socket.socket, status: str, what: str) -> None:
            # Answer only once the client's half-close has come through, as a slow
            # upstream would; without this the order would be a race.
            client.recv(1, socket.MSG_PEEK)
            refuse(client, status, what)

        monkeypatch.setattr(proxy, "_refuse", refuse_after_half_close)
        with _connect(relay_port(str(proxy.path))) as client:
            client.sendall(b"CONNECT blocked.example:443 HTTP/1.1\r\n\r\n")
            client.shutdown(socket.SHUT_WR)
            assert _read_all(client).startswith(b"HTTP/1.1 403 Forbidden\r\n")
    assert proxy.denied == {"blocked.example:443"}


@pytest.mark.skipif(which("nc") is None, reason="needs nc")
def test_nc_dash_n_gets_the_reply(unix_path: str, relay_port: Callable[[str], int]) -> None:
    if b"-N" not in subprocess.run(["nc", "-h"], capture_output=True).stderr:  # noqa: S607
        pytest.skip("this nc has no -N")

    def serve(conn: socket.socket) -> bytes:
        request = _read_all(conn)
        conn.sendall(b"pong")
        return request

    seen = _upstream(unix_path, serve)
    port = relay_port(unix_path)
    out = subprocess.run(  # noqa: S603
        ["nc", "-N", "127.0.0.1", str(port)],  # noqa: S607
        input=b"ping",
        capture_output=True,
        timeout=10,
    )
    assert out.stdout == b"pong"
    assert seen.get(timeout=10) == b"ping"
