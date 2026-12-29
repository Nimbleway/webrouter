"""Bay checks sent again in halves after a 413: one deadline for all of them, and a block in one stops the rest."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from tests.bay_helpers import bay_on, check
from tests.decider_helpers import respond, serve
from web_router import ConfigurationError, PolicyError, PolicyUnavailableError
from web_router.hooks_bay import BayHook
from web_router.hooks_bay_results import checked_data


@pytest.fixture(autouse=True)
def _bay_on(monkeypatch: pytest.MonkeyPatch) -> None:
    bay_on(monkeypatch)


@pytest.mark.parametrize("fail_open", [False, True])
def test_resends_share_one_timeout_and_fail_open_keeps_the_verdicts_already_in(
    monkeypatch: pytest.MonkeyPatch, fail_open: bool
) -> None:
    async def slow(req: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.2)
        sent = json.loads(req.content)["results"]
        return (
            respond({}, status=413)
            if len(sent) > 1
            else respond({"results": [{"id": sent[0]["id"], "decision": "deny"}]})
        )

    monkeypatch.setattr("web_router.hooks_bay.BAY_TIMEOUT_S", 0.5)
    serve(monkeypatch, slow)  # type: ignore[arg-type]
    sent = {"results": [{"content": "a"}, {"content": "b"}, {"content": "c"}]}
    if not fail_open:
        with pytest.raises(PolicyUnavailableError):
            check(sent)
        return
    assert check(sent, fail_open=True) == {"results": [{"content": "b"}, {"content": "c"}]}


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
        with pytest.raises(PolicyError):
            await checked_data(BayHook.from_env(), "extract", "r1", {"results": [{"content": c} for c in "abcd"]})
        sent = len(server.requests)
        await asyncio.sleep(0.3)
        return sent, len(server.requests)

    server = serve(monkeypatch, handler)  # type: ignore[arg-type]
    sent, later = asyncio.run(blocked_then_count())
    assert later == sent


def test_a_half_allowed_whole_counts_beside_a_half_with_verdicts(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        ids = [entry["id"] for entry in json.loads(req.content)["results"]]
        if len(ids) > 2:
            return respond({}, status=413)
        if "results.0" not in ids:
            return respond({"decision": "allow"})
        return respond({"results": [{"id": i, "decision": "deny" if i == "results.0" else "allow"} for i in ids]})

    serve(monkeypatch, handler)  # type: ignore[arg-type]
    assert check({"results": [{"content": c} for c in "abc"]}) == {"results": [{"content": "b"}, {"content": "c"}]}


def test_a_setup_error_in_one_half_wins_over_no_answer_in_the_other(monkeypatch: pytest.MonkeyPatch) -> None:
    async def handler(req: httpx.Request) -> httpx.Response:
        ids = [entry["id"] for entry in json.loads(req.content)["results"]]
        if len(ids) > 2:
            return respond({}, status=413)
        if "results.0" in ids:
            return respond({}, status=500)  # no answer, first
        await asyncio.sleep(0.1)
        return respond({}, status=401)  # a wrong key, later

    serve(monkeypatch, handler)  # type: ignore[arg-type]
    with pytest.raises(ConfigurationError):
        check({"results": [{"content": c} for c in "abcd"]})
