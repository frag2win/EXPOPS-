import socket

import pytest

from run_windows import validate_local_bind_host


@pytest.mark.parametrize(
    ("addresses", "expected"),
    [
        (["127.0.0.1"], "127.0.0.1"),
        (["::1"], "::1"),
        (["127.0.0.1", "::1"], "127.0.0.1"),
    ],
)
def test_local_launcher_resolves_localhost_to_loopback_literal(
    monkeypatch, addresses, expected
):
    def getaddrinfo(host, port, *, type):
        assert host.casefold() == "localhost"
        assert port is None
        assert type == socket.SOCK_STREAM
        return [
            (socket.AF_INET6 if ":" in address else socket.AF_INET,
             socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 0))
            for address in addresses
        ]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

    assert validate_local_bind_host("LOCALHOST") == expected


@pytest.mark.parametrize(
    "addresses",
    [
        ["192.0.2.1"],
        ["127.0.0.1", "192.0.2.1"],
    ],
)
def test_local_launcher_rejects_localhost_with_non_loopback_resolution(
    monkeypatch, addresses
):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 0))
            for address in addresses
        ],
    )
    with pytest.raises(ValueError, match="loopback"):
        validate_local_bind_host("localhost")


def test_local_launcher_rejects_localhost_resolution_failure(monkeypatch):
    def fail_resolution(host, port, **kwargs):
        raise socket.gaierror("name resolution failed")

    monkeypatch.setattr(socket, "getaddrinfo", fail_resolution)

    with pytest.raises(ValueError, match="loopback"):
        validate_local_bind_host("localhost")


def test_local_launcher_rejects_empty_localhost_resolution(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **kwargs: [])

    with pytest.raises(ValueError, match="loopback"):
        validate_local_bind_host("localhost")


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.2", "::1"])
def test_local_launcher_accepts_direct_loopback_literals(host):
    assert validate_local_bind_host(host) == host


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.0.2.1", "2001:db8::1"])
def test_local_launcher_rejects_direct_non_loopback_literals(host):
    with pytest.raises(ValueError, match="loopback"):
        validate_local_bind_host(host)


@pytest.mark.parametrize(
    "host",
    ["localhost.attacker.invalid", "127.0.0.1.attacker.invalid", "attacker.invalid"],
)
def test_local_launcher_rejects_other_hostnames_without_resolution(host, monkeypatch):
    def unexpected_resolution(*args, **kwargs):
        raise AssertionError("non-localhost hostnames must not be resolved")

    monkeypatch.setattr(socket, "getaddrinfo", unexpected_resolution)

    with pytest.raises(ValueError, match="loopback"):
        validate_local_bind_host(host)
