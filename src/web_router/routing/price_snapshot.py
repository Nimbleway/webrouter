"""One frozen set of prices a call is estimated, admitted and charged by: :class:`PriceSnapshot`.

Experimental. For code that prices calls on behalf of others -- a server that
applies its own approved prices over the shipped list -- and needs the
estimate it reserved against and the charge it settles to come from the same
figures, even when its prices change while a call runs::

    snapshot = PriceSnapshot(version="2026-12-19.1", overrides={("search", "tavily", None): 0.004})
    with price_snapshot(snapshot):
        estimate = wr.estimate(SearchRequest(query="..."))
        wr.search("...")

An override replaces the list price of one ``(method, backend, mode)`` -- the
mode ``None`` for the backend's default -- in the list's own unit: per call,
per page, per run or per browser minute. Cheaper or dearer, it is used where
the list has a price and where it has none; every other rule of
:mod:`.pricing` still holds, so a request with ``provider_options`` stays
unpriced. The overrides are copied when the snapshot is made: changing the
mapping it was made from changes nothing.

A call's ledger keeps the snapshot in force when the call starts and charges
every attempt by it, and each :class:`~.attempt_hooks.AttemptResult` names its
``price_version``. With no snapshot in force, the shipped list prices every
call, at :func:`list_version`.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from types import MappingProxyType

from web_router.constants_prices import (
    LIST_VERSION_PREFIX,
    MSG_OVERRIDE_KEY,
    MSG_OVERRIDE_PRICE,
    MSG_SNAPSHOT_VERSION,
    PRICES_DATA_DIR,
    PRICES_DATA_FILE,
)
from web_router.exceptions_typed import InvalidParameterError
from web_router.prices_modes import mode_price

PriceKey = tuple[str, str, str | None]
"""``(method, backend, mode)``: the mode ``None`` for the backend's default."""


@cache
def list_version() -> str:
    """The shipped price list's version: ``list-`` and the first 12 hex digits of its file's SHA-256."""
    data = (resources.files("web_router") / PRICES_DATA_DIR / PRICES_DATA_FILE).read_bytes()
    return LIST_VERSION_PREFIX + hashlib.sha256(data).hexdigest()[:12]


def _price(value: object) -> bool:
    """A real number, finite, and not negative."""
    return not isinstance(value, bool) and isinstance(value, int | float) and math.isfinite(value) and value >= 0


def _key(key: object) -> bool:
    """A ``(method, backend, mode)`` tuple of strings, the mode ``None`` allowed."""
    if not isinstance(key, tuple) or len(key) != 3:
        return False
    method, backend, mode = key
    return isinstance(method, str) and isinstance(backend, str) and (mode is None or isinstance(mode, str))


@dataclass(frozen=True, kw_only=True)
class PriceSnapshot:
    """The prices one call is estimated, admitted and charged by: the shipped list, with any approved overrides."""

    version: str = field(default_factory=list_version)
    """What the caller calls these prices, recorded with each attempt's charge; the list's version by default."""

    overrides: Mapping[PriceKey, float] = field(default_factory=dict)
    """US dollars by ``(method, backend, mode)``, in the list's unit, used in place of the list's price."""

    def __post_init__(self) -> None:
        """Copy ``overrides`` read-only; raise :class:`InvalidParameterError` for an empty version, a key that is not
        a ``(method, backend, mode)`` tuple, or a price that is not a finite number of 0 or more."""
        if not isinstance(self.version, str) or not self.version:
            raise InvalidParameterError("version", MSG_SNAPSHOT_VERSION.format(value=self.version))
        frozen = dict(self.overrides)
        for key, value in frozen.items():
            if not _key(key):
                raise InvalidParameterError("overrides", MSG_OVERRIDE_KEY.format(key=key))
            if not _price(value):
                raise InvalidParameterError("overrides", MSG_OVERRIDE_PRICE.format(key=key, value=value))
        object.__setattr__(self, "overrides", MappingProxyType({key: float(v) for key, v in frozen.items()}))

    def __hash__(self) -> int:
        return hash((self.version, frozenset(self.overrides.items())))

    def listed(self, method: str, backend: str, mode: str | None) -> float | None:
        """The price of one ``method`` call on ``backend`` at ``mode``: its override, else the list's, else ``None``."""
        override = self.overrides.get((method, backend, mode))
        return override if override is not None else mode_price(backend, method, mode)


_SNAPSHOT: ContextVar[PriceSnapshot | None] = ContextVar("web_router_price_snapshot", default=None)


@contextmanager
def price_snapshot(snapshot: PriceSnapshot) -> Iterator[PriceSnapshot]:
    """Price the calls made inside the block by ``snapshot``, in place of any snapshot already in force."""
    token = _SNAPSHOT.set(snapshot)
    try:
        yield snapshot
    finally:
        _SNAPSHOT.reset(token)


def snapshot_in_force() -> PriceSnapshot:
    """The snapshot in force here: what :func:`price_snapshot` set for the enclosing block, else the list alone."""
    held = _SNAPSHOT.get()
    return held if held is not None else _list_snapshot()


@cache
def _list_snapshot() -> PriceSnapshot:
    return PriceSnapshot()
