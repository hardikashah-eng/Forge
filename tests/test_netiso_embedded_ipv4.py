"""The setup proxy judges the IPv4 address inside an IPv6 one (FRG-17 follow-up).

``ipaddress`` calls NAT64 ``64:ff9b::7f00:1`` and IPv4-compatible ``::7f00:1`` global, so
a name resolving to one passed the proxy's "public addresses only" check though it carries
127.0.0.1 (or a metadata or private address) inside.
"""

from __future__ import annotations

import ipaddress
import socket
from typing import Any

import pytest

from forge import netiso


def _ip(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    return ipaddress.ip_address(text)


@pytest.mark.parametrize(
    "text",
    [
        "64:ff9b::7f00:1",  # NAT64 of 127.0.0.1
        "64:ff9b::a9fe:a9fe",  # NAT64 of 169.254.169.254 (cloud metadata)
        "64:ff9b::a00:1",  # NAT64 of 10.0.0.1
        "64:ff9b::c0a8:101",  # NAT64 of 192.168.1.1
        "64:ff9b::6440:1",  # NAT64 of 100.64.0.1 (shared address space)
        "::7f00:1",  # IPv4-compatible 127.0.0.1
        "::808:808",  # IPv4-compatible, even of a public address
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "::1",
        "::",
        "127.0.0.1",
        "10.1.2.3",
        "fd00::1",
        "fe80::1",
    ],
)
def test_addresses_carrying_a_non_public_ipv4_address_are_not_public(text: str) -> None:
    assert not netiso.is_public_address(_ip(text))


@pytest.mark.parametrize(
    "text",
    [
        "64:ff9b::808:808",  # NAT64 of 8.8.8.8: what DNS64 hands an IPv6-only runner
        "::ffff:8.8.8.8",
        "8.8.8.8",
        "2606:4700:4700::1111",
    ],
)
def test_public_addresses_stay_public(text: str) -> None:
    assert netiso.is_public_address(_ip(text))


def _resolves_to(monkeypatch: pytest.MonkeyPatch, *addresses: str) -> None:
    def getaddrinfo(host: str, port: int, *args: Any, **kwargs: Any) -> list[Any]:
        infos: list[Any] = []
        for text in addresses:
            if ":" in text:
                infos.append((socket.AF_INET6, socket.SOCK_STREAM, 6, "", (text, port, 0, 0)))
            else:
                infos.append((socket.AF_INET, socket.SOCK_STREAM, 6, "", (text, port)))
        return infos

    def no_connection(*args: Any, **kwargs: Any) -> socket.socket:
        raise AssertionError("connected to an address the proxy should have refused")

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket, "create_connection", no_connection)


@pytest.mark.parametrize("text", ["64:ff9b::7f00:1", "64:ff9b::a9fe:a9fe", "::7f00:1"])
def test_proxy_refuses_names_resolving_to_embedded_private_addresses(
    monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    _resolves_to(monkeypatch, text)
    with pytest.raises(PermissionError, match="non-public"):
        netiso.connect_public("index.test", 443)


def test_one_embedded_private_address_refuses_the_name(monkeypatch: pytest.MonkeyPatch) -> None:
    _resolves_to(monkeypatch, "151.101.0.223", "64:ff9b::a9fe:a9fe")
    with pytest.raises(PermissionError, match="64:ff9b::a9fe:a9fe"):
        netiso.connect_public("index.test", 443)
