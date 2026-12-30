"""Anchor browse provider tests: what a task sends, and the live checks.

The mapping is ``start_url``, ``output_schema`` and ``max_steps``, checked
against live tasks on 2026-12-10. Polling, Anchor's states, the session each
task leaves running and cancelling are in ``test_anchor_browse_lifecycle.py``,
and what a task cost in ``test_anchor_browse_cost.py``; the recorded payloads
all three use are in ``_anchor_browse.py``.

The live tests at the bottom are the checks that confirm the mapping.
"""

from __future__ import annotations

import os
from typing import Any

import httpx
import pytest

from tests.providers._anchor_browse import (  # noqa: F401  (fixtures)
    KEY,
    SCHEMA,
    START,
    TASK,
    Anchor,
    key,
    no_waiting,
    provider_on,
)
from web_router.exceptions import UnsupportedParameterError
from web_router.types import BrowseRequest

pytestmark = pytest.mark.usefixtures("no_waiting")


# -- What gets sent ----------------------------------------------------------


@pytest.mark.usefixtures("key")
def test_the_task_is_the_prompt_and_each_option_has_its_own_field() -> None:
    api = Anchor()

    provider_on(api).submit(BrowseRequest(task=TASK, start_url=START, output_schema=SCHEMA, max_steps=5))

    assert api.bodies == [{"prompt": TASK, "url": START, "output_schema": SCHEMA, "max_steps": 5, "async": True}]
    assert api.headers[0]["anchor-api-key"] == KEY


@pytest.mark.usefixtures("key")
def test_a_task_with_no_options_sends_only_the_prompt() -> None:
    api = Anchor()

    provider_on(api).submit(BrowseRequest(task=TASK))

    assert api.bodies == [{"prompt": TASK, "async": True}]


@pytest.mark.usefixtures("key")
def test_provider_options_reach_anchor_but_cannot_make_the_task_block() -> None:
    """A blocking task answers with no workflow id, which would leave nothing to poll or cancel."""
    api = Anchor()

    provider_on(api).submit(
        BrowseRequest(task=TASK, provider_options={"agent": "openai-cua", "model": "gpt-5", "async": False})
    )

    assert api.bodies == [{"prompt": TASK, "agent": "openai-cua", "model": "gpt-5", "async": True}]


@pytest.mark.usefixtures("key")
def test_a_domain_list_is_refused_before_anything_is_billed() -> None:
    api = Anchor()

    with pytest.raises(UnsupportedParameterError):
        provider_on(api).submit(BrowseRequest(task=TASK, allowed_domains=["example.com"]))
    assert api.calls == []


# -- Live ----------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("ANCHOR_API_KEY"), reason="ANCHOR_API_KEY not set")
def test_live_browse_answers_a_simple_task() -> None:
    from tests.conftest import billing_aware
    from web_router import WebRouter

    with WebRouter() as router, billing_aware("anchor"):
        response = router.browse(
            "What is the main heading (h1) of this page? Answer with the heading text only.",
            provider="anchor",
            start_url="https://example.com",
            timeout=300,
        )

    assert response.provider == "anchor"
    assert response.answer
    assert "example" in response.answer.lower()
    assert response.request_id
    session = _assert_session_ended(response.raw)
    assert response.cost_source == "reported"
    assert response.cost_usd == pytest.approx(float(session["credits_used"])), "what Anchor still says it cost"
    assert response.cost_usd > 0.01, "more than the browser alone: its seconds, its data and the agent's steps"


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("ANCHOR_API_KEY"), reason="ANCHOR_API_KEY not set")
def test_live_browse_answers_in_the_schema_within_the_step_limit() -> None:
    from tests.conftest import billing_aware
    from web_router import WebRouter

    max_steps = 5
    with WebRouter() as router, billing_aware("anchor"):
        response = router.browse(
            "Report the page's main heading (h1).",
            provider="anchor",
            start_url="https://example.com",
            output_schema=SCHEMA,
            max_steps=max_steps,
            timeout=300,
        )

    assert isinstance(response.structured, dict)
    assert "example" in str(response.structured.get("heading", "")).lower()
    assert response.raw is not None
    assert 0 < response.raw[0]["result"]["steps"] <= max_steps
    _assert_session_ended(response.raw)


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("ANCHOR_API_KEY"), reason="ANCHOR_API_KEY not set")
def test_live_cancel_stops_the_task() -> None:
    from tests.conftest import billing_aware
    from web_router import WebRouter

    with WebRouter() as router, billing_aware("anchor"):
        job = router.submit_browse(
            "Open each of the first 10 links on this page one by one and summarize each.",
            provider="anchor",
            start_url="https://news.ycombinator.com",
            max_steps=30,
        )
        progress = job.status()
        for _ in range(20):
            if job.cancel():
                break
            progress = job.status()
            assert not progress.is_terminal, "the task finished before it could be cancelled"
        else:
            pytest.fail("Anchor never reported the task's session")
        for _ in range(30):
            progress = job.status()
            if progress.is_terminal:
                break

    assert progress.state == "cancelled"


def _assert_session_ended(raw: list[dict[str, Any]] | None) -> dict[str, Any]:
    """The session Anchor opened for the task is no longer running once the task's answer is in; as Anchor reads it."""
    assert raw is not None
    session_id = raw[0]["sessionId"]
    response = httpx.get(
        f"https://api.anchorbrowser.io/v1/sessions/{session_id}",
        headers={"anchor-api-key": os.environ["ANCHOR_API_KEY"]},
        timeout=30,
    )
    response.raise_for_status()
    session: dict[str, Any] = response.json()["data"]
    assert session["status"] != "running"
    return session
