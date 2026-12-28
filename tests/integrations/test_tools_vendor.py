"""The Claude and OpenAI tools (one shared builder) and the LangChain toolkit take each backend by its vendor name."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.conftest import FakeAnswerProvider, FakeExtractProvider, FakeProvider
from web_router import WebRouter
from web_router.integrations.openai import WebRouterTools
from web_router.registry import (
    register_extract_provider,
    register_provider,
    unregister_extract_provider,
    unregister_provider,
)
from web_router.registry_answer import register_answer_provider, unregister_answer_provider

CALLS = {
    "provider": ("web_router_search", {"query": "q"}),
    "extract_provider": ("web_router_extract", {"urls": ["https://example.com"]}),
    "answer_provider": ("web_router_answer", {"query": "q"}),
}
"""Each provider name, and a call to the tool it picks the backend of."""


class Named(FakeProvider):
    name = "named"


class NamedExtract(FakeExtractProvider):
    name = "named"


class NamedAnswer(FakeAnswerProvider):
    name = "named"


@pytest.fixture(autouse=True)
def providers() -> Iterator[None]:
    for name, search, extract, answer in [
        ("fake", FakeProvider, FakeExtractProvider, FakeAnswerProvider),
        ("named", Named, NamedExtract, NamedAnswer),
    ]:
        register_provider(name, search)
        register_extract_provider(name, extract)
        register_answer_provider(name, answer)
    yield
    for name in ("fake", "named"):
        unregister_provider(name)
        unregister_extract_provider(name)
        unregister_answer_provider(name)


@pytest.mark.parametrize("old", list(CALLS))
def test_a_tool_calls_the_backend_named_under_its_vendor_name(old: str) -> None:
    tools = WebRouterTools(
        WebRouter("fake"), methods=("search", "extract", "answer"), **{old.replace("provider", "vendor"): "named"}
    )

    result = tools.call(*CALLS[old])

    assert not result.is_error
    assert result.provider == "named"


def test_the_vendor_is_also_the_extract_and_answer_backend_when_it_serves_them() -> None:
    tools = WebRouterTools(WebRouter("fake"), methods=("search", "extract", "answer"), vendor="named")

    assert (tools.extract_provider, tools.answer_provider) == ("named", "named")


@pytest.mark.parametrize("old", list(CALLS))
def test_both_names_of_one_backend_are_refused_as_the_client_refuses_them(old: str) -> None:
    new = old.replace("provider", "vendor")

    with pytest.raises(TypeError, match=f"pass {new}= or {old}=, not both"):
        WebRouterTools(WebRouter("fake"), methods=("search", "extract", "answer"), **{old: "named", new: "named"})


def test_the_langchain_toolkit_extracts_on_the_backend_named_under_either_name() -> None:
    pytest.importorskip("langchain_core")
    from web_router.integrations.langchain import web_router_tools

    for name in ("extract_provider", "extract_vendor"):  # no other test passes extract_provider to the toolkit
        _, extract = web_router_tools(WebRouter("fake"), **{name: "named"})
        message = extract.invoke(
            {"type": "tool_call", "name": extract.name, "args": CALLS["extract_provider"][1], "id": "1"}
        )
        assert message.artifact.provider == "named"

    with pytest.raises(TypeError, match="pass extract_vendor= or extract_provider=, not both"):
        web_router_tools(WebRouter("fake"), extract_provider="named", extract_vendor="named")
