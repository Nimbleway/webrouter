"""``up`` serves the REST API on its data listener, as a real process over the fake vendor (:mod:`.fake_up`)."""

from __future__ import annotations

import signal
import threading
from pathlib import Path

import httpx
import pytest

from tests.gateway.server.conftest import Up, _reservation_states, _search, _try, _wait_for
from tests.gateway.server.fake_up import (
    BACKEND_TEXT,
    FAILED_URL,
    GRACE_VARIABLE,
    SETTLE_VARIABLE,
    SLOW,
    STALL_VARIABLE,
    STARTED_VARIABLE,
)
from tests.gateway.server.test_up import STARTUP_SECONDS
from web_router_gateway.api.constants import MSG_FAILURE


def test_a_virtual_key_searches_through_up(running: Up) -> None:
    env, _, token = running
    reply = _search(env, token)
    assert reply.status_code == 200, reply.text
    assert reply.json()["results"][0]["url"].startswith("https://vendor-a.")


def test_a_bad_key_is_refused_before_any_route(running: Up) -> None:
    env, _, token = running
    assert _search(env, token[:-2] + "xx").status_code == 401


@pytest.mark.parametrize("include_raw", [False, True], ids=["shaped", "raw"])
def test_a_failed_url_gives_the_caller_only_the_fixed_message(running: Up, include_raw: bool) -> None:
    env, _, token = running
    url = f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_PORT']}/v1/extract"
    body = {"urls": ["https://docs.example/ok", FAILED_URL], "provider": "vendor-a", "include_raw": include_raw}
    reply = httpx.post(url, json=body, headers={"Authorization": f"Bearer {token}"}, timeout=STARTUP_SECONDS)
    assert reply.status_code == 200 and BACKEND_TEXT not in reply.text, reply.text
    sent = reply.json()
    assert "raw" not in sent and [d["url"] for d in sent["documents"]] == ["https://docs.example/ok"]
    assert [f["error"] for f in sent["failures"]] == [MSG_FAILURE.format(kind="upstream")]


CUT_OFF = {GRACE_VARIABLE: "0.3"}
STALLED = {**CUT_OFF, STALL_VARIABLE: "1"}


TERM, TWICE = (signal.SIGTERM,), (signal.SIGTERM, signal.SIGINT)


@pytest.mark.parametrize(
    ("stop_env", "stops", "state"),
    [
        ({}, TERM, "settled"),
        ({}, TWICE, "settled"),
        (CUT_OFF, TERM, "settled"),
        (STALLED, TERM, "released"),
        ({**STALLED, SETTLE_VARIABLE: "0.1"}, TERM, "held"),
    ],
    ids=["drained", "second-signal", "cut-off", "cut-off-before-its-hold-landed", "hold-landing-past-the-bound"],
)
def test_a_stop_during_a_call_settles_its_hold_before_the_process_exits(
    running: Up, stop_env: dict[str, str], stops: tuple[signal.Signals, ...], state: str
) -> None:
    """A stop, even a second one, lets the call finish, or cancels it once the grace runs out: a cancelled call that
    sent is charged, and one whose hold lands after the cancel gives it back, unless it lands past the bound."""
    env, process, token = running
    replies: list[httpx.Response | Exception] = []
    call = threading.Thread(target=lambda: replies.append(_try(lambda: _search(env, token, SLOW))))
    call.start()
    _wait_for(Path(env[STARTED_VARIABLE]))
    for stop in stops:
        process.send_signal(stop)
    call.join(timeout=STARTUP_SECONDS)
    assert process.wait(timeout=STARTUP_SECONDS) == 0
    finished = isinstance(replies[0], httpx.Response) and replies[0].status_code == 200
    assert finished is (GRACE_VARIABLE not in stop_env), replies
    assert _reservation_states(env) == [state]
