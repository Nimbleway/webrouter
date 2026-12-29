"""A live data answer's ``extra`` and page: a failed input's code and input are kept, the backend's words never are."""

from __future__ import annotations

import httpx
import pytest

from tests.fixtures.fake_provider.live_data import EMPTY, FLAWED, VENDOR_WORDS
from tests.gateway.api.test_live_data import RUN
from web_router.types_live_data import LiveDataResponse
from web_router_gateway.api.constants import MSG_WITHHELD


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
    shown = response.json()
    shown["provider"] = shown.pop("vendor")  # the library's name for it
    LiveDataResponse.model_validate(shown)  # a list stays a list, a string a string


async def test_an_answer_without_backend_words_keeps_its_extra_and_raw(client: httpx.AsyncClient) -> None:
    body = (await client.post("/v1/live_data", json={**RUN, "include_raw": True})).json()
    assert body["extra"] == EMPTY and body["document"]["warnings"] == [] and "attempt_id" in body["raw"]
    body["provider"] = body.pop("vendor")
    LiveDataResponse.model_validate(body)
