"""What the router-plugin tests share: plugins as another package writes them, and entry points that find them.

``Tiny`` imports nothing of web-router, as a plugin must not.
"""

from __future__ import annotations

from collections.abc import Iterator
from importlib import metadata
from types import SimpleNamespace
from typing import Any

import pytest

GROUP = "webrouter.routers"
NAME = "tiny-plugin"


class Tiny:
    """A plugin router: search first, its first offered search candidate tried first."""

    def __init__(self, *, first: str = "search", version: str = "1.0.0", **extras: Any) -> None:
        self.first, self.version, self.extras = first, version, extras
        self.closed = 0
        self.seen: list[dict[str, Any]] = []

    def describe(self) -> dict[str, Any]:
        return {"schema": 1, "version": self.version, **self.extras}

    def route(self, request: dict[str, Any]) -> dict[str, Any]:
        self.seen.append(request)
        offered = [c["id"] for c in request["candidates"] if c["tool"] == self.first]
        return {"schema": 1, "tools": [self.first], "attempts": offered[:1], "reason": "tiny"}

    def close(self) -> None:
        self.closed += 1


def broken(**config: Any) -> Tiny:
    """A plugin factory that fails, echoing its config in the message as careless code does."""
    raise RuntimeError(f"cannot start with {config}")


def entry(name: str, value: str) -> metadata.EntryPoint:
    return metadata.EntryPoint(name=name, value=value, group=GROUP)


class PackagedEntry:
    """An entry point as an installed package carries it: with the package's metadata on ``dist``."""

    def __init__(self, name: str, value: str, package: str) -> None:
        self.name, self.value, self.group = name, value, GROUP
        self.dist = SimpleNamespace(name=package, version="1.0")

    def load(self) -> Any:
        return entry(self.name, self.value).load()


@pytest.fixture(name="installed")
def installed_fixture(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[metadata.EntryPoint]]:
    """The entry points installed packages register, empty until the test appends to it."""
    entries: list[metadata.EntryPoint] = []

    def entry_points(*, group: str) -> list[metadata.EntryPoint]:
        return [e for e in entries if e.group == group]

    monkeypatch.setattr("web_router.routing.plugins.metadata.entry_points", entry_points)
    yield entries
