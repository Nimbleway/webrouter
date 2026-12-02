"""Call hooks on ``WebRouter`` and ``AsyncWebRouter``: what they see, how they refuse, how they filter.

Each tool's ``auto`` runs over the three fake members of ``tests.routing_helpers``,
``first`` and ``second`` failing before they send anything and ``third``
answering, so the members called show whether a hook stopped the call.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.routing_helpers import MEMBERS, Tool
from web_router import AsyncWebRouter, HookedCall, HookRefusedError, WebRouter
from web_router.exceptions import ConfigurationError

ARGS: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {
    "search": (("who won",), {}),
    "extract": ((["https://a.test", "https://b.test"],), {}),
    "answer": (("who won",), {}),
    "research": (("who won",), {}),
    "browse": (("book a table",), {"start_url": "https://c.test"}),
}
SEEN: dict[str, tuple[str | None, tuple[str, ...]]] = {
    "search": ("who won", ()),
    "extract": (None, ("https://a.test", "https://b.test")),
    "answer": ("who won", ()),
    "research": ("who won", ()),
    "browse": ("book a table", ("https://c.test",)),
}


def _router(cls: type, hooks: list[object]) -> Any:
    return cls(provider_config={"auto": {"chain": list(MEMBERS)}}, hooks=hooks)


def _call(router: WebRouter, tool: Tool) -> Any:
    args, options = ARGS[tool.name]
    return getattr(router, tool.name)(*args, **options)


async def _acall(router: AsyncWebRouter, tool: Tool) -> Any:
    args, options = ARGS[tool.name]
    return await getattr(router, tool.name)(*args, **options)


class Recorder:
    def __init__(self) -> None:
        self.before: list[HookedCall] = []
        self.after: list[tuple[HookedCall, Any]] = []

    def before_call(self, call: HookedCall) -> None:
        self.before.append(call)

    def after_call(self, call: HookedCall, response: Any) -> None:
        self.after.append((call, response))


class Refuse:
    name = "site-policy"

    def before_call(self, call: HookedCall) -> None:
        raise HookRefusedError("blocked site")


def test_a_hook_sees_the_call_and_its_response(tool: Tool, called: list[str]) -> None:
    recorder = Recorder()
    response = _call(_router(WebRouter, [recorder]), tool)
    (call,) = recorder.before
    assert (call.tool, (call.query, call.urls)) == (tool.name, SEEN[tool.name])
    ((after_call, seen_response),) = recorder.after
    assert after_call is call
    assert seen_response.provider == response.provider == "third"


def test_a_refusal_stops_the_call_before_any_backend_runs(tool: Tool, called: list[str]) -> None:
    with pytest.raises(HookRefusedError, match="refused by site-policy: blocked site") as raised:
        _call(_router(WebRouter, [Refuse(), Recorder()]), tool)
    assert (raised.value.hook, raised.value.reason) == ("site-policy", "blocked site")
    assert called == []


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_after_call_hands_on_the_response_it_returns(tool: Tool, called: list[str]) -> None:
    class Relabel:
        def after_call(self, call: HookedCall, response: Any) -> Any:
            return response.model_copy(update={"results": []})

    recorder = Recorder()
    response = _call(_router(WebRouter, [Relabel(), recorder]), tool)
    assert response.results == []
    assert recorder.after[0][1].results == []  # the next hook sees the filtered one
    assert response.elapsed_s is not None  # still metered after the hooks


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_after_call_may_refuse_the_response(tool: Tool, called: list[str]) -> None:
    class RefuseResponse:
        def after_call(self, call: HookedCall, response: Any) -> Any:
            raise HookRefusedError("links to a blocked site")

    with pytest.raises(HookRefusedError, match="RefuseResponse: links to a blocked site"):
        _call(_router(WebRouter, [RefuseResponse()]), tool)


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_after_call_must_return_the_same_type(tool: Tool, called: list[str]) -> None:
    class Wrong:
        def after_call(self, call: HookedCall, response: Any) -> Any:
            return {"results": []}

    with pytest.raises(ConfigurationError, match=r"Wrong\.after_call returned dict"):
        _call(_router(WebRouter, [Wrong()]), tool)


@pytest.mark.parametrize("tool", ["search"], indirect=True)
def test_a_coroutine_hook_on_the_sync_router_is_a_configuration_error(tool: Tool, called: list[str]) -> None:
    class Async:
        async def before_call(self, call: HookedCall) -> None:
            return None

    with pytest.raises(ConfigurationError, match="use AsyncWebRouter"):
        _call(_router(WebRouter, [Async()]), tool)
    assert called == []


async def test_the_async_router_awaits_coroutine_hooks(tool: Tool, called: list[str]) -> None:
    seen: list[str] = []

    class Async:
        async def before_call(self, call: HookedCall) -> None:
            seen.append(f"before:{call.tool}")

        async def after_call(self, call: HookedCall, response: Any) -> None:
            seen.append(f"after:{response.provider}")

    await _acall(_router(AsyncWebRouter, [Async()]), tool)
    assert seen == [f"before:{tool.name}", "after:third"]


async def test_an_async_refusal_stops_the_call(tool: Tool, called: list[str]) -> None:
    with pytest.raises(HookRefusedError, match="site-policy"):
        await _acall(_router(AsyncWebRouter, [Refuse()]), tool)
    assert called == []
