"""``up`` serves the REST API on its data listener, as a real process over the fake vendor (:mod:`.fake_up`)."""

from __future__ import annotations

import signal
import threading
from pathlib import Path

import httpx
import pytest

from tests.gateway.server.conftest import Up, _reservation_states, _search, _try, _wait_for
from tests.gateway.server.fake_up import (
    ANSWERED,
    CLOSED_VARIABLE,
    GRACE_VARIABLE,
    SETTLE_VARIABLE,
    SLOW,
    SLOW_SECONDS,
    STALL_VARIABLE,
    STARTED_VARIABLE,
)
from tests.gateway.server.test_up import STARTUP_SECONDS
from web_router_gateway.api.routes import REQUEST_ID


def test_a_virtual_key_searches_through_up(running: Up) -> None:
    reply = _search(running.env, running.token)
    assert reply.status_code == 200, reply.text
    assert reply.json()["results"][0]["url"].startswith("https://vendor-a.")


def test_a_forwarded_address_from_a_direct_client_is_not_believed(running: Up) -> None:
    """In direct mode the peer is the client, so a range-restricted key cannot get in by naming an address."""
    reply = _search(running.env, running.restricted, **{"X-Forwarded-For": "10.1.2.3"})
    assert reply.status_code == 403 and reply.json()["error"]["code"] == "ip_not_allowed", reply.text


CUT_OFF = {GRACE_VARIABLE: "0.3"}
STALLED = {**CUT_OFF, STALL_VARIABLE: "1"}
TERM, TWICE = (signal.SIGTERM,), (signal.SIGTERM, signal.SIGINT)


@pytest.mark.parametrize(
    ("stop_env", "stops", "state", "at_close"),
    [
        ({}, TERM, "settled", "settled"),
        ({}, TWICE, "settled", "settled"),
        (CUT_OFF, TERM, "settled", "settled"),
        (STALLED, TERM, "released", "released"),
        ({**STALLED, SETTLE_VARIABLE: "0.1"}, TERM, "held", ""),
    ],
    ids=["drained", "second-signal", "cut-off", "cut-off-before-its-hold-landed", "hold-landing-past-the-bound"],
)
def test_a_stop_during_a_call_settles_its_hold_before_the_process_exits(
    running: Up, stop_env: dict[str, str], stops: tuple[signal.Signals, ...], state: str, at_close: str
) -> None:
    """A stop, even a second one, lets the call finish, or cancels it once the grace runs out: a cancelled call that
    sent is charged, and one whose hold lands after the cancel gives it back, unless it lands past the bound. A call
    cut off is told so. The routers close on the serving loop, once the calls cut off are done or the bound is up."""
    env, process = running.env, running.process
    replies: list[httpx.Response | Exception] = []
    call = threading.Thread(target=lambda: replies.append(_try(lambda: _search(env, running.token, SLOW))))
    call.start()
    _wait_for(Path(env[STARTED_VARIABLE]))
    for stop in stops:
        process.send_signal(stop)
    call.join(timeout=STARTUP_SECONDS)
    assert process.wait(timeout=STARTUP_SECONDS) == 0
    reply = replies[0]
    assert isinstance(reply, httpx.Response), reply
    if GRACE_VARIABLE in stop_env:
        assert reply.status_code == 503 and reply.json()["error"]["code"] == "gateway_stopping", reply.text
        assert reply.headers[REQUEST_ID] == reply.json()["error"]["request_id"]
    else:
        assert reply.status_code == 200, reply.text
    assert _reservation_states(env) == [state]
    closed = Path(env[CLOSED_VARIABLE]).read_text(encoding="utf-8").splitlines()
    assert closed and set(closed) == {f"True {at_close}"}, closed


def test_a_caller_that_hangs_up_leaves_its_call_to_finish_and_settle(running: Up) -> None:
    """Only a stop cuts a call off: one whose caller disconnects is still answered by the vendor and charged."""
    env = running.env
    with pytest.raises(httpx.ReadTimeout):
        httpx.post(
            f"http://127.0.0.1:{env['WEB_ROUTER_GATEWAY_PORT']}/v1/search",
            json={"query": SLOW, "provider": "vendor-a"},
            headers={"Authorization": f"Bearer {running.token}"},
            timeout=SLOW_SECONDS / 4,
        )
    started = Path(env[STARTED_VARIABLE])
    running.process.send_signal(signal.SIGTERM)  # the grace outlasts the call, so it is not cut off
    assert running.process.wait(timeout=STARTUP_SECONDS) == 0
    assert started.read_text(encoding="utf-8") == ANSWERED
    assert _reservation_states(env) == ["settled"]
