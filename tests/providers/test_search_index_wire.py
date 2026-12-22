"""A search's ``index`` on the wire: the public ``search`` of each HTTP backend with an index, over a stub transport."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from web_router.exceptions import UnsupportedParameterError
from web_router.providers.base import SearchProvider
from web_router.providers.exa import ExaProvider
from web_router.providers.perplexity import PerplexityProvider
from web_router.types import SearchRequest


def _stubbed(provider: SearchProvider, sent: list[dict[str, Any]]) -> SearchProvider:
    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"results": [{"url": "https://a.com", "title": "A"}]})

    provider._sync = httpx.Client(**provider._client_kwargs, transport=httpx.MockTransport(answer))  # type: ignore[attr-defined]
    return provider


@pytest.mark.parametrize(
    ("cls", "env_var", "index", "selector"),
    [
        (ExaProvider, "EXA_API_KEY", "company", {"category": "company"}),
        (ExaProvider, "EXA_API_KEY", "academic", {"category": "publication"}),
        (PerplexityProvider, "PERPLEXITY_API_KEY", "people", {"search_type": "people"}),
    ],
)
def test_the_index_is_sent_as_the_backends_own_option_and_named_on_the_answer(
    monkeypatch: pytest.MonkeyPatch, cls: type[SearchProvider], env_var: str, index: str, selector: dict[str, str]
) -> None:
    monkeypatch.setenv(env_var, "test-key")
    sent: list[dict[str, Any]] = []

    response = _stubbed(cls(), sent).search(SearchRequest(query="ai labs", index=index))  # type: ignore[arg-type]

    assert len(sent) == 1
    assert sent[0].items() >= selector.items()
    assert (response.index, [result.url for result in response.results]) == (index, ["https://a.com"])


def test_an_option_the_index_cannot_take_never_reaches_the_wire(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXA_API_KEY", "test-key")
    sent: list[dict[str, Any]] = []

    with pytest.raises(UnsupportedParameterError, match="exclude_domains"):
        _stubbed(ExaProvider(), sent).search(SearchRequest(query="q", index="people", exclude_domains=["spam.com"]))

    assert sent == []
