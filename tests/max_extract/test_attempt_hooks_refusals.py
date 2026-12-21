"""``max`` under an ``admit`` that refuses every member: the race fails as refused, never as failed."""

from __future__ import annotations

from typing import Any

import pytest

from tests.max_extract.conftest import URL, _member, _Recorder
from web_router import AsyncWebRouter, GovernanceViolation, WebRouter
from web_router.routing import Attempt, AttemptResult, attempt_hooks


def _config(*names: str, **options: Any) -> dict[str, Any]:
    return {"max": {"chain": list(names), **options}}


def _only_max(attempt: Attempt) -> bool:
    return attempt.provider == "max"


def test_every_member_refused_is_a_refusal_not_a_failure(members: _Recorder) -> None:
    _member(members, "one")
    _member(members, "two")
    results: list[AttemptResult] = []
    hooks = attempt_hooks(admit=_only_max, on_result=results.append)
    with WebRouter(provider_config=_config("one", "two")) as wr, hooks, pytest.raises(GovernanceViolation) as caught:
        wr.extract(URL, provider="max")
    assert "no backend extract:max could send" in str(caught.value) and members.started == []
    assert [(r.id, r.error) for r in results] == [("extract:max", "GovernanceViolation")]


async def test_every_member_refused_is_a_refusal_in_the_async_race(members: _Recorder) -> None:
    _member(members, "one")
    async with AsyncWebRouter(provider_config=_config("one")) as wr:
        with attempt_hooks(admit=_only_max), pytest.raises(GovernanceViolation):
            await wr.extract(URL, provider="max")
    assert members.started == []
