"""What the router-plugin tests share: plugins as another package writes them, and entry points that find them.

``Tiny`` imports nothing of web-router, as a plugin must not. ``WireDataDriven`` is the built-in data-driven router
behind the wire format, the shape it takes once it ships as a plugin, to show the wire carries what it reads.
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


class WireDataDriven:
    """The data-driven router as a plugin: wire JSON in, wire JSON out, its attributes as ``describe()``."""

    def __init__(self, **config: Any) -> None:
        from web_router.routing.data_driven import DataDrivenRouter

        self.router = DataDrivenRouter(**config)

    def describe(self) -> dict[str, Any]:
        costs = [
            {"method": m, "provider": p, "mode": mode, "usd": usd}
            for (m, p, mode), usd in self.router.measured_costs.items()
        ]
        modes = {name: list(ids) for name, ids in self.router.extra_modes.items()}
        return {
            "schema": 1,
            "version": self.router.version,
            "route_tools": list(self.router.route_tools),
            "route_modes": self.router.route_modes,
            "extra_modes": modes,
            "measured_costs": costs,
        }

    def route(self, request: dict[str, Any]) -> dict[str, Any]:
        from web_router.routing.wire import decision_to_wire, request_from_wire

        return decision_to_wire(self.router.route(request_from_wire(request)))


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
