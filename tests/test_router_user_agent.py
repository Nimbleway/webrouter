"""The remote router and the built-in deciders name WebRouter as their ``User-Agent``, unless one is configured."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from tests.routing_remote_helpers import KEY, Canned, ask, canned
from web_router.constants_user_agent import WEB_ROUTER_USER_AGENT
from web_router.routing import remote
from web_router.routing.decider_http import endpoint, post_json
from web_router.routing.remote import RemoteRouter

DECISION = b'{"schema": 1, "tools": ["extract"]}'


def _user_agent(answer: Canned) -> str:
    _, headers = answer.seen[0]
    return next(value for name, value in headers.items() if name.lower() == "user-agent")


def test_the_remote_router_names_webrouter_as_its_user_agent() -> None:
    answer = Canned(body=DECISION)
    with canned(answer) as base:
        ask(RemoteRouter(url=base, api_key=KEY))
    assert _user_agent(answer) == WEB_ROUTER_USER_AGENT


def test_the_remote_router_keeps_a_configured_user_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(remote, "request_headers", lambda key: {"user-agent": "mine"})
    answer = Canned(body=DECISION)
    with canned(answer) as base:
        ask(RemoteRouter(url=base, api_key=KEY))
    assert _user_agent(answer) == "mine"


def _post(base: str, **headers: str) -> None:
    target = endpoint("acme", base, "/decide", api_key=KEY, api_key_env=None, timeout_s=1.0)
    asyncio.run(post_json(replace(target, headers={**target.headers, **headers}), {"q": 1}, 1.0))


def test_a_decider_call_names_webrouter_as_its_user_agent() -> None:
    answer = Canned()
    with canned(answer) as base:
        _post(base)
    assert _user_agent(answer) == WEB_ROUTER_USER_AGENT


def test_a_decider_call_keeps_a_configured_user_agent() -> None:
    answer = Canned()
    with canned(answer) as base:
        _post(base, **{"User-Agent": "mine"})
    assert _user_agent(answer) == "mine"
