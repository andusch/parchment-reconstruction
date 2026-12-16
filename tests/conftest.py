"""Suite-wide test fixtures.

``deny_non_loopback_network`` runs for every test. AGENTS.md rule 5 says no
network or cloud call without explicit implementation approval, so a test
that would reach a non-loopback host fails with an error that names the host
instead of touching the network.

Scope of the guard:

- Python sockets in the pytest process: ``connect``, ``connect_ex`` and
  ``sendto`` on ``AF_INET`` and ``AF_INET6`` sockets, and the resolver calls
  ``getaddrinfo``, ``gethostbyname`` and ``gethostbyname_ex``.
- Loopback stays allowed: ``localhost``, ``127.0.0.0/8``, ``::1`` and
  ``::ffff:127.0.0.0/104``. ``AF_UNIX`` sockets are not network sockets and
  stay allowed.
- A child interpreter started with ``subprocess`` does not inherit the guard.
  A test that spawns one must not point it at a non-loopback host.

There is no opt-out marker. No existing test needs one. A later test that
must reach a non-loopback host is a rule 5 and rule 14 question and needs an
explicit decision first, not a marker.
"""

import ipaddress
import socket
from collections.abc import Callable, Iterator
from typing import Any

import pytest

LOOPBACK_NAMES = frozenset({"localhost"})


class NetworkDeniedError(RuntimeError):
    """A test tried to reach a non-loopback host."""


def is_loopback_host(host: str | bytes | None) -> bool:
    if host is None:
        return False
    text = host.decode("ascii", "replace") if isinstance(host, bytes) else host
    text = text.split("%", 1)[0].rstrip(".").lower()
    if text in LOOPBACK_NAMES:
        return True
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped.is_loopback
    return address.is_loopback


def _deny(host: object, operation: str) -> NetworkDeniedError:
    return NetworkDeniedError(
        f"Network access denied in tests: {operation} to non-loopback host "
        f"{host!r}. Only localhost, 127.0.0.0/8 and ::1 are allowed "
        "(AGENTS.md rule 5)."
    )


def _check_host(host: object, operation: str) -> None:
    if not isinstance(host, str | bytes | None) or not is_loopback_host(host):
        raise _deny(host, operation)


def _check_socket_address(sock: socket.socket, address: object, operation: str) -> None:
    if sock.family not in (socket.AF_INET, socket.AF_INET6):
        return
    host = address[0] if isinstance(address, tuple) and address else address
    _check_host(host, operation)


def _guard_connect(original: Callable[..., Any], operation: str) -> Callable[..., Any]:
    def guarded(self: socket.socket, address: object) -> Any:
        _check_socket_address(self, address, operation)
        return original(self, address)

    guarded.__name__ = original.__name__
    return guarded


def _guard_sendto(original: Callable[..., Any]) -> Callable[..., Any]:
    def guarded(self: socket.socket, data: Any, *args: Any) -> Any:
        _check_socket_address(self, args[-1] if args else None, "sendto")
        return original(self, data, *args)

    guarded.__name__ = original.__name__
    return guarded


def _guard_resolver(original: Callable[..., Any], operation: str) -> Callable[..., Any]:
    def guarded(host: object, *args: Any, **kwargs: Any) -> Any:
        _check_host(host, operation)
        return original(host, *args, **kwargs)

    guarded.__name__ = original.__name__
    return guarded


@pytest.fixture(autouse=True)
def deny_non_loopback_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(
            socket.socket, name, _guard_connect(getattr(socket.socket, name), name)
        )
    monkeypatch.setattr(socket.socket, "sendto", _guard_sendto(socket.socket.sendto))
    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex"):
        monkeypatch.setattr(socket, name, _guard_resolver(getattr(socket, name), name))
    yield
