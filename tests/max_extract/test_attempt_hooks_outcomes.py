"""``max`` under an ``admit`` that answers ``Deny``: the race stops before any member starts."""

from __future__ import annotations

import pytest

from tests.max_extract.conftest import REQUEST, _member, _race, _Recorder
from web_router import GovernanceViolation
from web_router.routing import Attempt, Deny, attempt_hooks


def _deny(attempt: Attempt) -> bool | Deny:
    return Deny("blocked") if attempt.provider == "refused" else True


def test_a_denied_member_stops_the_race_before_any_member_starts(members: _Recorder) -> None:
    _member(members, "allowed")
    _member(members, "refused")
    with attempt_hooks(admit=_deny), pytest.raises(GovernanceViolation):
        _race("allowed", "refused").extract(REQUEST)
    assert members.started == []


async def test_the_async_race_stops_the_same_way(members: _Recorder) -> None:
    _member(members, "allowed")
    _member(members, "refused")
    with attempt_hooks(admit=_deny), pytest.raises(GovernanceViolation):
        await _race("allowed", "refused").aextract(REQUEST)
    assert members.started == []
