"""A reference-counted pool of routers, one per credential set version, lane and routing profile.

Each lease resolves its credential set afresh. When a secret has changed, the set's version goes up: new leases
get a new router while running calls keep theirs. A retired router goes to ``retire`` (which closes it) once its
last lease ends; its credentials may then be revoked. At most ``cap`` routers are pooled; past it the least
recently used idle one is retired, and a pool whose every router is leased refuses a new one.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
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
    held across a router build, a fraction of a millisecond, and never while a secret is read, which may query a
    database, or a router is closed. ``build`` must not use the pool.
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
            PoolClosedError: once the pool is closed.
        """
        if self._check is not None:
            self._check(route)
        while (leased := self._lease(route, *self._read(route.set_id))) is None:
            pass
        try:
            yield leased[1].router
        finally:
            self._release(*leased)

    @asynccontextmanager
    async def lease_async(self, route: Route) -> AsyncIterator[R]:
        """:meth:`lease` for the event loop: secrets are read on a worker thread, and the router is built here."""
        if self._check is not None:
            self._check(route)
        while (leased := self._lease(route, *await asyncio.to_thread(self._read, route.set_id))) is None:
            pass
        try:
            yield leased[1].router
        finally:
            self._release(*leased)

    def refresh(self, set_id: str) -> threading.Event:
        """Read ``set_id`` now. The event is set once no lease holds a router of an older version than this one."""
        dead: list[R] = []
        try:
            while (drain := self._refreshed(set_id, dead)) is None:
                pass
            return drain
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

    def _read(self, set_id: str) -> tuple[S, int | None]:
        """The set's secrets as they are now, and the version it had before the read. The lock is free meanwhile."""
        with self._lock:
            if self._closed:
                raise PoolClosedError(MSG_POOL_CLOSED)
            seen = self._versions.get(set_id)
        return self._resolve(set_id), None if seen is None else seen[1]

    def _refreshed(self, set_id: str, dead: list[R]) -> threading.Event | None:
        """The set's drain event after one read, or None when the set must be read again."""
        resolved, seen = self._read(set_id)
        with self._lock:
            stale = self._update(set_id, resolved, seen, dead) is None
            return None if stale else self._drains[set_id]  # every read set settles a drain event

    def _lease(self, route: Route, resolved: S, seen: int | None) -> tuple[PoolKey, PoolEntry[R]] | None:
        """Lease the route's router, built if the set's version has none; None when ``resolved`` must be read again."""
        dead: list[R] = []
        try:
            with self._lock:
                if self._closed:
                    raise PoolClosedError(MSG_POOL_CLOSED)
                version = self._update(route.set_id, resolved, seen, dead)
                if version is None:
                    return None
                key = PoolKey(route.set_id, route.lane, route.profile, version)
                entry = self._entries.get(key)
                if entry is None:
                    self._make_room(dead)
                    entry = self._entries[key] = PoolEntry(self._build(key, resolved))
                entry.leases += 1
                self._clock += 1
                entry.used = self._clock
                return key, entry
        finally:
            self._close(dead)

    def _update(self, set_id: str, resolved: S, seen: int | None, dead: list[R]) -> int | None:
        """The set's version; a changed fingerprint bumps it and retires every older router. Under the lock.

        None when another lease moved the version past ``seen`` during the read: which secrets are newer is unknown.
        """
        current = self._versions.get(set_id)
        if current is not None and current[0] == resolved.fingerprint:
            return current[1]
        if current is not None and current[1] != seen:
            return None
        version = 0 if current is None else current[1] + 1
        self._versions[set_id] = (resolved.fingerprint, version)
        drain = self._drains.get(set_id)
        if drain is None or drain.is_set():  # an unset one already waits for every older version: keep it
            self._drains[set_id] = threading.Event()
        stale = [key for key in self._entries if key.set_id == set_id]
        dead.extend(router for key in stale if (router := self._retire_locked(key)) is not None)
        self._settle(set_id)
        return version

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
