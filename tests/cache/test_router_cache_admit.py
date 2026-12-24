"""``attempt_hooks(admit=...)`` on a cache hit: a caller refused a vendor is refused that vendor's stored response."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.cache._routers import AUTO, PDF, A, B, Build, Q, of
from web_router import GovernanceUnavailable, GovernanceViolation
from web_router.routing import Attempt, Deny, attempt_hooks

pytestmark = pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning")  # the sync router, run by async tests


async def test_a_page_from_a_refused_vendor_is_fetched_from_one_the_caller_may_use(
    members: None,
    build: Build,
) -> None:
    router = build("auto", router=AUTO)
    await of(router.extract([A, B]))  # A is read by first, B by second

    with attempt_hooks(admit=lambda attempt: attempt.provider != "first"):
        response = await of(router.extract([A, B]))

    assert [(page.cache.status, page.cache.reason) for page in response.documents] == [
        ("miss", "governance"),
        ("hit", None),
    ]
    assert response.documents[0].content.startswith("second")


async def test_a_pinned_call_to_a_refused_vendor_is_refused_as_with_no_cache(
    fake_provider: Any,
    build: Build,
) -> None:
    router = build("fake")
    await of(router.search(Q))

    with attempt_hooks(admit=lambda attempt: False), pytest.raises(GovernanceViolation):
        await of(router.search(Q))


@pytest.mark.parametrize(("answer", "error"), [(Deny("no"), GovernanceViolation), (None, GovernanceUnavailable)])
async def test_a_hook_that_stops_the_call_stops_a_hit(
    fake_provider: Any,
    fake_extract_provider: Any,
    build: Build,
    answer: Any,
    error: type[Exception],
) -> None:
    router = build("fake")
    await of(router.search(Q))
    await of(router.extract(A))

    with attempt_hooks(admit=lambda attempt: answer):
        with pytest.raises(error):
            await of(router.search(Q))
        with pytest.raises(error):
            await of(router.extract(A))


async def test_a_pinned_call_is_not_served_a_refused_vendors_response(members: None, build: Build) -> None:
    router = build("auto", router=AUTO)
    await of(router.extract(A))  # read by first

    with attempt_hooks(admit=lambda attempt: attempt.provider != "first"):
        response = await of(router.extract(A, provider="second"))

    [page] = response.documents
    assert (page.cache.status, page.cache.reason) == ("miss", "governance") and page.content.startswith("second")


async def test_a_call_that_names_a_refused_vendor_is_not_served_anothers_response(members: None, build: Build) -> None:
    router = build("auto", router=AUTO)
    await of(router.extract(A))  # read by first

    with attempt_hooks(admit=lambda attempt: attempt.provider != "second"), pytest.raises(GovernanceViolation):
        await of(router.extract(A, provider="second"))


async def test_a_denied_hit_stops_the_call_before_another_vendor_is_asked(members: None, build: Build) -> None:
    router = build("auto", router=AUTO)
    await of(router.extract(A))  # read by first
    asked: list[str] = []

    def admit(attempt: Attempt) -> bool | Deny:
        asked.append(attempt.provider)
        return Deny("no")

    with attempt_hooks(admit=admit), pytest.raises(GovernanceViolation):
        await of(router.extract(A))

    assert asked == ["first"]


async def test_an_admitted_hit_is_served_and_the_hook_sees_its_vendor_and_url(
    members: None,
    build: Build,
) -> None:
    router = build("auto", router=AUTO)
    await of(router.extract([A, PDF]))
    asked: list[Attempt] = []
    results: list[Any] = []

    with attempt_hooks(admit=lambda attempt: asked.append(attempt) is None, on_result=results.append):
        response = await of(router.extract([A, PDF]))

    assert [page.cache.status for page in response.documents] == ["hit", "hit"]
    assert [(a.tool, a.provider, a.request.urls) for a in asked] == [
        ("extract", "first", [A]),
        ("extract", "parser", [PDF]),
    ]
    assert results == []


async def test_a_hook_that_refuses_a_pinned_mode_refuses_its_hit(build: Build, monkeypatch: pytest.MonkeyPatch) -> None:
    def answered(request: httpx.Request) -> httpx.Response:
        body = {"results": [{"url": A, "title": "a page"}], "requestId": "r"}
        return httpx.Response(200, json=body, request=request)

    async def aanswered(request: httpx.Request) -> httpx.Response:
        return answered(request)

    monkeypatch.setattr(httpx.Client, "send", lambda _, request, **kwargs: answered(request))
    monkeypatch.setattr(httpx.AsyncClient, "send", lambda _, request, **kwargs: aanswered(request))
    router = build("exa:exa-instant", router={"provider_config": {"exa": {"api_key": "fake"}}})
    await of(router.search(Q))

    with attempt_hooks(admit=lambda attempt: True):
        assert (await of(router.search(Q))).cache.status == "hit"
    with (
        attempt_hooks(admit=lambda attempt: getattr(attempt.request, "mode", None) != "exa-instant"),
        pytest.raises(GovernanceViolation),
    ):
        await of(router.search(Q))
