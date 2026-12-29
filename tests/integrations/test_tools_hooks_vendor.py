"""A router's policy hooks hold for the Claude, OpenAI and LangChain tools, with the backend named by vendor."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from tests.hook_helpers import Refuser
from web_router import WebRouter
from web_router.integrations.anthropic import WebRouterTools as ClaudeTools
from web_router.integrations.openai import WebRouterTools as OpenAITools

pytestmark = pytest.mark.usefixtures("fake_provider", "named_backends")
BLOCKED = "blocked by your organization's policy: named in the call"


def _tools(tools_cls: Any) -> Callable[[WebRouter], str]:
    def search(router: WebRouter) -> str:
        return str(tools_cls(router, vendor="named").call("web_router_search", {"query": "q"}).content)

    return search


def _langchain(router: WebRouter) -> str:
    pytest.importorskip("langchain_core")
    from web_router.integrations.langchain import web_router_tools

    return str(web_router_tools(router, vendor="named")[0].invoke({"query": "q"}))


SEARCHES = {"claude": _tools(ClaudeTools), "openai": _tools(OpenAITools), "langchain": _langchain}


@pytest.mark.parametrize("name", sorted(SEARCHES))
def test_the_hook_sees_the_vendor_named_and_its_refusal_is_the_tools_error(name: str) -> None:
    hook = Refuser(word="named")
    with WebRouter("fake", hooks=[hook]) as router:
        text = SEARCHES[name](router)
    assert BLOCKED in text and "hello" not in text
    assert [call.data.get("provider") for call in hook.calls] == ["named"]


@pytest.mark.parametrize("name", sorted(SEARCHES))
def test_an_allowed_call_goes_to_the_vendor_named(name: str) -> None:
    hook = Refuser(word="nothing")
    with WebRouter("fake", hooks=[hook]) as router:
        text = SEARCHES[name](router)
    assert "hello" in text and [call.data.get("provider") for call in hook.calls] == ["named"]
