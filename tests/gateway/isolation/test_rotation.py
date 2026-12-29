"""Replacing a credential set's version while calls on it are in flight.

Two old calls are held at ``vendor-a`` while the pool rotates ``s2`` to its second version; ``vendor-a`` then fails
them, so they fall back to ``vendor-b`` after the rotation. They must finish on the version they started with, every
call started after the rotation must carry the new one, and once the old version has drained and its keys are
revoked no call may carry them again. A call on the other set runs alongside and keeps its own account throughout,
and each caller hears only about its own attempts.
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
OLD = ("old-1", "old-2")
"""Labels of the calls in flight on the old version when it is rotated."""
NEW = 4
"""Calls started while the old ones are still in flight."""


def _held(vendor: RotatingVendor) -> list[Hold]:
    """Fail each old call's first attempt, and hold it at the vendor until the test releases it."""
    vendor.script("vendor-a", "search", *[Step.fail(503)] * len(OLD))
    return [vendor.hold(f"{WIDE.key}-{label}") for label in OLD]


def _release(holds: list[Hold]) -> None:
    for hold in holds:
        hold.release.set()


def _reported(outcome: Outcome) -> list[tuple[str, str | None]]:
    return [(result.provider, result.error) for result in outcome.results]


def _check(vendor: RotatingVendor, old: list[Outcome], bystander: Outcome, later: list[Outcome]) -> None:
    booked = by_subject(vendor.ledger)
    v1, v2 = alias(ROTATED, 1), alias(ROTATED, 2)
    for outcome in old:
        assert outcome.provider == "vendor-b", "the old call finished"
        assert booked.pop(outcome.subject) == [("vendor-a", v1, "fail"), ("vendor-b", v1, "ok")], "on its version"
        assert _reported(outcome) == [("vendor-a", "503"), ("vendor-b", None)]
    assert booked.pop(bystander.subject) == [("vendor-a", alias(NARROW.credential_set, 1), "ok")]
    assert _reported(bystander) == [("vendor-a", None)]
    assert len(later) == NEW + 2 and all(_reported(o) == [("vendor-a", None)] for o in later)
    assert booked == {o.subject: [("vendor-a", v2, "ok")] for o in later}, "every later call carried the new version"


def test_threads_finish_old_calls_and_start_new_ones_on_the_new_version(
    vendor: RotatingVendor, pool: RouterPool[WebRouter]
) -> None:
    holds = _held(vendor)
    with ThreadPoolExecutor(max_workers=NEW + len(OLD)) as workers:
        try:
            pending = [workers.submit(call, pool, WIDE, label) for label in OLD]
            for hold in holds:
                hold.wait_entered()
            drained = pool.rotate(ROTATED, keys(ROTATED, 2))
            later = list(workers.map(lambda n: call(pool, WIDE, f"new-{n}"), range(NEW)))
            bystander = call(pool, NARROW, "bystander")
            assert not drained.is_set(), "the old version is still leased"
        finally:
            _release(holds)
        old = [future.result(timeout=HOLD_TIMEOUT_S) for future in pending]
    assert drained.wait(HOLD_TIMEOUT_S)
    vendor.revoke(*keys(ROTATED, 1).values())
    later += [call(pool, WIDE, f"after-{n}") for n in range(2)]
    _check(vendor, old, bystander, later)


async def test_tasks_finish_old_calls_and_start_new_ones_on_the_new_version(
    vendor: RotatingVendor, apool: RouterPool[AsyncWebRouter]
) -> None:
    holds = _held(vendor)
    pending = [asyncio.create_task(acall(apool, WIDE, label)) for label in OLD]
    try:
        for hold in holds:
            await asyncio.to_thread(hold.wait_entered)
        drained = apool.rotate(ROTATED, keys(ROTATED, 2))
        later = list(await asyncio.gather(*(acall(apool, WIDE, f"new-{n}") for n in range(NEW))))
        bystander = await acall(apool, NARROW, "bystander")
        assert not drained.is_set(), "the old version is still leased"
    finally:
        _release(holds)
    old = list(await asyncio.wait_for(asyncio.gather(*pending), HOLD_TIMEOUT_S))
    assert drained.is_set()
    vendor.revoke(*keys(ROTATED, 1).values())
    later += [await acall(apool, WIDE, f"after-{n}") for n in range(2)]
    _check(vendor, old, bystander, later)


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


def test_a_held_call_takes_its_step_before_it_says_it_has_entered(
    vendor: RotatingVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise a call the test starts once the hold has entered could take the step scripted for the held one."""
    hold = vendor.hold("wide-held")
    hold.release.set()
    entered_first: list[bool] = []
    take = vendor._next
    monkeypatch.setattr(vendor, "_next", lambda *a: entered_first.append(hold.entered.is_set()) or take(*a))
    vendor.serve("vendor-a", "search", None, "wide-held")
    assert entered_first == [False]
