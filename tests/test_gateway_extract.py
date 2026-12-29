"""The addresses ``extract`` sends to a Gateway, and the names its pages and failures come back under."""

from __future__ import annotations

from inspect import isawaitable
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from web_router import AsyncWebRouter, ExtractedDocument, ExtractFailure, ExtractResponse, WebRouter


@pytest.mark.parametrize(("router", "transport"), [(WebRouter, Mock), (AsyncWebRouter, AsyncMock)])
async def test_full_addresses_are_sent_and_the_answer_names_the_callers_own(router: Any, transport: Any) -> None:
    """As on a direct router, whose failures are named by the address asked for."""
    gateway = router(gateway_url="https://gateway.example.com", api_key="wr-key")
    pages = [
        ExtractedDocument(url="https://a.com"),
        ExtractedDocument(url="https://landed.com"),
        ExtractedDocument(url="https://a.com"),
    ]
    answer = ExtractResponse(provider="exa", documents=pages, failures=[ExtractFailure(url="https://b.com", error="x")])
    gateway._transport.call = transport(return_value=answer)

    called = gateway.extract(["a.com", "HTTPS://c.com", "http://e.com", " b.com", "ftp://d.com"], timeout=7)
    response = await called if isawaitable(called) else called

    _, request, _, provider, timeout, _ = gateway._transport.call.call_args.args
    assert (request.urls, provider, timeout) == (
        ["https://a.com", "HTTPS://c.com", "http://e.com", "https://b.com"],
        "auto",
        7,
    )
    assert [page.url for page in response.documents] == ["a.com", "https://landed.com", "a.com"]
    assert [failure.url for failure in response.failures] == [" b.com", "ftp://d.com"]
