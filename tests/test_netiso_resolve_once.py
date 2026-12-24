"""The setup proxy connects to the addresses it checked, never to a second resolution.

``netiso.connect_public`` refuses names that resolve to non-public addresses. It used to
check one resolution and then let ``socket.create_connection`` resolve the name again, so
a name that answered with a public address first and a loopback one next (DNS rebinding)
was connected to the loopback address. These tests stand in a resolver and a socket class
so no real network is used: "public" addresses are redirected to a local listener.
"""

from __future__ import annotations

import socket
from collections.abc import Iterator
from typing import Any

import pytest

from forge import netiso

# Global addresses (ipaddress says is_global) that the stand-in socket never really dials.
PUBLIC_A = "93.184.215.14"
PUBLIC_B = "93.184.215.15"
REAL_SOCKET = socket.socket

Info = tuple[Any, Any, int, str, tuple[str, int]]


def _info(address: str, port: int) -> Info:
    return (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, port))


@pytest.fixture
def listener() -> Iterator[int]:
    """A loopback listener: where "public" connections really land, and the rebind target."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(8)
    try:
        yield int(server.getsockname()[1])
    finally:
        server.close()


class _World:
    """A stand-in resolver and socket class, recording what was resolved and dialled."""

    def __init__(self, answers: list[list[str]], listen_port: int, refuse: set[str]) -> None:
        self.answers = answers
        self.listen_port = listen_port
        self.refuse = refuse
        self.lookups = 0
        self.dialled: list[str] = []

    def getaddrinfo(self, host: str, port: int, *args: Any, **kwargs: Any) -> list[Info]:
        answer = self.answers[min(self.lookups, len(self.answers) - 1)]
        self.lookups += 1
        return [_info(a, port) for a in answer]

    def socket_class(self) -> type[socket.socket]:
        world = self

        class Recording(socket.socket):
            def connect(self, address: Any) -> None:
                if not isinstance(address, tuple):  # the proxy's Unix socket
                    super().connect(address)
                    return
                world.dialled.append(str(address[0]))
                if address[0] in world.refuse:
                    raise ConnectionRefusedError(f"{address[0]} refused")
                if address[0] in (PUBLIC_A, PUBLIC_B):  # stand-in for the public server
                    address = ("127.0.0.1", world.listen_port)
                elif address[0] != "127.0.0.1":  # never dial anything real
                    raise ConnectionRefusedError(f"{address[0]} is not dialled in tests")
                super().connect(address)

        return Recording


def _install(
    monkeypatch: pytest.MonkeyPatch,
    answers: list[list[str]],
    listen_port: int,
    refuse: frozenset[str] = frozenset(),
) -> _World:
    world = _World(answers, listen_port, set(refuse))
    # Patch the socket module itself, so socket.create_connection would see them too.
    monkeypatch.setattr(socket, "getaddrinfo", world.getaddrinfo)
    monkeypatch.setattr(socket, "socket", world.socket_class())
    return world


def test_a_name_that_rebinds_to_loopback_is_never_dialled_on_loopback(
    monkeypatch: pytest.MonkeyPatch, listener: int
) -> None:
    world = _install(monkeypatch, [[PUBLIC_A], ["127.0.0.1"]], listener)
    sock = netiso.connect_public("index.test", listener)
    try:
        assert world.dialled == [PUBLIC_A]
        assert world.lookups == 1
    finally:
        sock.close()


def test_a_rebind_to_the_metadata_service_is_never_dialled(
    monkeypatch: pytest.MonkeyPatch, listener: int
) -> None:
    metadata = ".".join(["169", "254", "169", "254"])
    world = _install(monkeypatch, [[PUBLIC_A], [metadata]], listener)
    netiso.connect_public("index.test", listener).close()
    assert metadata not in world.dialled


def test_each_checked_address_is_tried_in_order(
    monkeypatch: pytest.MonkeyPatch, listener: int
) -> None:
    world = _install(monkeypatch, [[PUBLIC_A, PUBLIC_B]], listener, frozenset({PUBLIC_A}))
    sock = netiso.connect_public("index.test", listener)
    try:
        assert world.dialled == [PUBLIC_A, PUBLIC_B]
        assert sock.gettimeout() == 15
    finally:
        sock.close()


def test_every_address_refused_raises_the_last_error(
    monkeypatch: pytest.MonkeyPatch, listener: int
) -> None:
    refused = frozenset({PUBLIC_A, PUBLIC_B})
    world = _install(monkeypatch, [[PUBLIC_A, PUBLIC_B]], listener, refused)
    with pytest.raises(ConnectionRefusedError, match=PUBLIC_B):
        netiso.connect_public("index.test", listener)
    assert world.dialled == [PUBLIC_A, PUBLIC_B]


def test_a_private_address_anywhere_in_the_answer_dials_nothing(
    monkeypatch: pytest.MonkeyPatch, listener: int
) -> None:
    world = _install(monkeypatch, [[PUBLIC_A, "10.0.0.7"]], listener)
    with pytest.raises(PermissionError, match="10.0.0.7"):
        netiso.connect_public("index.test", listener)
    assert world.dialled == []


def test_an_empty_answer_is_an_error_not_a_connection(
    monkeypatch: pytest.MonkeyPatch, listener: int
) -> None:
    world = _install(monkeypatch, [[]], listener)
    with pytest.raises(OSError, match="no address"):
        netiso.connect_public("index.test", listener)
    assert world.dialled == []


def test_the_proxy_relays_to_the_checked_address(
    monkeypatch: pytest.MonkeyPatch, listener: int
) -> None:
    """End to end through IndexProxy's default connector: the tunnel opens to the address
    that was checked, though the name now answers with loopback."""
    world = _install(monkeypatch, [[PUBLIC_A], ["127.0.0.1"]], listener)

    def connect(host: str, port: int) -> socket.socket:
        return netiso.connect_public(host, listener)  # the listener stands in for 443

    with netiso.index_proxy(["index.test"], connect) as proxy:
        client = REAL_SOCKET(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            client.settimeout(10)
            client.connect(str(proxy.path))
            client.sendall(b"CONNECT index.test:443 HTTP/1.1\r\nHost: index.test\r\n\r\n")
            reply = client.recv(1024)
        finally:
            client.close()
    assert reply.startswith(b"HTTP/1.1 200")
    assert world.dialled == [PUBLIC_A]
    assert proxy.contacted == {"index.test"}
