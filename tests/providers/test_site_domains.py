"""A domain filter that becomes a ``site:`` operator is refused before the call when it is not a host name."""

from __future__ import annotations

import contextlib
from urllib.parse import unquote_plus

import httpx
import pytest

from web_router.exceptions import ProviderError, UnsupportedParameterError
from web_router.registry import get_provider_class
from web_router.types import SearchRequest

SITE_BACKENDS = ("brave", "deepseek", "you-mcp")
"""The backends that write a domain filter into the query as ``site:``; WebIQ's own fields are tested beside it."""


@pytest.mark.parametrize("name", SITE_BACKENDS)
@pytest.mark.parametrize("option", ["include_domains", "exclude_domains"])
@pytest.mark.parametrize(("domains", "sends"), [(["https://example.com"], False), (["example.com"], True)])
def test_a_domain_filter_that_is_not_a_host_name_is_refused_unsent(
    monkeypatch: pytest.MonkeyPatch, name: str, option: str, domains: list[str], sends: bool
) -> None:
    for env in ("BRAVE_SEARCH_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.setenv(env, "test-key")
    sent: list[httpx.Request] = []
    provider = get_provider_class(name)(transport=httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200)))
    request = SearchRequest.model_validate({"query": "hi", option: domains})
    if sends:
        with contextlib.suppress(ProviderError):  # the empty answer may not parse; only the send matters here
            provider.search(request)
    else:
        with pytest.raises(UnsupportedParameterError, match=option) as raised:
            provider.search(request)
        assert "host name" in str(raised.value)
    assert len(sent) == int(sends)
    if sends:  # in the query string (Brave) or the JSON body (the rest)
        assert "site:example.com" in unquote_plus(str(sent[0].url)) + sent[0].content.decode()
