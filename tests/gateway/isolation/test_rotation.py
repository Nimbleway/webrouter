"""Replacing a credential set's version while a call on it is in flight.

The old call is held at ``vendor-a`` while the pool rotates ``s2`` to its second version; ``vendor-a`` then fails
it, so it falls back to ``vendor-b`` after the rotation. It must finish on the version it started with, every call
started after the rotation must carry the new one, and once the old version has drained and its keys are revoked no
call may carry them again. A call on the other set runs alongside and keeps its own account throughout.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.fixtures.fake_provider import Step
from tests.gateway.isolation.accounts import NARROW, WIDE, Outcome, acall, alias, by_subject, call, keys
from tests.gateway.isolation.pool import RouterPool
from tests.gateway.isolation.vendor import HOLD_TIMEOUT_S, Hold, RotatingVendor
from web_router import AllProvidersFailedError, AsyncWebRouter, WebRouter
from web_router.routing import attempt_hooks

ROTATED = WIDE.credential_set
NEW = 4
"""Calls started while the old one is still in flight."""


def _held(vendor: RotatingVendor) -> Hold:
    """Fail the old call's first attempt, and hold it at the vendor until the test releases it."""
    vendor.script("vendor-a", "search", Step.fail(503))
    return vendor.hold("wide-old")


def _check(vendor: RotatingVendor, old: Outcome, others: list[Outcome]) -> None:
    booked = by_subject(vendor.ledger)
    v1, v2 = alias(ROTATED, 1), alias(ROTATED, 2)
    assert old.provider == "vendor-b", "the old call finished"
    assert booked.pop("wide-old") == [("vendor-a", v1, "fail"), ("vendor-b", v1, "ok")], "on the version it started on"
    assert booked.pop("narrow-bystander") == [("vendor-a", alias(NARROW.credential_set, 1), "ok")]
    assert all(outcome.provider == "vendor-a" for outcome in others)
    assert len(others) == NEW + 2
    assert booked == {o.subject: [("vendor-a", v2, "ok")] for o in others}, "every later call carried the new version"


def test_threads_finish_old_calls_and_start_new_ones_on_the_new_version(
    vendor: RotatingVendor, pool: RouterPool[WebRouter]
) -> None:
    hold = _held(vendor)
    with ThreadPoolExecutor(max_workers=NEW + 1) as workers:
        pending = workers.submit(call, pool, WIDE, "old")
        hold.wait_entered()
        drained = pool.rotate(ROTATED, keys(ROTATED, 2))
        others = list(workers.map(lambda n: call(pool, WIDE, f"new-{n}"), range(NEW)))
        others.append(call(pool, NARROW, "bystander"))
        assert not drained.is_set(), "the old version is still leased"
        hold.release.set()
        old = pending.result(timeout=HOLD_TIMEOUT_S)
    assert drained.wait(HOLD_TIMEOUT_S)
    vendor.revoke(*keys(ROTATED, 1).values())
    others += [call(pool, WIDE, f"after-{n}") for n in range(2)]
    _check(vendor, old, [o for o in others if o.subject != "narrow-bystander"])


async def test_tasks_finish_old_calls_and_start_new_ones_on_the_new_version(
    vendor: RotatingVendor, apool: RouterPool[AsyncWebRouter]
) -> None:
    hold = _held(vendor)
    pending = asyncio.create_task(acall(apool, WIDE, "old"))
    await asyncio.to_thread(hold.wait_entered)
    drained = apool.rotate(ROTATED, keys(ROTATED, 2))
    others = list(await asyncio.gather(*(acall(apool, WIDE, f"new-{n}") for n in range(NEW))))
    others.append(await acall(apool, NARROW, "bystander"))
    assert not drained.is_set(), "the old version is still leased"
    hold.release.set()
    old = await asyncio.wait_for(pending, HOLD_TIMEOUT_S)
    assert drained.is_set()
    vendor.revoke(*keys(ROTATED, 1).values())
    others += [await acall(apool, WIDE, f"after-{n}") for n in range(2)]
    _check(vendor, old, [o for o in others if o.subject != "narrow-bystander"])


def test_a_lease_kept_past_revocation_is_refused_on_its_own_account(
    vendor: RotatingVendor, pool: RouterPool[WebRouter]
) -> None:
    """Why the old version must drain before it is revoked: a call still on it fails, and never borrows another key."""
    with pool.lease(ROTATED) as stale:
        drained = pool.rotate(ROTATED, keys(ROTATED, 2))
        vendor.revoke(*keys(ROTATED, 1).values())
        with attempt_hooks(admit=WIDE.admit), pytest.raises(AllProvidersFailedError):
            stale.search("wide-stale")
        assert not drained.is_set()
    assert drained.is_set()
    v1 = alias(ROTATED, 1)
    assert by_subject(vendor.ledger) == {"wide-stale": [("vendor-a", v1, "fail"), ("vendor-b", v1, "fail")]}
