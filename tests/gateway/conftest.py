"""One PostgreSQL server per test session, shared by every Gateway suite that asks for ``postgres_url``."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.gateway.postgres import session_server


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    yield from session_server()
