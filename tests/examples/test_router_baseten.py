"""examples/router_baseten.py on httpx's mock transport: no key, no network."""

from __future__ import annotations

import asyncio
import math
from dataclasses import replace

import httpx
import pytest

from tests.decider_helpers import TOKEN, request, serve, systemone
from tests.examples.helpers import load_example

baseten = load_example("router_baseten")


def test_route_eval_can_replay_it_as_a_plain_callable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BASETEN_API_KEY", TOKEN)
    monkeypatch.setenv("BASETEN_ROUTER_MODEL", "decision-models/baseten-bison-latest")
    server = serve(monkeypatch, systemone("answer:perplexity"))
    decision = baseten.route(request("who won"))
    assert decision.tools[0] == "answer"
    assert server.body()["model"] == "decision-models/baseten-bison-latest"


def test_a_replay_refuses_a_reply_slower_than_the_routers_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow(req: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.2)  # each HTTP step is quick enough; the whole call is not
        return systemone("answer:perplexity")(req)

    monkeypatch.setenv("BASETEN_API_KEY", TOKEN)
    monkeypatch.setattr(baseten, "config", lambda: {"preset": "baseten", "timeout_s": 0.05})
    serve(monkeypatch, slow)  # type: ignore[arg-type]
    with pytest.raises(TimeoutError):
        baseten.route(replace(request("who won"), deadline_s=math.inf))  # as route-eval asks
