"""The accounts, keys and calls the isolation contract uses: two credential sets with two versions each, two keys.

Every key here is made up. The fake vendor books each call under its key's alias, ``<set>@v<version>``, so an
assertion names the account an attempt carried without a key ever being stored. Each call's query is its subject,
``<grant key>-<label>``, so a ledger row names the caller it came from.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from tests.fixtures.fake_provider import Ledger
from tests.gateway.isolation.pool import Grant, Keys, RouterPool
from web_router import AllProvidersFailedError, AsyncWebRouter, WebRouter
from web_router.providers.auto import AutoExtractProvider, AutoProvider
from web_router.providers.auto_answer import AutoAnswerProvider
from web_router.routing import AttemptResult, attempt_hooks

CHAIN = ("vendor-a", "vendor-b")
"""The two backends ``auto`` tries, in order; the fake vendor serves both."""


def auto_tries_chain(patch: Callable[[Any, str, Any], None]) -> None:
    """Make ``auto``'s own order :data:`CHAIN`, for a production pool: it knows no made-up backend otherwise."""
    for auto in (AutoProvider, AutoExtractProvider, AutoAnswerProvider):
        patch(auto, "default_chain", staticmethod(lambda: tuple((name, {}) for name in CHAIN)))


def keys(credential_set: str, version: int) -> dict[str, str]:
    """One version of a credential set: a made-up key per backend."""
    return {name: f"test-{credential_set}-v{version}-{name}" for name in CHAIN}


def alias(credential_set: str, version: int) -> str:
    """The account the fake vendor books every key of that version under."""
    return f"{credential_set}@v{version}"


SETS = ("s1", "s2")
FIRST = {name: keys(name, 1) for name in SETS}
"""Each credential set as the pool first builds it."""
ALIASES = {key: alias(name, version) for name in SETS for version in (1, 2) for key in keys(name, version).values()}
"""Every key of both versions of both sets, to the alias the vendor books it under."""

NARROW = Grant("narrow", "s1", frozenset({"vendor-a"}))
"""A key on ``s1`` that may reach only ``vendor-a``, so it never falls back."""
WIDE = Grant("wide", "s2", frozenset(CHAIN))
"""A key on ``s2`` that may reach both backends."""


def config(backend_keys: Keys) -> dict[str, dict[str, Any]]:
    """``auto`` over :data:`CHAIN`, each member holding its key from ``backend_keys``."""
    built: dict[str, dict[str, Any]] = {"auto": {"chain": list(CHAIN)}}
    built.update({name: {"api_key": key} for name, key in backend_keys.items()})
    return built


def sync_router(backend_keys: Keys) -> WebRouter:
    return WebRouter(provider_config=config(backend_keys), use_environment=False)


def async_router(backend_keys: Keys) -> AsyncWebRouter:
    return AsyncWebRouter(provider_config=config(backend_keys), use_environment=False)


@dataclass
class Outcome:
    """What one call ended as, from its caller's side: who served it, or that every backend failed."""

    subject: str
    provider: str | None
    failed_on: tuple[str, ...] = ()
    """For a call every admitted backend failed: the backends its error names."""
    results: list[AttemptResult] = field(default_factory=list)
    """What ``on_result`` told this call's caller, and only this caller."""


def call(pool: RouterPool[WebRouter], grant: Grant, label: str) -> Outcome:
    """Search once as ``grant``, on a router leased from ``pool``, with the key's hooks held over the call."""
    outcome = Outcome(f"{grant.key}-{label}", None)
    with pool.lease(grant.credential_set) as router, attempt_hooks(admit=grant.admit, on_result=outcome.results.append):
        try:
            outcome.provider = router.search(outcome.subject).provider
        except AllProvidersFailedError as error:
            outcome.failed_on = tuple(error.failures)
    return outcome


async def acall(pool: RouterPool[AsyncWebRouter], grant: Grant, label: str) -> Outcome:
    """As :func:`call`, on an async router."""
    outcome = Outcome(f"{grant.key}-{label}", None)
    with pool.lease(grant.credential_set) as router, attempt_hooks(admit=grant.admit, on_result=outcome.results.append):
        try:
            outcome.provider = (await router.search(outcome.subject)).provider
        except AllProvidersFailedError as error:
            outcome.failed_on = tuple(error.failures)
    return outcome


def by_subject(ledger: Ledger) -> dict[str, list[tuple[str, str, str]]]:
    """The fake vendor's ledger, as ``subject -> [(provider, alias, fate), ...]`` in the order each was booked."""
    booked: dict[str, list[tuple[str, str, str]]] = {}
    for row in ledger.calls:
        booked.setdefault(row.subject, []).append((row.provider, row.alias, row.fate))
    return booked
