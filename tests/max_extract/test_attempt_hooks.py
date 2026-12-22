"""``max`` under attempt hooks: a member an ``admit`` refuses is never raced, and named nowhere."""

from __future__ import annotations

import pytest

from tests.max_extract.conftest import REQUEST, _member, _race, _Recorder
from web_router.exceptions import WebRouterError
from web_router.routing import attempt_hooks


def test_a_refused_member_is_not_raced(members: _Recorder) -> None:
    _member(members, "allowed", delay=0.05)
    _member(members, "refused")
    with attempt_hooks(admit=lambda attempt: attempt.provider != "refused"):
        response = _race("allowed", "refused").extract(REQUEST)
    assert response.provider == "allowed" and members.started == ["allowed"]


async def test_the_async_race_leaves_it_out_too(members: _Recorder) -> None:
    _member(members, "allowed", delay=0.05)
    _member(members, "refused")
    with attempt_hooks(admit=lambda attempt: attempt.provider != "refused"):
        response = await _race("allowed", "refused").aextract(REQUEST)
    assert response.provider == "allowed" and members.started == ["allowed"]


def test_with_every_member_refused_none_is_named(members: _Recorder) -> None:
    _member(members, "refused")
    with attempt_hooks(admit=lambda attempt: False), pytest.raises(WebRouterError) as caught:
        _race("refused").extract(REQUEST)
    assert members.started == [] and "refused" not in str(caught.value)
