"""Find a PostgreSQL server for every Gateway test suite (storage, accounting), or say why there is none.

In order: ``WEBROUTER_TEST_POSTGRES_URL`` names a server to use; otherwise a
throwaway container is started when ``WEBROUTER_TEST_POSTGRES=docker`` is set or
when running in CI (``CI`` set, as GitHub Actions does). With neither, the
PostgreSQL tests skip. Once a container is asked for, missing Docker or a
container that does not start fails the run, so CI never loses the PostgreSQL
half without saying so.

A server of your own must be PostgreSQL 13 or newer (``DROP DATABASE ... WITH (FORCE)``), and
``engine`` passes no TLS settings, so leave ``sslmode`` off the URL.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from web_router_gateway.storage.url import normalize

URL_VARIABLE = "WEBROUTER_TEST_POSTGRES_URL"
IMAGE = "postgres:16-alpine"
_PASSWORD = "gateway-tests"  # a throwaway container bound to 127.0.0.1 only


class Unavailable(Exception):
    """No server, and nothing asked for one: the tests skip with this reason."""


class Required(Exception):
    """A server was asked for but cannot run: the tests fail with this reason."""


def engine(url: str) -> Engine:
    """An engine with no pool, so every connection is a database connection of its own."""
    return create_engine(normalize(url), poolclass=NullPool)


def _wants_container() -> bool:
    return os.environ.get("WEBROUTER_TEST_POSTGRES") == "docker" or bool(os.environ.get("CI"))


def _docker_ready() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        done = subprocess.run(["docker", "info"], capture_output=True, check=False, timeout=60)
    except subprocess.TimeoutExpired:
        return False
    return done.returncode == 0


def _docker(*args: str) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, check=True, timeout=300)
    return done.stdout.strip()


def retry_connect(probe: Callable[[], None], deadline: float) -> None:
    """Call ``probe`` until it connects; past ``deadline``, its last error propagates."""
    while True:
        try:
            probe()
            return
        except (DBAPIError, OSError):
            if time.monotonic() > deadline:
                raise
        time.sleep(0.5)


def _wait_until_accepting(url: str, deadline: float) -> None:
    probe = engine(url)
    try:
        retry_connect(lambda: probe.connect().close(), deadline)
    finally:
        probe.dispose()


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
    """Yield a server URL for the test session, or raise ``Unavailable`` or ``Required``."""
    url = os.environ.get(URL_VARIABLE)
    if url:
        yield url
        return
    if not _wants_container():
        raise Unavailable(f"set {URL_VARIABLE}, or WEBROUTER_TEST_POSTGRES=docker to start a container")
    if not _docker_ready():
        raise Required(f"a PostgreSQL container was asked for, but Docker is not available; set {URL_VARIABLE}")
    with _container() as started:
        yield started


def session_server() -> Iterator[str]:
    """Body of a session fixture: yield a server URL, skip on ``Unavailable``, fail on ``Required``."""
    with ExitStack() as stack:
        try:
            url = stack.enter_context(server())
        except Unavailable as reason:
            pytest.skip(f"PostgreSQL tests skipped: {reason}")
        except Required as reason:
            pytest.fail(f"PostgreSQL tests cannot run: {reason}", pytrace=False)
        yield url


@contextmanager
def scratch_database(url: str, prefix: str) -> Iterator[str]:
    """Create an empty database, yield its URL, and drop it on the way out, even when setup inside fails."""
    name = f"{prefix}_{uuid.uuid4().hex[:12]}"
    admin = engine(url).execution_options(isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        try:
            yield make_url(url).set(database=name).render_as_string(hide_password=False)
        finally:
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()
