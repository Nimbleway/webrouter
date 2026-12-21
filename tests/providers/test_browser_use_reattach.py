"""Cancelling a Browser Use task picked back up by its id never ends a session that may be the caller's."""

from __future__ import annotations

from typing import Any

import pytest

from tests.providers.test_browser_use_browse import SESSION_ID, TASK_ID, _status, _stub
from web_router.providers.browser_use import BrowserUseBrowseProvider
from web_router.types import BrowseRequest

STOP_TASK_ONLY = {"action": "stop"}


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> BrowserUseBrowseProvider:
    monkeypatch.setenv("BROWSER_USE_API_KEY", "test-key")
    return BrowserUseBrowseProvider()


# The id alone does not say whose session the task ran in: a caller that started it in its own session and left
# `sessionId` out when reattaching would otherwise lose that session on cancel.
@pytest.mark.parametrize("options", [{}, {"sessionId": SESSION_ID}], ids=["session-unstated", "caller-session"])
def test_a_reattached_task_is_stopped_alone(provider: BrowserUseBrowseProvider, options: dict[str, Any]) -> None:
    api = _stub(provider, states=[_status("started")])
    job = provider.reattach(BrowseRequest(task="t", provider_options=options), TASK_ID)

    assert job.cancel() is True
    assert api.bodies == [STOP_TASK_ONLY]  # nothing was started: the stop is the only write


async def test_an_async_reattached_task_is_stopped_alone(provider: BrowserUseBrowseProvider) -> None:
    api = _stub(provider, states=[_status("started")])
    job = await provider.areattach(BrowseRequest(task="t"), TASK_ID)

    assert await job.acancel() is True
    assert api.bodies == [STOP_TASK_ONLY]
