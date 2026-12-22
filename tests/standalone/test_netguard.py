"""The network guard the clean venvs start with: refuses and logs connects, sends and lookups, only when asked."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tests.standalone.envs import NET_LOG_VAR, PROBES

ATTEMPTS = """
import socket
import netguard
for attempt in (
    lambda: socket.socket().connect(("127.0.0.1", 9)),
    lambda: socket.getaddrinfo("example.com", 443),
    lambda: socket.socket().connect_ex(("10.0.0.1", 80)),
    lambda: socket.gethostbyname("localhost"),
    lambda: socket.gethostbyname_ex("localhost"),
    lambda: socket.gethostbyaddr("127.0.0.1"),
    lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", 9)),
    lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", 0, ("127.0.0.1", 9)),
    lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendmsg([b"x"], [], 0, ("127.0.0.1", 9)),
):
    try:
        attempt()
    except OSError as error:
        print("refused" if "standalone check" in str(error) else "not guarded")
left, right = socket.socketpair()
left.sendmsg([b"x"])
print("unix ok" if left.family == socket.AF_UNIX and right.recv(1) == b"x" else "inet")
"""


def _run(env: dict[str, str]) -> list[str]:
    result = subprocess.run(
        [sys.executable, "-c", ATTEMPTS], env=env, cwd=PROBES, capture_output=True, text=True, check=True
    )
    return result.stdout.split("\n")[:-1]


def test_every_connect_send_and_lookup_is_refused_and_logged(tmp_path: Path) -> None:
    log = tmp_path / "network.log"
    env = {**os.environ, NET_LOG_VAR: str(log), "PYTHONPATH": str(PROBES)}

    assert _run(env) == ["refused"] * 9 + ["unix ok"]
    assert [line.split(" ", 1)[1] for line in log.read_text().splitlines()] == [
        "connect ('127.0.0.1', 9)",
        "lookup 'example.com'",
        "connect ('10.0.0.1', 80)",
        "lookup 'localhost'",
        "lookup 'localhost'",
        "lookup '127.0.0.1'",
        *["send ('127.0.0.1', 9)"] * 3,
    ]


def test_without_the_variable_the_guard_does_nothing() -> None:
    env = {key: value for key, value in os.environ.items() if key != NET_LOG_VAR}
    untouched = "import _socket, socket, netguard; print(socket.socket.connect is _socket.socket.connect)"
    result = subprocess.run([sys.executable, "-c", untouched], env=env, cwd=PROBES, capture_output=True, text=True)

    assert result.stdout == "True\n"
