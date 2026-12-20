"""A failed attempt falls back only where the key may go, and every attempt the vendor took on is billed.

``vendor-a`` is tried first. When it refuses, drops the connection or takes the work and loses the answer, the call
moves on to ``vendor-b`` for a key that may reach it, and stops for one that may not. Whatever the vendor accepted
is charged, also when the caller only ever sees a 502; nothing is charged twice and no hold is left open. An attempt
that reported no cost is charged its estimate, so a refusal other than a 429 costs its list price: an overcharge the
trace shows, never a dropped charge.
"""

from __future__ import annotations

import pytest

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.integration.conftest import GRANTS, NARROW, WIDE, Rig
from tests.gateway.integration.trace import dump, ledger_problems, micros, traces, violations
from tests.gateway.isolation.accounts import alias
from web_router_gateway.auth import Principal
from web_router_gateway.execution import Call, ExecutionCode, ExecutionError

ALLOWED = {
    NARROW.kid: (GRANTS[NARROW.kid].providers, frozenset({alias("s1", 1)})),
    WIDE.kid: (None, frozenset({alias("s2", 1)})),
}


async def _run(rig: Rig, principal: Principal, subject: str) -> tuple[int, str | None]:
    """Run one search; returns its charge and the vendor's id for the answer, or 502 and ``None``."""
    try:
        done = await rig.executor().run(principal, Call("search", {"query": subject}, "auto"), request_id=subject)
    except ExecutionError as error:
        assert error.code is ExecutionCode.PROVIDER_ERROR
        return error.status, None
    return done.charged_micros, done.response.request_id


def _settled(rig: Rig, vendor: FakeVendor, subject: str, principal: Principal) -> int:
    (trace,) = traces(vendor.ledger.calls, rig.engine, {subject: (principal.kid, [subject])})
    dump([trace], rig.target.dialect)
    assert violations([trace], ALLOWED) == []
    assert ledger_problems(rig.engine) == []
    return trace.charged_micros


@pytest.mark.parametrize(
    ("first", "second", "answered", "billed"),
    [
        (Step.fail(503), Step.ok(0.002), True, 3000),
        (Step.lost(0.001), Step.ok(0.002), True, 3000),
        (Step.lost(0.001), Step.lost(0.002), False, 3000),
    ],
    ids=["refused", "lost-then-ok", "both-lost"],
)
async def test_a_wide_key_falls_back_and_every_accepted_attempt_is_billed(
    rig: Rig, vendor: FakeVendor, first: Step, second: Step, answered: bool, billed: int
) -> None:
    vendor.script("vendor-a", "search", first).script("vendor-b", "search", second)

    status, answer_id = await _run(rig, WIDE, "wide-fallback")
    charged = _settled(rig, vendor, "wide-fallback", WIDE)

    booked = vendor.ledger.calls
    assert [call.provider for call in booked] == ["vendor-a", "vendor-b"]
    assert (answer_id is not None) is answered
    if answered:
        assert answer_id == booked[-1].attempt_id  # the vendor id the caller got is the attempt that was billed
        assert status == charged
    else:
        assert status == 502
    assert charged == billed >= micros(vendor.ledger.charged())
    assert not vendor.pending()


async def test_a_narrow_key_never_falls_back_and_still_pays_for_what_was_taken(rig: Rig, vendor: FakeVendor) -> None:
    vendor.script("vendor-a", "search", Step.lost(0.001))

    status, answer_id = await _run(rig, NARROW, "narrow-fallback")
    charged = _settled(rig, vendor, "narrow-fallback", NARROW)

    assert (status, answer_id) == (502, None)
    assert [call.provider for call in vendor.ledger.calls] == ["vendor-a"]
    assert charged == micros(vendor.ledger.charged()) == micros(0.001)
