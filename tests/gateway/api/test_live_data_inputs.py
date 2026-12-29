"""``POST /v1/live_data``'s inputs: every URL among them is checked before any vendor call, as an extract URL is."""

from __future__ import annotations

import threading
from typing import Any

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.api.conftest import PRIVATE_NAME
from tests.gateway.api.test_live_data import RUN
from tests.gateway.api.test_refusals import refusal
from web_router_gateway.api import targets
from web_router_gateway.api.constants import MAX_INPUT_DEPTH, MAX_INPUT_VALUES


@pytest.mark.parametrize(
    "inputs",
    [
        {"url": "HTTP://169.254.169.254/latest/meta-data/"},
        {"urls": ["https://docs.example/a", f"https://{PRIVATE_NAME}/x"]},
        {"start_urls": [{"url": "https://docs.example/a"}, {"url": "http://10.0.0.1/"}]},
        {"a": {"b": {"c": [["http://[::1]/"]]}}},
    ],
)
async def test_a_private_url_input_is_refused_before_any_backend(
    client: httpx.AsyncClient, vendor: FakeVendor, inputs: dict[str, Any]
) -> None:
    response = await client.post("/v1/live_data", json={**RUN, "inputs": inputs})
    refusal(response, 403, "private_address_denied")
    assert not vendor.ledger.calls


@pytest.mark.parametrize(
    "url",
    [
        "ftp://10.0.0.1/x",
        "FILE:///etc/passwd",
        "http:127.0.0.1/admin",
        "http:\\\\127.0.0.1/admin",
        "\x00 ht\ttp://127.0.0.1/",
        " h\nttp://169.254.169.254/",
        "ws://[::1]/",
        "//127.0.0.1/admin",
        "\\\\127.0.0.1\\admin",
        "/\\127.0.0.1/admin",
        " \\/127.0.0.1/admin",
        "http://example.com @10.0.0.1/",
        "file:/.",
        "see dict:/127.0.0.1/x",
        "url=http://10.0.0.1/",
        "data:true",
        "see s3://bucket/x",
        "x = 1 //TODO",
        "https://example.com/\nhttp://10.0.0.1/",
    ],
)
async def test_a_url_input_that_is_not_plain_http_is_refused(
    client: httpx.AsyncClient, vendor: FakeVendor, url: str
) -> None:
    for inputs in ({"targets": [url], "isbn": "isbn:123"}, {"by_url": {url: True}}):
        response = await client.post("/v1/live_data", json={**RUN, "inputs": inputs})
        assert response.status_code in (400, 403) and not vendor.ledger.calls


async def test_inputs_that_name_no_url_are_run(client: httpx.AsyncClient) -> None:
    inputs = {"isbn": "isbn:9780140449136", "lang": "en-US", "note": "see http", "path": "/books/1", "root": "/"}
    inputs["q"] = "reviews of http: 404, see\nhttps://example.com, url=https://example.com/a"
    inputs["lead"] = "https://example.com is up"
    inputs["md"] = '[docs](https://example.com/b) <a href="https://example.com/c">'
    assert (await client.post("/v1/live_data", json={**RUN, "inputs": inputs})).status_code == 200


def nested(depth: int) -> dict[str, Any]:
    return {"next": nested(depth - 1)} if depth else {"url": "https://docs.example/a"}


# Every value counts, the keys and the objects and lists that hold others too: here the inputs, its key and the list.
@pytest.mark.parametrize("inputs", [nested(MAX_INPUT_DEPTH), {"pages": list(range(MAX_INPUT_VALUES - 2))}])
async def test_inputs_too_deep_or_too_large_to_check_are_refused(
    client: httpx.AsyncClient, vendor: FakeVendor, inputs: dict[str, Any]
) -> None:
    refusal(await client.post("/v1/live_data", json={**RUN, "inputs": inputs}), 400, "invalid_request")
    assert not vendor.ledger.calls


async def test_inputs_at_the_limits_are_run(client: httpx.AsyncClient) -> None:
    for inputs in (nested(MAX_INPUT_DEPTH - 1), {"pages": list(range(MAX_INPUT_VALUES - 3))}):
        assert (await client.post("/v1/live_data", json={**RUN, "inputs": inputs})).status_code == 200


async def test_the_urls_in_inputs_are_found_off_the_event_loop_and_only_when_named(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: list[threading.Thread] = []
    found = targets.named_urls
    monkeypatch.setattr(
        targets, "named_urls", lambda params: threads.append(threading.current_thread()) or found(params)
    )
    assert (await client.post("/v1/search", json={"query": "q"})).status_code == 200
    assert not threads
    assert (
        await client.post("/v1/live_data", json={**RUN, "inputs": {"q": "see https://example.com"}})
    ).status_code == 200
    assert threads and threading.main_thread() not in threads
