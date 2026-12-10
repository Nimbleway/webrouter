"""Bay checks sent again in halves after a 413: one deadline for all of them, and a block in one stops the rest."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from tests.decider_helpers import bay_on, respond, serve
from tests.test_bay import URL, check
from web_router import BayPolicyError
from web_router.bay import acheck_data, bay_from_env


@pytest.fixture(autouse=True)
def _bay_on(monkeypatch: pytest.MonkeyPatch) -> None:
    bay_on(monkeypatch, URL)


def test_resends_share_one_timeout_and_keep_the_verdicts_already_in(monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow(req: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.2)
        sent = json.loads(req.content)["results"]
        return (
            respond({}, status=413)
            if len(sent) > 1
            else respond({"results": [{"id": sent[0]["id"], "decision": "deny"}]})
        )

    monkeypatch.setattr("web_router.bay.BAY_TIMEOUT_S", 0.5)
    serve(monkeypatch, slow)  # type: ignore[arg-type]
    assert check({"results": [{"content": "a"}, {"content": "b"}, {"content": "c"}]}) == {
        "results": [{"content": "b"}, {"content": "c"}]
    }


def test_a_block_in_one_half_stops_the_other(monkeypatch: pytest.MonkeyPatch) -> None:
    async def handler(req: httpx.Request) -> httpx.Response:
        ids = [entry["id"] for entry in json.loads(req.content)["results"]]
        if "results.2" in ids and len(ids) > 1:
            await asyncio.sleep(0.1)
        return (
            respond({}, status=413)
            if len(ids) > 1
            else respond({"decision": "deny" if ids == ["results.0"] else "allow"})
        )

    async def blocked_then_count() -> tuple[int, int]:
        bay = bay_from_env({"client": "t"})
        assert bay is not None
        with pytest.raises(BayPolicyError):
            await acheck_data(bay, "extract", "r1", {"results": [{"content": c} for c in "abcd"]})
        sent = len(server.requests)
        await asyncio.sleep(0.3)
        return sent, len(server.requests)

    server = serve(monkeypatch, handler)  # type: ignore[arg-type]
    sent, later = asyncio.run(blocked_then_count())
    assert later == sent
