"""Alerts on migrated SQLite and PostgreSQL ledgers, posted to a sink on loopback."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.gateway.accounting.conftest import store
from tests.gateway.notifications.sink import Sink, serving

__all__ = ["store"]


@pytest.fixture
def sink() -> Iterator[Sink]:
    with serving() as running:
        yield running
