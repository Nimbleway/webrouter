"""What the isolation contract runs against: a pool of shared routers, one per credential set, and the calling keys.

:class:`RouterPool` is the shape the contract needs from a pool. :class:`ReferencePool` is the smallest one that
keeps the contract: a lease pins the router current when it was taken, a rotation builds a new router for the new
credentials and sends every later lease there, and the old router's credentials may be revoked once its last lease
ends. Another pool runs the same tests once it is added to ``POOLS`` in this folder's conftest.

A :class:`Grant` is one caller's key: the credential set its calls use and the backends it may reach. Its
permissions are held with :func:`~web_router.routing.attempt_hooks` around each call, never on the shared router.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from typing import Generic, Protocol, TypeVar

from web_router.routing import Attempt

R = TypeVar("R")
R_co = TypeVar("R_co", covariant=True)

Keys = Mapping[str, str]
"""One credential set's version: the key it holds for each backend, by backend name."""

RouterFactory = Callable[[Keys], R]
"""Builds a router that sends ``Keys`` and reads nothing from the environment."""


@dataclass(frozen=True)
class Grant:
    """One caller's key: who it is, which credential set its calls use, and which backends it may reach."""

    key: str
    credential_set: str
    providers: frozenset[str]

    def admit(self, attempt: Attempt) -> bool:
        """The ``admit`` hook its calls run under: only its own backends."""
        return attempt.provider in self.providers


class RouterPool(Protocol[R_co]):
    """What the contract needs from a pool."""

    def lease(self, credential_set: str) -> AbstractContextManager[R_co]:
        """The set's current router, held for the block: a rotation during it does not change it."""
        ...

    def rotate(self, credential_set: str, keys: Keys) -> threading.Event:
        """Send every later lease to a router holding ``keys``; the event is set once the old one has no lease."""
        ...


@dataclass
class _Version(Generic[R]):
    router: R
    leases: int = 0
    drained: threading.Event | None = None
    """Set when this version is retired, and fired once its last lease ends."""


class ReferencePool(Generic[R]):
    """The smallest pool that keeps the contract: one router per credential set, leases counted per version."""

    def __init__(self, credentials: Mapping[str, Keys], factory: RouterFactory[R]) -> None:
        self._factory = factory
        self._lock = threading.Lock()
        self._current: dict[str, _Version[R]] = {name: _Version(factory(keys)) for name, keys in credentials.items()}

    @contextmanager
    def lease(self, credential_set: str) -> Iterator[R]:
        with self._lock:
            version = self._current[credential_set]
            version.leases += 1
        try:
            yield version.router
        finally:
            with self._lock:
                version.leases -= 1
                if version.drained is not None and version.leases == 0:
                    version.drained.set()

    def rotate(self, credential_set: str, keys: Keys) -> threading.Event:
        fresh = _Version(self._factory(keys))
        drained = threading.Event()
        with self._lock:
            old = self._current[credential_set]
            old.drained = drained
            self._current[credential_set] = fresh
            if old.leases == 0:
                drained.set()
        return drained
