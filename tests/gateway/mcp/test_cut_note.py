"""A cut result points at ``fetch_raw`` only when its record kept a payload for it to return."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.fixtures.fake_provider.providers import FakeExtract
from tests.gateway.api.conftest import Holding, Rig
from tests.gateway.mcp.conftest import call
from web_router import ExtractFailure, ExtractResponse
from web_router.exceptions import ProviderError
from web_router.mcp.shaping import result_budget
from web_router.providers.nimble import NimbleProvider
from web_router.types import ExtractedDocument, ExtractRequest, SearchRequest, SearchResponse, SearchResult
from web_router_gateway.mcp.constants import MAX_RAW_BYTES, MSG_UNKEPT, MSG_VENDOR_IGNORED

LONG = "word " * 60_000
"""A document far past one result's size, so the result is cut."""
FAILED = "https://docs.example/b"
CASES = {
    "kept": ([], [{"blob": "x" * (100 << 10)}]),
    "oversized": ([], [{"blob": "x" * (MAX_RAW_BYTES + (1 << 20))}]),
    "failed URL": ([ExtractFailure(url=FAILED, error="down", kind="upstream")], [{"blob": "x"}]),
    "no payload": ([], None),
}

WHY = {"oversized": "size", "failed URL": "failed", "no payload": "none"}


@pytest.mark.parametrize("case", CASES)
async def test_a_cut_result_names_fetch_raw_only_with_a_kept_payload(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    failures, raw = CASES[case]

    async def extracted(self: FakeExtract, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        documents = [ExtractedDocument(url=urls[0], content=LONG)]
        return ExtractResponse(provider="vendor-a", documents=documents, failures=failures, raw=raw)

    monkeypatch.setattr(FakeExtract, "_aextract", extracted)
    urls: list[Any] = ["https://docs.example/a", *([FAILED] if failures else [])]
    async with rig.client(rig.app()) as client:
        result = await call(client, "extract", {"urls": urls, "provider": "vendor-b"})
        read = await call(client, "fetch_raw", {"handle": result["structuredContent"]["handle"]})
    text = result["content"][0]["text"]
    assert len(text) <= result_budget("extract"), "the note counts towards the result size"
    ignored, note = MSG_VENDOR_IGNORED.format(names="provider") + " ", result["structuredContent"]["note"]
    assert note.startswith(ignored), "what the call did otherwise comes first, and the cut note is kept"
    note = note.removeprefix(ignored)
    assert result["structuredContent"]["truncated"] is True and note.startswith("Cut to fit."), note
    assert ("fetch_raw" in json.dumps(result)) is (case == "kept") is (read["isError"] is False), note
    assert "text=true" not in note, "the Gateway's fetch_raw takes no text"
    assert case == "kept" or note.endswith(MSG_UNKEPT[WHY[case]].strip()), note


NOTED = {
    "Ignored provider": {"provider": "exa"},
    "Ran without search_depth": {"search_depth": "lite", "recency": "week"},
    "from the general web": {"index": "news", "provider": "exa"},
}
"""What a note says, to the arguments that Nimble alone cannot honor as asked; the last pair adds two notes."""


@pytest.mark.parametrize("says", NOTED)
async def test_a_result_just_under_the_limit_stays_under_it_with_a_note(
    rig: Rig, holding: Holding, monkeypatch: pytest.MonkeyPatch, says: str
) -> None:
    size = 0

    async def answered(self: NimbleProvider, request: SearchRequest) -> SearchResponse:
        if request.index is not None:
            raise ProviderError("nimble", "the index is down")
        found = SearchResult(title="t", url="https://docs.example/a", content="w" * size)
        return SearchResponse(provider="nimble", query=request.query, results=[found], raw={"blob": "x"})

    monkeypatch.setattr(NimbleProvider, "_asearch", answered)
    limit = result_budget("search")
    async with rig.client(holding("nimble")) as client:
        empty = await call(client, "search", {"query": "q"})
        size = limit - len(empty["content"][0]["text"]) - 40
        plain = await call(client, "search", {"query": "q"})
        noted = await call(client, "search", {"query": "q", **NOTED[says]})
    assert plain["structuredContent"]["truncated"] is False and len(plain["content"][0]["text"]) > limit - 60
    assert says in noted["structuredContent"]["note"] and len(noted["content"][0]["text"]) <= limit
