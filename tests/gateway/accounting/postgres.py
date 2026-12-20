"""Find a PostgreSQL server for the accounting tests, or say why there is none.

In order: ``WEBROUTER_TEST_POSTGRES_URL`` names a server to use; otherwise a
throwaway container is started when ``WEBROUTER_TEST_POSTGRES=docker`` is set or
when running in CI (``CI`` set, as GitHub Actions does) with Docker available.
With neither, the PostgreSQL tests skip. A container that CI cannot start fails
the run instead, so CI never loses the PostgreSQL half without saying so.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from tests.gateway.accounting.db import connect_postgres

URL_VARIABLE = "WEBROUTER_TEST_POSTGRES_URL"
IMAGE = "postgres:17-alpine"
_PASSWORD = "accounting-tests"  # a throwaway container bound to 127.0.0.1 only


class Unavailable(Exception):
    """No server, and nothing asked for one: the tests skip with this reason."""


def _wants_container() -> bool:
    return os.environ.get("WEBROUTER_TEST_POSTGRES") == "docker" or bool(os.environ.get("CI"))


def _docker_ready() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True, check=False).returncode == 0


def _docker(*args: str) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, check=True, timeout=300)
    return done.stdout.strip()


def _wait_until_accepting(url: str, deadline: float) -> None:
    import pg8000.dbapi

    while True:
        try:
            connect_postgres(url, "public").close()
            return
        except (pg8000.dbapi.InterfaceError, pg8000.dbapi.DatabaseError, OSError):
            if time.monotonic() > deadline:
                raise
            time.sleep(0.5)


@contextmanager
def _container() -> Iterator[str]:
    container = _docker(
        "run", "-d", "--rm", "-e", f"POSTGRES_PASSWORD={_PASSWORD}", "-p", "127.0.0.1::5432",
        IMAGE, "-c", "max_connections=300",
    )  # fmt: skip
    try:
        port = _docker("port", container, "5432/tcp").splitlines()[0].rsplit(":", 1)[1]
        url = f"postgresql://postgres:{_PASSWORD}@127.0.0.1:{port}/postgres"
        _wait_until_accepting(url, time.monotonic() + 60)
        yield url
    finally:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True, check=False)


@contextmanager
def server() -> Iterator[str]:
    """Yield a server URL for the test session, or raise ``Unavailable``."""
    url = os.environ.get(URL_VARIABLE)
    if url:
        yield url
        return
    if not _wants_container():
        raise Unavailable(f"set {URL_VARIABLE}, or WEBROUTER_TEST_POSTGRES=docker to start a container")
    if not _docker_ready():
        raise Unavailable("a PostgreSQL container was asked for, but Docker is not available")
    with _container() as started:
        yield started


@contextmanager
def scratch_schema(url: str, prefix: str) -> Iterator[str]:
    """Create an empty schema, yield its name, and drop it on the way out, even when setup inside fails.

    Close every connection that uses the schema before leaving the block, so the
    drop does not wait on their locks.
    """
    name = f"{prefix}_{uuid.uuid4().hex[:12]}"
    admin = connect_postgres(url, "public")
    try:
        admin.execute(f'CREATE SCHEMA "{name}"')
        admin.commit()
        try:
            yield name
        finally:
            admin.execute(f'DROP SCHEMA "{name}" CASCADE')
            admin.commit()
    finally:
        admin.close()
