"""A reference-counted pool of routers, one per credential set version, lane and routing profile.

Each lease resolves its credential set afresh. When a secret has changed, the set's version goes up: new leases
get a new router while running calls keep theirs. A retired router goes to ``retire`` (which closes it) once its
last lease ends; its credentials may then be revoked. At most ``cap`` routers are pooled; past it the least
recently used idle one is retired, and a pool whose every router is leased refuses a new one.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Generic, TypeVar

from web_router_gateway.constants_providers import MSG_CLOSE_FAILED, MSG_POOL_CLOSED, MSG_POOL_FULL, POOL_CAP
from web_router_gateway.providers.errors import PoolClosedError, PoolFullError
from web_router_gateway.providers.keys import PoolEntry, PoolKey, Resolved, Route

R = TypeVar("R")
S = TypeVar("S", bound=Resolved)
_log = logging.getLogger(__name__)


class RouterPool(Generic[R, S]):
    """Leases routers built by ``build`` for credential sets read by ``resolve``; see the module docstring.

    ``check`` refuses a route before any secret is read. Safe to share between threads and asyncio tasks: one lock is
    held across a lease's secret read and router build, a fraction of a millisecond the Gateway's one event loop never
    waits on elsewhere, and released before any router is closed. ``resolve`` and ``build`` must not use the pool.
    """

    def __init__(
        self,
        resolve: Callable[[str], S],
        build: Callable[[PoolKey, S], R],
        retire: Callable[[R], object],
        *,
        check: Callable[[Route], None] | None = None,
        cap: int = POOL_CAP,
    ) -> None:
        self._resolve, self._build, self._retire, self._check, self._cap = resolve, build, retire, check, cap
        self._lock = threading.Lock()
        self._versions: dict[str, tuple[str, int]] = {}
        """Per set: the fingerprint last read, and its version."""
        self._entries: dict[PoolKey, PoolEntry[R]] = {}
        self._drains: dict[str, threading.Event] = {}
        """Per set: set once no lease holds a router older than the set's current version."""
        self._clock = 0
        self._closed = False

    @contextmanager
    def lease(self, route: Route) -> Iterator[R]:
        """The router for ``route`` at its set's current version, held for the block.

        Raises:
            CredentialError: when the route or its credential set cannot be resolved; nothing is built or sent.
            PoolFullError: when the pool is at its cap and every router in it is leased.
        """
        if self._check is not None:
            self._check(route)
        dead: list[R] = []
        try:
            with self._lock:
                key, entry = self._acquire(route, dead)
        finally:
            self._close(dead)
        try:
            yield entry.router
        finally:
            self._release(key, entry)

    def refresh(self, set_id: str) -> threading.Event:
        """Read ``set_id`` now. The event is set once no lease holds a router of an older version than this one."""
        dead: list[R] = []
        try:
            with self._lock:
                self._read(set_id, dead)
                return self._drains[set_id]  # every read set settles a drain event
        finally:
            self._close(dead)

    def close(self) -> None:
        """Retire every router and refuse new leases; a leased router is closed when its lease ends."""
        with self._lock:
            self._closed = True
            idle = [router for key in list(self._entries) if (router := self._retire_locked(key)) is not None]
        self._close(idle)

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def _acquire(self, route: Route, dead: list[R]) -> tuple[PoolKey, PoolEntry[R]]:
        """Lease the route's router, building it when the set's current version has none. Under the lock."""
        if self._closed:
            raise PoolClosedError(MSG_POOL_CLOSED)
        resolved, version = self._read(route.set_id, dead)
        key = PoolKey(route.set_id, route.lane, route.profile, version)
        entry = self._entries.get(key)
        if entry is None:
            self._make_room(dead)
            entry = self._entries[key] = PoolEntry(self._build(key, resolved))
        entry.leases += 1
        self._clock += 1
        entry.used = self._clock
        return key, entry

    def _read(self, set_id: str, dead: list[R]) -> tuple[S, int]:
        """The set and its version; a changed fingerprint bumps it and retires every older router. Under the lock."""
        resolved = self._resolve(set_id)
        seen = self._versions.get(set_id)
        if seen is not None and seen[0] == resolved.fingerprint:
            return resolved, seen[1]
        version = 0 if seen is None else seen[1] + 1
        self._versions[set_id] = (resolved.fingerprint, version)
        drain = self._drains.get(set_id)
        if drain is None or drain.is_set():  # an unset one already waits for every older version: keep it
            self._drains[set_id] = threading.Event()
        stale = [key for key in self._entries if key.set_id == set_id]
        dead.extend(router for key in stale if (router := self._retire_locked(key)) is not None)
        self._settle(set_id)
        return resolved, version

    def _release(self, key: PoolKey, entry: PoolEntry[R]) -> None:
        with self._lock:
            entry.leases -= 1
            done = entry.retired and entry.leases == 0
            if done:
                del self._entries[key]
                self._settle(key.set_id)
        if done:
            self._close([entry.router])

    def _settle(self, set_id: str) -> None:
        """Fire the set's drain event once no retired router of it is leased. Under the lock."""
        if not any(key.set_id == set_id and entry.retired for key, entry in self._entries.items()):
            self._drains.setdefault(set_id, threading.Event()).set()

    def _retire_locked(self, key: PoolKey) -> R | None:
        """Mark ``key`` retired; when no lease holds it, remove it and return its router. Under the lock."""
        entry = self._entries[key]
        entry.retired = True
        if entry.leases:
            return None
        del self._entries[key]
        return entry.router

    def _make_room(self, dead: list[R]) -> None:
        """Retire the least recently used idle router when the pool is full. Under the lock."""
        if len(self._entries) < self._cap:
            return
        idle = [key for key, entry in self._entries.items() if not entry.leases]
        if not idle:
            raise PoolFullError(MSG_POOL_FULL.format(cap=self._cap))
        dead.append(self._entries.pop(min(idle, key=lambda key: self._entries[key].used)).router)

    def _close(self, routers: list[R]) -> None:
        for router in routers:
            try:
                self._retire(router)
            except Exception:  # one router failing to close must not keep the others open
                _log.exception(MSG_CLOSE_FAILED)
