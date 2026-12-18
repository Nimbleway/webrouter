"""Fixtures for the fake vendor's own tests: two vendors' worth of providers, keys that are not secrets, no network."""

from __future__ import annotations

import socket
from collections.abc import Iterator
from typing import Any

import pytest
from tests.fixtures.fake_provider import FakeVendor

from web_router import AsyncWebRouter, WebRouter
from web_router.providers.base import Job

KEYS = {"test-key-a": "acct-a", "test-key-b": "acct-b"}
"""Made-up keys and the aliases the ledger books them under: an assertion that a key never shows reads these."""
CHAIN = ["vendor-a", "vendor-b"]


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Make any connect or DNS lookup fail the test, and yield every one attempted: it must stay empty."""
    attempts: list[Any] = []

    def refuse(*args: Any, **kwargs: Any) -> Any:
        attempts.append(args)
        raise AssertionError(f"the fake vendor tried the network: {args!r}")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    return attempts


@pytest.fixture(autouse=True)
def quick_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Poll a running job at once: the fake's jobs end after a set number of polls, not after a time."""
    monkeypatch.setattr(Job, "poll_interval", 0.0)


@pytest.fixture
def keys() -> dict[str, str]:
    """:data:`KEYS`, for a test asserting that none of them shows anywhere."""
    return KEYS


@pytest.fixture
def vendor() -> Iterator[FakeVendor]:
    """A fake vendor behind ``vendor-a`` and ``vendor-b``, registered for every method for the test."""
    fake = FakeVendor(KEYS)
    with fake.installed(*CHAIN):
        yield fake


@pytest.fixture
def config(vendor: FakeVendor) -> dict[str, dict[str, Any]]:
    """``auto`` trying ``vendor-a`` then ``vendor-b``, each with its own key."""
    config: dict[str, dict[str, Any]] = {"auto": {"chain": CHAIN}}
    config.update({name: {"api_key": key} for name, key in zip(CHAIN, KEYS, strict=True)})
    return config


@pytest.fixture
def router(config: dict[str, dict[str, Any]]) -> WebRouter:
    """A sync router over :func:`config`, reading no environment."""
    return WebRouter(provider_config=config, use_environment=False)


@pytest.fixture
def arouter(config: dict[str, dict[str, Any]]) -> AsyncWebRouter:
    """An async router over :func:`config`, reading no environment."""
    return AsyncWebRouter(provider_config=config, use_environment=False)
