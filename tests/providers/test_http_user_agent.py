"""Every REST-backed provider names WebRouter as its ``User-Agent``, unless the caller sets one."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any, ClassVar

import httpx
import pytest

from web_router.constants_user_agent import WEB_ROUTER_USER_AGENT
from web_router.providers._http import HttpSearchProvider
from web_router.providers._user_agent import label
from web_router.types import SearchRequest, SearchResponse


class AcmeProvider(HttpSearchProvider):
    name: ClassVar[str] = "acme"
    supported_parameters: ClassVar[frozenset[str]] = frozenset()

    base_url: ClassVar[str] = "https://api.acme.test"
    search_path: ClassVar[str] = "/v1/search"
    env_api_key: ClassVar[str | None] = None

    def _build_payload(self, request: SearchRequest) -> dict[str, Any]:
        return {"q": request.query}

    def _to_response(self, request: SearchRequest, payload: dict[str, Any]) -> SearchResponse:
        return SearchResponse(provider=self.name, query=request.query, raw=payload)


def _sent(**kwargs: Any) -> httpx.Request:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    AcmeProvider(transport=httpx.MockTransport(handle), **kwargs).search(SearchRequest(query="q"))
    return seen[0]


def test_a_call_names_webrouter_and_its_version_as_its_user_agent() -> None:
    assert _sent().headers.get_list("user-agent") == [WEB_ROUTER_USER_AGENT]
    assert WEB_ROUTER_USER_AGENT.startswith("webrouter/")


@pytest.mark.parametrize("name", ["User-Agent", "user-agent"])
def test_a_callers_user_agent_in_any_case_replaces_webrouters(name: str) -> None:
    assert _sent(headers={name: "mine"}).headers.get_list("user-agent") == ["mine"]


@pytest.mark.parametrize("given", [[("X-A", "1")], {"X-A": "1"}])
def test_headers_as_pairs_or_a_mapping_are_sent_beside_webrouters_user_agent(given: Any) -> None:
    sent = _sent(headers=given).headers
    assert sent.get_list("x-a") == ["1"]
    assert sent.get_list("user-agent") == [WEB_ROUTER_USER_AGENT]


@pytest.mark.parametrize("given", [[("User-Agent", "mine")], {"User-Agent": "mine"}, {b"User-Agent": b"mine"}])
def test_a_callers_user_agent_as_pairs_a_mapping_or_bytes_replaces_webrouters(given: Any) -> None:
    assert _sent(headers=given).headers.get_list("user-agent") == ["mine"]


def test_a_client_without_the_attribute_is_left_unlabelled_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        label(object(), "session")
    assert len(caplog.records) == 1
    assert "'session'" in caplog.records[0].getMessage()


def test_a_client_with_the_attribute_is_labelled_and_nothing_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    owner = SimpleNamespace(session=SimpleNamespace(headers={}))
    with caplog.at_level(logging.WARNING):
        label(owner, "session")
    assert owner.session.headers == {"User-Agent": WEB_ROUTER_USER_AGENT}
    assert caplog.records == []
