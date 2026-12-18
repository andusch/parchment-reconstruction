"""The suite-wide network guard in ``conftest.py`` blocks real connect attempts.

Every test here runs with the autouse fixture active, as the whole suite does.
The denied cases use documentation addresses (RFC 5737, RFC 3849) and the
reserved ``.invalid`` TLD, so a failure of the guard still cannot reach a real
service.
"""

import shutil
import socket
import tempfile
import threading
from pathlib import Path

import pytest

from conftest import NetworkDeniedError, is_loopback_host

DENIED_IPV4 = "192.0.2.1"
DENIED_NAME = "prw-test-host.invalid"


def test_connect_to_a_non_loopback_address_is_denied_and_names_the_host() -> None:
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client,
        pytest.raises(NetworkDeniedError, match=DENIED_IPV4),
    ):
        client.connect((DENIED_IPV4, 9))


def test_connect_ex_to_a_non_loopback_address_is_denied() -> None:
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client,
        pytest.raises(NetworkDeniedError, match=DENIED_IPV4),
    ):
        client.connect_ex((DENIED_IPV4, 9))


def test_udp_sendto_a_non_loopback_address_is_denied() -> None:
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client,
        pytest.raises(NetworkDeniedError, match=DENIED_IPV4),
    ):
        client.sendto(b"x", (DENIED_IPV4, 9))


def test_create_connection_to_a_hostname_is_denied_before_resolution() -> None:
    with pytest.raises(NetworkDeniedError, match=DENIED_NAME):
        socket.create_connection((DENIED_NAME, 80), timeout=1)


def test_resolver_calls_for_a_non_loopback_name_are_denied() -> None:
    with pytest.raises(NetworkDeniedError, match=DENIED_NAME):
        socket.getaddrinfo(DENIED_NAME, 80)
    with pytest.raises(NetworkDeniedError, match=DENIED_NAME):
        socket.gethostbyname(DENIED_NAME)
    with pytest.raises(NetworkDeniedError, match=DENIED_NAME):
        socket.gethostbyname_ex(DENIED_NAME)


def test_the_denial_message_states_the_policy() -> None:
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client,
        pytest.raises(NetworkDeniedError) as info,
    ):
        client.connect((DENIED_IPV4, 9))
    message = str(info.value)
    assert "Network access denied in tests" in message
    assert "rule 5" in message


def test_tcp_loopback_connect_is_allowed() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        received: list[bytes] = []

        def serve() -> None:
            connection, _ = server.accept()
            with connection:
                received.append(connection.recv(5))
                connection.sendall(b"pong")

        worker = threading.Thread(target=serve)
        worker.start()
        with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
            client.sendall(b"ping!")
            assert client.recv(4) == b"pong"
        worker.join(timeout=5)
        assert received == [b"ping!"]


def test_localhost_name_resolves_and_connects() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        with socket.create_connection(("localhost", port), timeout=5):
            connection, _ = server.accept()
            connection.close()
    assert socket.gethostbyname("localhost").startswith("127.")


def test_udp_loopback_sendto_is_allowed() -> None:
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender,
    ):
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(5)
        sender.sendto(b"datagram", receiver.getsockname())
        assert receiver.recv(16) == b"datagram"


def test_unix_domain_sockets_are_not_network_sockets() -> None:
    if not hasattr(socket, "AF_UNIX"):
        pytest.skip("This platform has no AF_UNIX.")
    # macOS limits an AF_UNIX path to 104 bytes. pytest's tmp_path on a
    # GitHub runner is longer than that, so the socket file is created
    # under a short directory.
    directory = tempfile.mkdtemp(prefix="prw-nd-")
    path = str(Path(directory) / "s")
    try:
        with (
            socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server,
            socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client,
        ):
            server.bind(path)
            server.listen(1)
            client.connect(path)
            connection, _ = server.accept()
            connection.close()
    finally:
        shutil.rmtree(directory)


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "127.255.255.254",
        "::1",
        "::ffff:127.0.0.1",
        "localhost",
        "LOCALHOST.",
        b"127.0.0.1",
    ],
)
def test_loopback_hosts_are_recognised(host: str | bytes) -> None:
    assert is_loopback_host(host)


@pytest.mark.parametrize(
    "host",
    [
        None,
        "",
        "0.0.0.0",
        "192.0.2.1",
        "2001:db8::1",
        "::ffff:192.0.2.1",
        "169.254.169.254",
        "example.com",
        "localhost.example.com",
        "127.0.0.1.example.com",
        b"192.0.2.1",
    ],
)
def test_other_hosts_are_not_loopback(host: str | bytes | None) -> None:
    assert not is_loopback_host(host)
