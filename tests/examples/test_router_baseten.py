"""examples/router_baseten.py on httpx's mock transport: no key, no network."""

from __future__ import annotations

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
