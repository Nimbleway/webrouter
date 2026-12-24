"""The LangChain tools take the vendor names, ``vendor`` and ``vendor_options``, beside the provider ones."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

pytest.importorskip("langchain_core")

from pydantic import Field

from tests.conftest import FakeAnswerProvider, FakeExtractProvider, FakeProvider
from web_router import AsyncWebRouter, WebRouter
from web_router.integrations.langchain import WebRouterAnswer, WebRouterExtract, WebRouterSearch, web_router_tools
from web_router.registry import (
    register_extract_provider,
    register_provider,
    unregister_extract_provider,
    unregister_provider,
)
from web_router.registry_answer import register_answer_provider, unregister_answer_provider

TOOLS = [WebRouterSearch, WebRouterExtract, WebRouterAnswer]


class Named(FakeProvider):
    name = "named"


class NamedExtract(FakeExtractProvider):
    name = "named"


class NamedAnswer(FakeAnswerProvider):
    name = "named"


CALLS: dict[Any, dict[str, Any]] = {
    WebRouterSearch: {"query": "q"},
    WebRouterExtract: {"urls": ["https://example.com"]},
    WebRouterAnswer: {"query": "q"},
}


@pytest.fixture(autouse=True)
def providers() -> Iterator[None]:
    register_provider("named", Named)
    register_extract_provider("named", NamedExtract)
    register_answer_provider("named", NamedAnswer)
    yield
    unregister_provider("named")
    unregister_extract_provider("named")
    unregister_answer_provider("named")


@pytest.mark.parametrize("tool_cls", TOOLS)
def test_a_tool_takes_the_vendor_names(tool_cls: Any) -> None:
    tool = tool_cls(vendor="named", vendor_options={"category": "news"})
    assert (tool.provider, tool.provider_options) == ("named", {"category": "news"})


@pytest.mark.parametrize("tool_cls", TOOLS)
@pytest.mark.parametrize(
    ("new", "old", "value"), [("vendor", "provider", "named"), ("vendor_options", "provider_options", {"a": 1})]
)
def test_a_tool_refuses_both_names_of_one_option(tool_cls: Any, new: str, old: str, value: Any) -> None:
    with pytest.raises(TypeError, match=f"pass {new}= or {old}=, not both"):
        tool_cls(**{new: value, old: value})


def test_the_toolkit_sends_both_tools_to_the_vendor_named() -> None:
    search, extract = web_router_tools(WebRouter(), vendor="named", vendor_options={"category": "news"})
    assert isinstance(search, WebRouterSearch) and isinstance(extract, WebRouterExtract)
    assert (search.provider, extract.provider) == ("named", "named")
    assert (search.provider_options, extract.provider_options) == ({"category": "news"}, None)


def test_the_toolkit_refuses_both_names_of_its_backend() -> None:
    with pytest.raises(TypeError, match="pass vendor= or provider=, not both"):
        web_router_tools(WebRouter(), provider="named", vendor="named")


@pytest.mark.parametrize("tool_cls", TOOLS)
def test_one_vendor_name_leaves_the_other_options_class_default(tool_cls: Any) -> None:
    class OwnBackend(tool_cls):
        provider: str | None = "named"

    class OwnOptions(tool_cls):
        provider_options: dict[str, Any] | None = Field(default={"category": "news"})

    assert OwnBackend(vendor_options={"a": 1}).provider == "named"
    assert OwnOptions(vendor="named").provider_options == {"category": "news"}


@pytest.mark.parametrize("tool_cls", TOOLS)
def test_a_tool_reads_and_assigns_one_option_under_either_name(tool_cls: Any) -> None:
    tool = tool_cls(vendor="named", vendor_options={"a": 1})
    assert (tool.vendor, tool.vendor_options) == ("named", {"a": 1})

    tool.vendor, tool.vendor_options = "other", {"b": 2}
    assert (tool.provider, tool.provider_options) == ("other", {"b": 2})

    tool.provider, tool.provider_options = "named", None
    assert (tool.vendor, tool.vendor_options) == ("named", None)
    copied = tool.model_copy(update={"provider": "other"})
    assert copied.vendor == "other"
    assert not {"vendor", "vendor_options"} & tool.model_dump().keys()


@pytest.mark.parametrize("tool_cls", TOOLS)
def test_a_class_default_under_a_vendor_name_is_used(tool_cls: Any) -> None:
    class Own(tool_cls):
        vendor: str | None = "named"
        vendor_options: dict[str, Any] | None = Field(default={"a": 1})

    class Inherited(Own):
        timeout: float | None = 5

    class Overridden(Own):
        provider: str | None = "other"

    for tool in (Own(), Inherited()):
        assert (tool.provider, tool.vendor) == ("named", "named")
        assert tool.provider_options == tool.vendor_options == {"a": 1}
    assert Overridden().vendor == "other"
    assert Own(provider="other").vendor == "other"
    assert Own(vendor="other").provider == "other"


@pytest.mark.parametrize("tool_cls", TOOLS)
def test_a_call_goes_to_the_vendor_assigned(tool_cls: Any) -> None:
    tool = tool_cls(router=WebRouter(), provider="unregistered")
    tool.vendor = "named"

    message = tool.invoke({"type": "tool_call", "name": tool.name, "args": CALLS[tool_cls], "id": "1"})

    assert message.artifact.provider == "named"


@pytest.mark.parametrize("tool_cls", TOOLS)
async def test_an_async_call_goes_to_the_vendor_assigned(tool_cls: Any) -> None:
    tool = tool_cls(async_router=AsyncWebRouter(), provider="unregistered")
    tool.vendor = "named"

    message = await tool.ainvoke({"type": "tool_call", "name": tool.name, "args": CALLS[tool_cls], "id": "1"})

    assert message.artifact.provider == "named"
