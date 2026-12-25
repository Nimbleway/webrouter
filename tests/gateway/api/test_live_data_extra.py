"""A live data answer's ``extra`` and page: a failed input's code and input are kept, the backend's words never are."""

from __future__ import annotations

import json

import httpx
import pytest

from tests.fixtures.fake_provider.live_data import CODED, EMPTY, FLAWED, VENDOR_WORDS
from tests.gateway.api.conftest import Rig
from tests.gateway.api.test_live_data import RUN
from tests.gateway.mcp.conftest import call, refused
from web_router.constants import ENV_MCP_MAX_CHARS
from web_router.types_live_data import LiveDataResponse
from web_router_gateway.api.constants import MSG_WITHHELD
from web_router_gateway.mcp.constants import MSG_BACKEND_REPORTED, MSG_UNKEPT


@pytest.mark.parametrize("include_raw", [False, True])
async def test_a_failed_inputs_words_are_withheld_and_its_code_kept(
    client: httpx.AsyncClient, include_raw: bool
) -> None:
    inputs = {**RUN["inputs"], "error": "mine"}  # the caller's own, echoed back as is
    body = {**RUN, "source": FLAWED, "inputs": inputs, "include_raw": include_raw}
    response = await client.post("/v1/live_data", json=body)
    assert response.status_code == 200 and VENDOR_WORDS not in response.text
    extra = response.json()["extra"]
    assert extra["errors"] == [{"input": inputs, "error": MSG_WITHHELD, "error_code": "dead_page"}]
    assert extra["results"] == [{"_errors": [MSG_WITHHELD], "_warnings": [MSG_WITHHELD]}]
    assert extra["warnings"] == response.json()["document"]["warnings"] == [MSG_WITHHELD]
    assert "raw" not in response.json()
    LiveDataResponse.model_validate(response.json())  # a list stays a list, a string a string


async def test_an_answer_without_backend_words_keeps_its_extra_and_raw(client: httpx.AsyncClient) -> None:
    body = (await client.post("/v1/live_data", json={**RUN, "include_raw": True})).json()
    assert body["extra"] == EMPTY and body["document"]["warnings"] == [] and "attempt_id" in body["raw"]
    LiveDataResponse.model_validate(body)


async def test_over_mcp_the_backends_words_and_their_raw_payload_never_reach_the_client(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_MCP_MAX_CHARS, "200")  # too small for the records, so the result says they were left out
    async with rig.client(rig.app()) as client:
        result = await call(client, "live_data", {**RUN, "source": FLAWED})
        raw = await call(client, "fetch_raw", {"handle": result["structuredContent"]["handle"]})
    assert result["isError"] is False and VENDOR_WORDS not in json.dumps(result)
    handle = result["structuredContent"]["handle"]
    message = refused(raw, "invalid_request")["message"]
    assert handle in message and "backend's own words" in message
    note = result["structuredContent"]["note"]
    assert "records is" in note and MSG_UNKEPT["withheld"] in note and "fetch_raw" not in note
    assert MSG_BACKEND_REPORTED in note


async def test_over_mcp_an_uncut_result_still_says_the_backend_reported_errors(client: httpx.AsyncClient) -> None:
    result = await call(client, "live_data", {**RUN, "source": FLAWED})
    content = result["structuredContent"]
    assert result["isError"] is False and content["truncated"] is False and VENDOR_WORDS not in json.dumps(result)
    assert MSG_BACKEND_REPORTED in content["note"] and MSG_UNKEPT["withheld"] not in content["note"]


async def test_over_mcp_a_failed_input_with_only_its_code_is_still_reported(client: httpx.AsyncClient) -> None:
    result = await call(client, "live_data", {**RUN, "source": CODED})
    assert result["isError"] is False and MSG_BACKEND_REPORTED in result["structuredContent"]["note"]


async def test_over_mcp_a_clean_answer_says_nothing_about_backend_errors(client: httpx.AsyncClient) -> None:
    result = await call(client, "live_data", RUN)
    assert MSG_BACKEND_REPORTED not in json.dumps(result)
