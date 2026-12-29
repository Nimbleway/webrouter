"""A ``Deny`` on the member that would retry the URLs an earlier member failed stops an ``auto`` extract."""

from __future__ import annotations

import pytest

from tests.test_auto_extract_retry import DOCS, GITHUB, _chain, _member, registered  # noqa: F401
from web_router import GovernanceViolation
from web_router.routing import Attempt, Deny, attempt_hooks
from web_router.types import ExtractRequest


def _deny_second(attempt: Attempt) -> bool | Deny:
    return Deny("blocked") if attempt.provider == "second" else True


def test_a_denial_on_the_retry_stops_the_extract(registered: list[str]) -> None:  # noqa: F811
    first, second = _member("first", refuses=frozenset({GITHUB})), _member("second")
    auto = _chain(registered, first, second)
    try:
        with attempt_hooks(admit=_deny_second), pytest.raises(GovernanceViolation):
            auto.extract(ExtractRequest(urls=[DOCS, GITHUB]))
    finally:
        auto.close()
    assert second.calls == []


async def test_the_async_retry_stops_the_same_way(registered: list[str]) -> None:  # noqa: F811
    first, second = _member("first", refuses=frozenset({GITHUB})), _member("second")
    auto = _chain(registered, first, second)
    try:
        with attempt_hooks(admit=_deny_second), pytest.raises(GovernanceViolation):
            await auto.aextract(ExtractRequest(urls=[DOCS, GITHUB]))
    finally:
        await auto.aclose()
    assert second.calls == []
