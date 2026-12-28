"""A call's renewals, of its budget holds and of its claim, share the worker threads and end with the call."""

from __future__ import annotations

import asyncio
import threading

import pytest
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.gateway.execution.conftest import WIDE, Rig, new_id, search

from web_router_gateway import periodic
from web_router_gateway.execution import pipeline
from web_router_gateway.requests import ClaimStore, guard


@pytest.fixture
def release() -> threading.Event:
    """Ends the stuck renewals. The test sets it: its loop waits for the shared threads as it closes."""
    return threading.Event()


@pytest.fixture
def stuck(vendor: FakeVendor, release: threading.Event, monkeypatch: pytest.MonkeyPatch) -> dict[str, threading.Thread]:
    """Make both renewals start during a call and hang past its end; by name, the thread each one runs on."""
    ran: dict[str, threading.Thread] = {}

    def hanging(name: str) -> None:
        ran[name] = threading.current_thread()
        release.wait(10)

    monkeypatch.setattr(pipeline, "renew_holds", lambda *_: hanging("holds"))
    monkeypatch.setattr(ClaimStore, "renew", lambda *_: hanging("claim"))
    monkeypatch.setattr(pipeline, "HOLD_RENEW_SECONDS", 0.01)
    monkeypatch.setattr(guard, "RENEW_FRACTION", 1_000_000)
    vendor.script("vendor-a", "search", Step.ok(delay_s=0.5))
    return ran


async def test_a_calls_renewals_run_on_the_shared_worker_threads(
    rig: Rig, stuck: dict[str, threading.Thread], release: threading.Event
) -> None:
    await rig.executor().run(WIDE, search("call"), request_id=new_id(), retry_key="retry-1")
    release.set()
    # The shared pool's threads are not daemons; one started for a single step is.
    assert {name: thread.daemon for name, thread in stuck.items()} == {"holds": False, "claim": False}


async def test_a_call_that_ends_during_its_renewals_logs_no_stop_warning(
    rig: Rig,
    stuck: dict[str, threading.Thread],
    release: threading.Event,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(periodic, "STOP_SECONDS", 0.05)
    await rig.executor().run(WIDE, search("call"), request_id=new_id(), retry_key="retry-1")
    await asyncio.sleep(0.3)  # past the wait a stop would make
    release.set()
    assert stuck.keys() == {"holds", "claim"}
    assert periodic.MSG_GAVE_UP % "" not in caplog.text
