"""Two keys calling pooled routers at once: each attempt carries its key's account, and nothing crosses between keys.

``vendor-a`` fails every call, so a key allowed ``vendor-b`` falls back to it and one that is not fails. Calls from
both keys interleave on worker threads, or as tasks on one event loop; the vendor's ledger and each caller's own
``on_result`` reports are then checked call by call.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from tests.fixtures.fake_provider import Step
from tests.gateway.isolation.accounts import FIRST, NARROW, WIDE, Outcome, acall, alias, by_subject, call, sync_router
from tests.gateway.isolation.pool import Grant, ReferencePool, RouterPool
from tests.gateway.isolation.vendor import RotatingVendor
from web_router import AsyncWebRouter, WebRouter

CALLS = 12
"""Calls per key."""
SHARED = replace(WIDE, credential_set=NARROW.credential_set)
"""A key with ``WIDE``'s permissions on ``NARROW``'s credential set, so both keys share one pooled router."""
PAIRS = pytest.mark.parametrize("grants", [(NARROW, WIDE), (NARROW, SHARED)], ids=["two sets", "one shared router"])


def _interleaved(grants: tuple[Grant, Grant]) -> list[tuple[Grant, str]]:
    return [(grant, str(n)) for n in range(CALLS) for grant in grants]


def _failing(vendor: RotatingVendor) -> None:
    """Every ``vendor-a`` call answers 503, slowly enough that calls overlap."""
    vendor.script("vendor-a", "search", *[Step.fail(503, delay_s=0.005)] * (2 * CALLS))


def _expected(grant: Grant) -> list[tuple[str, str, str]]:
    """What the vendor should book for one call of ``grant``: its own account on each backend it may reach."""
    account = alias(grant.credential_set, 1)
    rows = [("vendor-a", account, "fail")]
    return [*rows, ("vendor-b", account, "ok")] if "vendor-b" in grant.providers else rows


def _check(vendor: RotatingVendor, outcomes: list[Outcome], grants: tuple[Grant, Grant]) -> None:
    booked = by_subject(vendor.ledger)
    assert len(booked) == len(outcomes) == 2 * CALLS and vendor.pending() == {}
    assert vendor.overlapped, "both keys' calls were at the vendor at once"
    for outcome in outcomes:
        grant = next(g for g in grants if outcome.subject.startswith(f"{g.key}-"))
        assert booked[outcome.subject] == _expected(grant), outcome.subject
        reported = [(r.provider, r.error) for r in outcome.results]
        if "vendor-b" in grant.providers:
            assert outcome.provider == "vendor-b" and reported == [("vendor-a", "503"), ("vendor-b", None)]
        else:
            assert outcome.provider is None and outcome.failed_on == ("vendor-a",) and reported == [("vendor-a", "503")]


@PAIRS
def test_threads_each_carry_their_own_account_and_permissions(
    vendor: RotatingVendor, pool: RouterPool[WebRouter], grants: tuple[Grant, Grant]
) -> None:
    _failing(vendor)
    with ThreadPoolExecutor(max_workers=8) as workers:
        outcomes = list(workers.map(lambda job: call(pool, *job), _interleaved(grants)))
    _check(vendor, outcomes, grants)


@PAIRS
async def test_tasks_each_carry_their_own_account_and_permissions(
    vendor: RotatingVendor, apool: RouterPool[AsyncWebRouter], grants: tuple[Grant, Grant]
) -> None:
    _failing(vendor)
    outcomes = await asyncio.gather(*(acall(apool, *job) for job in _interleaved(grants)))
    _check(vendor, list(outcomes), grants)


def test_the_reference_pool_gives_keys_on_one_set_its_one_router(vendor: RotatingVendor) -> None:
    """Of the reference pool only: another pool may keep several routers per set and still keep the contract."""
    pool = ReferencePool(FIRST, sync_router)
    with pool.lease(NARROW.credential_set) as first, pool.lease(SHARED.credential_set) as second:
        assert first is second
    with pool.lease(NARROW.credential_set) as first, pool.lease(WIDE.credential_set) as other:
        assert first is not other
