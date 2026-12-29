"""What the HTTP policy hook's tests share: a policy service on a mock transport, and a router that asks it."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from tests.bay_helpers import AUTO, TwoResults
from tests.decider_helpers import TOKEN, Server, respond, serve
from web_router import WebRouter
from web_router.hooks_http import HttpHook
from web_router.registry import register_provider, unregister_provider

URL = "https://policy.example.com/hook"
BAD = "https://example.com/1"
ALLOW = {"decision": "allow"}
DROP_BAD = {"decision": "filter", "drop_urls": [BAD]}


@pytest.fixture
def two_results() -> Iterator[None]:
    """The ``fake`` backend, answering every search with two results."""
    register_provider("fake", TwoResults)
    yield
    unregister_provider("fake")


def policy_service(monkeypatch: pytest.MonkeyPatch, after: Any = None, before: Any = None) -> Server:
    """A policy service that answers each event with its reply, allow when none is given."""

    def handle(request: httpx.Request) -> httpx.Response:
        reply = after if json.loads(request.content)["event"] == "after_call" else before
        return reply if isinstance(reply, httpx.Response) else respond(ALLOW if reply is None else reply)

    return serve(monkeypatch, handle)


def hooked_router(**options: Any) -> WebRouter:
    return WebRouter(provider_config=AUTO, hooks=[HttpHook(URL, token=TOKEN, **options)])
