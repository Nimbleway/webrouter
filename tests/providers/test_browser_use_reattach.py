"""Cancelling a Browser Use task picked back up by its id ends what cancelling it from the start would have."""

from __future__ import annotations

from typing import Any

import pytest

from tests.providers.test_browser_use_browse import SESSION_ID, TASK_ID, _status, _stub
from web_router.exceptions import ProviderError
from web_router.providers.browser_use import BrowserUseBrowseProvider
from web_router.types import BrowseRequest


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> BrowserUseBrowseProvider:
    monkeypatch.setenv("BROWSER_USE_API_KEY", "test-key")
    return BrowserUseBrowseProvider()


@pytest.mark.parametrize(
    ("options", "body"),
    [({}, {"action": "stop_task_and_session"}), ({"sessionId": SESSION_ID}, {"action": "stop"})],
)
def test_a_reattached_task_cancels_its_own_session_but_never_the_callers(
    provider: BrowserUseBrowseProvider, options: dict[str, Any], body: dict[str, str]
) -> None:
    api = _stub(provider, states=[_status("started")])
    job = provider.reattach(BrowseRequest(task="t", provider_options=options), TASK_ID)

    assert job.cancel() is True
    assert api.bodies == [body]  # nothing was started: the stop is the only write


async def test_the_async_reattach_takes_the_session_back_too(provider: BrowserUseBrowseProvider) -> None:
    api = _stub(provider, states=[_status("started")])
    job = await provider.areattach(BrowseRequest(task="t"), TASK_ID)

    assert await job.acancel() is True
    assert api.bodies == [{"action": "stop_task_and_session"}]


def test_a_task_the_lookup_cannot_find_is_not_kept(
    provider: BrowserUseBrowseProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(request: BrowseRequest, job_id: str) -> None:
        raise ProviderError("browser-use", f"HTTP 404: no task {job_id}")

    monkeypatch.setattr(provider, "poll", missing)
    with pytest.raises(ProviderError):
        provider.reattach(BrowseRequest(task="t"), TASK_ID)

    assert TASK_ID not in provider._own_sessions
