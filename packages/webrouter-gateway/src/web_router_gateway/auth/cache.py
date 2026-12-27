"""The key cache: each key row, or its absence, is kept for 30 seconds, then read from SQL again.

A revocation must not wait out that lifetime, so at most once a second the cache also reads
``meta.config_version``, which every key write raises, and drops everything when it moved. A key
disabled by any process on the same database is refused within about a second. If that check cannot
run, cached entries still expire on time, and a key whose entry has expired is refused, not trusted.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from web_router_gateway.auth import records
from web_router_gateway.auth.errors import AuthCode, AuthError
from web_router_gateway.auth.keys import Plane
from web_router_gateway.auth.records import KeyRecord

TTL_SECONDS = 30.0
VERSION_CHECK_SECONDS = 1.0
MAX_ENTRIES = 10_000

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Entry:
    record: KeyRecord | None  # None remembers an unknown kid, so retrying one kid reads SQL once
    expires: float


class KeyCache:
    """Thread-safe; SQL reads happen outside the lock, so a slow miss never stalls cached keys."""

    def __init__(
        self,
        engine: Engine,
        *,
        ttl: float = TTL_SECONDS,
        version_check: float = VERSION_CHECK_SECONDS,
        max_entries: int = MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._engine = engine
        self._ttl = ttl
        self._version_check = version_check
        self._max = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[tuple[Plane, str], Entry] = {}
        # Unknown kids live apart, so a flood of made-up kids evicts only other misses, never a real key.
        self._misses: dict[tuple[Plane, str], Entry] = {}
        self._version: int | None = None
        self._checked_at = float("-inf")
        self._generation = 0  # raised on every clear, so a read that raced a revocation is not kept
        self._uses: set[str] = set()  # virtual keys accepted since the last take_uses

    def get(self, plane: Plane, kid: str) -> KeyRecord | None:
        """The key's row, or ``None`` if no such key; raises ``not_ready`` when SQL is needed and down."""
        now = self._clock()
        self._watch_version(now)
        with self._lock:
            entry = self._entries.get((plane, kid)) or self._misses.get((plane, kid))
            generation = self._generation
        if entry is not None and now < entry.expires:
            return entry.record
        try:
            with self._engine.connect() as connection:
                record = records.load(connection, plane, kid)
        except SQLAlchemyError:
            log.warning("cannot read the %s key %s from the database", plane.value, kid)
            raise AuthError(AuthCode.NOT_READY) from None
        self._store((plane, kid), Entry(record, now + self._ttl), generation)
        return record

    def fresh(self, plane: Plane, kid: str, *, checked: bool = False) -> Entry | None:
        """The cached entry when it answers without SQL: unexpired, and the version check not yet due.

        ``checked`` skips the due test, for a caller that has just waited on the check.
        """
        now = self._clock()
        with self._lock:
            if not checked and self._due(now):
                return None
            entry = self._entries.get((plane, kid)) or self._misses.get((plane, kid))
        return entry if entry is not None and now < entry.expires else None

    def version_due(self) -> bool:
        """Whether the next answer needs the version check first, so :meth:`fresh` answers nothing."""
        now = self._clock()
        with self._lock:
            return self._due(now)

    def check_version(self) -> None:
        """Run the version check if it is due. Reads SQL, so it blocks: call it off the event loop."""
        self._watch_version(self._clock())

    def note_uses(self, kids: Iterable[str]) -> None:
        """Remember in memory that these virtual keys were used, until :meth:`take_uses` hands them over."""
        with self._lock:
            self._uses.update(kids)

    def take_uses(self) -> set[str]:
        with self._lock:
            uses, self._uses = self._uses, set()
        return uses

    def clear(self) -> None:
        with self._lock:
            self._clear()

    def _clear(self) -> None:
        self._entries.clear()
        self._misses.clear()
        self._generation += 1

    def _store(self, key: tuple[Plane, str], entry: Entry, generation: int) -> None:
        with self._lock:
            if generation != self._generation:
                return
            self._entries.pop(key, None)
            self._misses.pop(key, None)
            store = self._entries if entry.record is not None else self._misses
            if len(store) >= self._max:
                store.pop(next(iter(store)))  # the oldest insertion goes first
            store[key] = entry

    def _watch_version(self, now: float) -> None:
        with self._lock:
            if not self._due(now):
                return
            self._checked_at = now  # a failing check is retried a second later, not on every request
        try:
            with self._engine.connect() as connection:
                version = records.config_version(connection)
        except SQLAlchemyError:
            log.warning("cannot read the configuration version; cached keys expire on schedule")
            return
        with self._lock:
            if version != self._version:
                self._clear()
                self._version = version

    def _due(self, now: float) -> bool:
        return now - self._checked_at >= self._version_check  # the caller holds the lock
