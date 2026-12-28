"""When Bay gives no decision: the call is refused, or with ``fail_open`` let through with a warning. Offline."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator

import httpx
import pytest

from tests.bay_helpers import URL, Handler, bay, search, with_fake
from tests.decider_helpers import TOKEN, respond, serve
from web_router import PolicyUnavailableError


@pytest.fixture(autouse=True)
def _fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield from with_fake(monkeypatch)


async def _slow(req: httpx.Request) -> httpx.Response:
    await asyncio.sleep(5)
    return respond({"decision": "allow"})


NO_DECISION = [
    pytest.param(_slow, id="timeout"),
    pytest.param(lambda req: respond({}, status=503), id="5xx"),
    pytest.param(lambda req: respond({"decision": "maybe"}), id="no-decision"),
    pytest.param(lambda req: respond(raw=b"<html>", **{"content-type": "text/html"}), id="not-json"),
    pytest.param(bay(query={"results": [{"id": "input", "decision": "allow"}]}), id="item-verdicts-on-a-query"),
    pytest.param(bay(results={"results": [{"id": "unknown", "decision": "deny"}]}), id="unknown-id"),
    pytest.param(bay(query={"decision": "allow", "failOpenReason": "overloaded"}), id="fail-open-reason"),
    pytest.param(bay(query={"decision": "allow", "failOpenReason": ""}), id="empty-fail-open-reason"),
    pytest.param(
        bay(results={"results": [{"id": "results.0", "decision": "allow", "failOpenReason": "overloaded"}]}),
        id="item-allow-with-fail-open-reason",
    ),
    pytest.param(
        bay(results={"failOpenReason": "overloaded", "results": [{"id": "results.0", "decision": "deny"}]}),
        id="fail-open-with-results",
    ),
]


@pytest.mark.parametrize("handler", NO_DECISION)
def test_no_decision_refuses_the_call(monkeypatch: pytest.MonkeyPatch, handler: Handler) -> None:
    serve(monkeypatch, handler)  # type: ignore[arg-type]
    monkeypatch.setattr("web_router.hooks_bay.BAY_TIMEOUT_S", 0.05)
    with pytest.raises(PolicyUnavailableError) as caught:
        search()
    assert str(caught.value).startswith("Refused: the policy service did not answer")
    assert "organization's policy" not in str(caught.value) and URL not in str(caught.value)


@pytest.mark.parametrize("handler", [case for case in NO_DECISION if case.id != "fail-open-with-results"])
def test_fail_open_lets_the_call_through_with_a_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, handler: Handler
) -> None:
    serve(monkeypatch, handler)  # type: ignore[arg-type]
    monkeypatch.setattr("web_router.hooks_bay.BAY_TIMEOUT_S", 0.05)
    with caplog.at_level(logging.WARNING, logger="web_router"):
        response = search(fail_open=True)
    assert len(response.results) == 2 and response.raw == {"from": "vendor"}
    assert "did not answer, so the call goes through" in caplog.text
    assert URL not in caplog.text and TOKEN not in caplog.text


@pytest.mark.parametrize("fail_open", [False, True])
def test_an_allow_passes_either_way(monkeypatch: pytest.MonkeyPatch, fail_open: bool) -> None:
    serve(monkeypatch, bay())
    assert len(search(fail_open=fail_open).results) == 2


@pytest.mark.parametrize("fail_open", [False, True])
def test_a_wrong_key_stops_the_call_either_way(monkeypatch: pytest.MonkeyPatch, fail_open: bool) -> None:
    serve(monkeypatch, lambda req: respond({}, status=401))
    with pytest.raises(Exception, match=r"Bay refused the check \(HTTP 401\)"):
        search(fail_open=fail_open)


def test_items_bay_leaves_undecided_warn_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    serve(monkeypatch, bay(results={"results": [{"id": "results.0", "decision": "allow"}]}))
    with caplog.at_level(logging.WARNING, logger="web_router"):
        assert len(search(fail_open=True).results) == 2
    assert caplog.text.count("did not answer, so the call goes through") == 1


def test_failing_open_still_drops_the_items_bay_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, NO_DECISION[-1].values[0])  # type: ignore[arg-type]
    assert len(search(fail_open=True).results) == 1
