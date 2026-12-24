"""One frozen set of prices a call is estimated, admitted and charged by: :class:`PriceSnapshot`.

Experimental. Each override replaces the list price of one ``(method, backend, mode)`` in the list's own
unit; every other rule of :mod:`.pricing` still holds. A call's ledger keeps the snapshot in force when the
call starts and charges every attempt by it; with none in force, the shipped list prices the call, at
:func:`list_version`. ``docs/production.mdx`` shows it in use.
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

from web_router.constants import DELEGATING_PROVIDERS
from web_router.constants_prices import (
    LIST_VERSION_PREFIX,
    MSG_OVERRIDE_DELEGATING,
    MSG_OVERRIDE_KEY,
    MSG_OVERRIDE_PRICE,
    MSG_OVERRIDE_TWICE,
    MSG_SNAPSHOT_VERSION,
    PRICES_DATA_DIR,
    PRICES_DATA_FILE,
)
from web_router.exceptions_typed import InvalidParameterError
from web_router.prices_modes import mode_price, priced_mode, same_price_mode

PriceKey = tuple[str, str, str | None]
"""``(method, backend, mode)``: the mode ``None`` for the backend's default."""


@cache
def list_version() -> str:
    """The shipped price list's version: ``list-`` and the first 12 hex digits of its file's SHA-256."""
    data = (resources.files("web_router") / PRICES_DATA_DIR / PRICES_DATA_FILE).read_bytes()
    return LIST_VERSION_PREFIX + hashlib.sha256(data).hexdigest()[:12]


def _price(value: object) -> bool:
    """A real number, finite (an integer too large for a float is not), and not negative."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    try:
        return math.isfinite(float(value)) and value >= 0
    except OverflowError:
        return False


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
    """What the caller calls these prices, recorded with each attempt's charge. By default the list's version, and
    with overrides, that version, ``+`` and the first 12 hex digits of the overrides' SHA-256, so it differs."""

    overrides: Mapping[PriceKey, float] = field(default_factory=dict)
    """US dollars by ``(method, backend, mode)``, in the list's unit, used in place of the list's price."""

    _keyed: Mapping[PriceKey, float] = field(init=False, repr=False, compare=False, default_factory=dict)

    def __post_init__(self) -> None:
        """Copy ``overrides`` read-only; raise :class:`InvalidParameterError` for an empty version, a key that is not
        a ``(method, backend, mode)`` tuple, two keys for one price at different prices, a backend that routes to
        others (``auto``, ``max``: each backend it starts is priced on its own), or a price that is not a finite number
        of 0 or more."""
        if not isinstance(self.version, str) or not self.version:
            raise InvalidParameterError("version", MSG_SNAPSHOT_VERSION.format(value=self.version))
        frozen = dict(self.overrides)
        for key, value in frozen.items():
            if not _key(key):
                raise InvalidParameterError("overrides", MSG_OVERRIDE_KEY.format(key=key))
            if key[1] in DELEGATING_PROVIDERS:
                raise InvalidParameterError("overrides", MSG_OVERRIDE_DELEGATING.format(key=key, backend=key[1]))
            if not _price(value):
                raise InvalidParameterError("overrides", MSG_OVERRIDE_PRICE.format(key=key, value=value))
        object.__setattr__(self, "overrides", MappingProxyType({key: float(v) for key, v in frozen.items()}))
        object.__setattr__(self, "_keyed", _by_price(self.overrides))
        if self.overrides and self.version == list_version():
            digest = hashlib.sha256(repr(sorted(self.overrides.items(), key=repr)).encode()).hexdigest()[:12]
            object.__setattr__(self, "version", f"{self.version}+{digest}")

    def listed(self, method: str, backend: str, mode: str | None) -> float | None:
        """The price of one ``method`` call on ``backend`` at ``mode``: its override, else the list's, else ``None``.
        A mode is matched as the list keys it, so ``None`` and the backend's default level are one price, and a
        depth the vendor charges no more for takes the override of the mode without it, unless it has its own."""
        if self.overrides:
            for key in (mode, same_price_mode(backend, method, mode)):
                if (override := self._keyed.get(_priced_key((method, backend, key)))) is not None:
                    return override
        return mode_price(backend, method, mode)


def _by_price(overrides: Mapping[PriceKey, float]) -> dict[PriceKey, float]:
    """``overrides`` by the price each names; two keys for one price must agree on it."""
    keyed: dict[PriceKey, float] = {}
    named: dict[PriceKey, PriceKey] = {}
    for key, price in overrides.items():
        priced = _priced_key(key)
        if keyed.setdefault(priced, price) != price:
            other = named[priced]
            message = MSG_OVERRIDE_TWICE.format(key=key, other=other, price=price, other_price=keyed[priced])
            raise InvalidParameterError("overrides", message)
        named.setdefault(priced, key)
    return keyed


def _priced_key(key: PriceKey) -> PriceKey:
    method, backend, mode = key
    return method, backend, priced_mode(backend, method, mode)


_SNAPSHOT: ContextVar[PriceSnapshot | None] = ContextVar("web_router_price_snapshot", default=None)
_PINNED: ContextVar[PriceSnapshot | None] = ContextVar("web_router_pinned_price_snapshot", default=None)


@contextmanager
def price_snapshot(snapshot: PriceSnapshot) -> Iterator[PriceSnapshot]:
    """Price the calls made inside the block by ``snapshot``, in place of any snapshot already in force.

    A call already running keeps the snapshot it started with: one set by its hooks prices only later calls.
    """
    token = _SNAPSHOT.set(snapshot)
    try:
        yield snapshot
    finally:
        _SNAPSHOT.reset(token)


@contextmanager
def pinned_snapshot(snapshot: PriceSnapshot) -> Iterator[PriceSnapshot]:
    """Hold ``snapshot`` for one call's block: its routing, its hold and every cost, whatever is set meanwhile."""
    token = _PINNED.set(snapshot)
    try:
        yield snapshot
    finally:
        _PINNED.reset(token)


@contextmanager
def unpinned() -> Iterator[None]:
    """Release the running call's snapshot for the block, as for a hook: a call the hook makes starts from the
    snapshot in force there, its own block's if it set one. The running call holds its snapshot again after."""
    token = _PINNED.set(None)
    try:
        yield
    finally:
        _PINNED.reset(token)


def snapshot_in_force() -> PriceSnapshot:
    """The snapshot in force here: the running call's, else what :func:`price_snapshot` set, else the list alone."""
    held = _PINNED.get() or _SNAPSHOT.get()
    return held if held is not None else _list_snapshot()


@cache
def _list_snapshot() -> PriceSnapshot:
    return PriceSnapshot()
