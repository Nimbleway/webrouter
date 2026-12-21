"""A reference-counted pool of routers, one per credential set version, lane and routing profile.

Each lease resolves its credential set afresh. When a secret has changed, the set's version goes up: new leases
get a new router while running calls keep theirs. A retired router goes to ``retire`` (which closes it) once its
last lease ends; its credentials may then be revoked. At most ``cap`` routers are pooled or being built; past
it the least recently used idle one is retired, and a pool whose every router is leased refuses a new one.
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

    ``check`` refuses a route before any secret is read. Safe to share between threads and asyncio tasks: the lock
    is held only for bookkeeping, never while a secret is read or a router is built or closed.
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
        self._versions: dict[str, tuple[str, int, int]] = {}
        """Per set: its fingerprint, version, and the ticket of the read that last confirmed them."""
        self._entries: dict[PoolKey, PoolEntry[R]] = {}
        self._drains: dict[str, threading.Event] = {}
        """Per set: set once no lease holds a router older than the set's current version."""
        self._clock = self._building = 0
        self._closed = False

    @contextmanager
    def lease(self, route: Route) -> Iterator[R]:
        """The router for ``route`` at its set's current version, held for the block.

        Raises:
            CredentialError: when the route or its credential set cannot be resolved; nothing is built or sent.
            PoolFullError: when the pool is at its cap and every router in it is leased.
        """
        key, entry = self._acquire(route)
        try:
            yield entry.router
        finally:
            self._release(key, entry)

    def refresh(self, set_id: str) -> threading.Event:
        """Read ``set_id`` now. The event is set once no lease holds a router of an older version than this one."""
        self._current(set_id)
        with self._lock:
            return self._drains[set_id]  # every read set settles a drain event

    def close(self) -> None:
        """Retire every router and refuse new leases; a leased router is closed when its lease ends."""
        with self._lock:
            self._closed = True
            idle = [router for key in list(self._entries) if (router := self._retire_locked(key)) is not None]
        self._close(idle)

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def _acquire(self, route: Route) -> tuple[PoolKey, PoolEntry[R]]:
        if self._check is not None:
            self._check(route)
        with self._lock:
            if self._closed:
                raise PoolClosedError(MSG_POOL_CLOSED)
        while True:
            resolved, version = self._current(route.set_id)
            key = PoolKey(route.set_id, route.lane, route.profile, version)
            with self._lock:
                if self._closed:
                    raise PoolClosedError(MSG_POOL_CLOSED)
                if self._versions[route.set_id][1] != version:
                    continue  # rotated since it was read
                entry = self._entries.get(key)
                if entry is not None:
                    entry.leases += 1
                    entry.used = self._tick()
                    return key, entry
                idle = self._make_room()
                self._building += 1
            self._close(idle)
            try:
                router = self._build(key, resolved)
            except BaseException:
                with self._lock:
                    self._building -= 1
                raise
            with self._lock:
                self._building -= 1  # its slot passes to the entry below, or is free again
                current = self._versions[route.set_id][1] == version
                if current and not self._closed and key not in self._entries:
                    entry = self._entries[key] = PoolEntry(router, leases=1, used=self._tick())
                    return key, entry
            self._close([router])  # a rotation or another lease got there first: start over

    def _current(self, set_id: str) -> tuple[S, int]:
        """Read the set and settle its version. A read that began before a newer one ended is read again."""
        while True:
            with self._lock:
                ticket = self._tick()
            resolved = self._resolve(set_id)
            with self._lock:
                version, idle = self._version(set_id, resolved.fingerprint, ticket)
            self._close(idle)
            if version is not None:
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

    def _version(self, set_id: str, fingerprint: str, ticket: int) -> tuple[int | None, list[R]]:
        """The set's version for a read taken at ``ticket``, and the retired routers to close. Under the lock.

        A changed fingerprint bumps the version and retires every older router, unless a later read has already
        settled the version: then the read is stale and the version is ``None``.
        """
        seen = self._versions.get(set_id)
        if seen is not None and seen[0] == fingerprint:
            self._versions[set_id] = (fingerprint, seen[1], max(ticket, seen[2]))
            return seen[1], []
        if seen is not None and ticket < seen[2]:
            return None, []
        version = 0 if seen is None else seen[1] + 1
        self._versions[set_id] = (fingerprint, version, ticket)
        drain = self._drains.get(set_id)
        if drain is None or drain.is_set():  # an unset one already waits for every older version: keep it
            self._drains[set_id] = threading.Event()
        stale = [key for key in self._entries if key.set_id == set_id]
        idle = [router for key in stale if (router := self._retire_locked(key)) is not None]
        self._settle(set_id)
        return version, idle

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

    def _make_room(self) -> list[R]:
        """Retire the least recently used idle router when the pool is full. Under the lock."""
        if self._room():
            return []
        idle = [key for key, entry in self._entries.items() if not entry.leases]
        if not idle:
            raise PoolFullError(MSG_POOL_FULL.format(cap=self._cap))
        oldest = min(idle, key=lambda key: self._entries[key].used)
        router = self._retire_locked(oldest)
        return [] if router is None else [router]

    def _room(self) -> bool:
        return len(self._entries) + self._building < self._cap

    def _tick(self) -> int:
        self._clock += 1
        return self._clock

    def _close(self, routers: list[R]) -> None:
        for router in routers:
            try:
                self._retire(router)
            except Exception:  # one router failing to close must not keep the others open
                _log.exception(MSG_CLOSE_FAILED)
