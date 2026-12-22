"""Every built-in store, sync and async, as a fixture."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.cache._stores import ASYNC_STORES, SYNC_STORES, Clock


@pytest.fixture(params=sorted(SYNC_STORES))
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Any:
    return SYNC_STORES[request.param](tmp_path, Clock())


@pytest.fixture(params=sorted(ASYNC_STORES))
def async_store(request: pytest.FixtureRequest, tmp_path: Path) -> Any:
    return ASYNC_STORES[request.param](tmp_path, Clock())
