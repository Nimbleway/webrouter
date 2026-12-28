"""An explicit deny from Bay always holds: with a ``failOpenReason`` beside it, and with ``fail_open`` on or off."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Iterator

import httpx
import pytest

from tests.bay_helpers import bay, check, search, with_fake
from tests.decider_helpers import respond, serve
from web_router import PolicyError

DENY = {"decision": "deny", "reason": "blocked", "failOpenReason": "overloaded"}
EITHER = pytest.mark.parametrize("fail_open", [False, True])


@pytest.fixture(autouse=True)
def _fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield from with_fake(monkeypatch)


ITEM = {"results": [{"id": "input", "decision": "deny", "reason": "blocked"}]}
ITEM_UNDECIDED = {**ITEM, "failOpenReason": "overloaded"}


@EITHER
@pytest.mark.parametrize(
    "handler",
    [bay(query=DENY), bay(query=ITEM), bay(query=ITEM_UNDECIDED), bay(results=DENY)],
    ids=["query", "query item", "query item beside a fail-open reason", "results"],
)
def test_a_whole_deny_with_a_fail_open_reason_blocks_the_call(
    monkeypatch: pytest.MonkeyPatch, handler: object, fail_open: bool
) -> None:
    serve(monkeypatch, handler)
    with pytest.raises(PolicyError, match="blocked"):
        search(fail_open=fail_open)


@EITHER
def test_an_item_denied_with_a_fail_open_reason_is_dropped_whatever_follows(
    monkeypatch: pytest.MonkeyPatch, fail_open: bool
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        sent = json.loads(req.content).get("results")
        if sent is None:
            return respond({"decision": "allow"})
        verdicts = [{"id": r["id"], **(DENY if r["id"] == "results.0" else {"decision": "allow"})} for r in sent]
        return respond({"results": [*verdicts, {"id": "results.0", "failOpenReason": "overloaded"}]})  # said after

    serve(monkeypatch, handler)
    assert [result.url for result in search(fail_open=fail_open).results] == ["https://example.com/1"]


@EITHER
@pytest.mark.parametrize("other", [200, 503], ids=["other half allowed", "other half unanswered"])
def test_a_half_denied_whole_with_a_fail_open_reason_blocks_the_check(
    monkeypatch: pytest.MonkeyPatch, fail_open: bool, other: int
) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        ids = [entry["id"] for entry in json.loads(req.content)["results"]]
        if len(ids) > 1:
            return respond({}, status=413)
        return respond(DENY) if ids == ["results.1"] else respond({"decision": "allow"}, status=other)

    serve(monkeypatch, handler)
    with pytest.raises(PolicyError, match="blocked"):
        check({"results": [{"content": "a"}, {"content": "b"}]}, fail_open=fail_open)


def test_an_item_denied_beside_a_fail_open_reason_keeps_its_reason(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    item = {"id": "results.0", "decision": "deny", "reason": "a named reason"}
    serve(monkeypatch, bay(results={"failOpenReason": "overloaded", "results": [item]}))
    with caplog.at_level(logging.WARNING, logger="web_router"):
        assert len(search(fail_open=True).results) == 1
    assert "a named reason" in caplog.text


def test_a_denied_half_stops_the_other_half(monkeypatch: pytest.MonkeyPatch) -> None:
    async def handler(req: httpx.Request) -> httpx.Response:
        ids = [entry["id"] for entry in json.loads(req.content)["results"]]
        if len(ids) > 1:
            return respond({}, status=413)
        if ids == ["results.1"]:
            await asyncio.sleep(1)  # a deny must not wait for this half's answer
        return respond(DENY if ids == ["results.0"] else {"decision": "allow"})

    serve(monkeypatch, handler)  # type: ignore[arg-type]
    started = time.monotonic()
    with pytest.raises(PolicyError, match="blocked"):
        check({"results": [{"content": "a"}, {"content": "b"}]})
    assert time.monotonic() - started < 0.5
