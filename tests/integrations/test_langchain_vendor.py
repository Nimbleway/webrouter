"""The LangChain tools take the vendor names, ``vendor`` and ``vendor_options``, beside the provider ones."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

pytest.importorskip("langchain_core")

from langchain_core.runnables import ConfigurableField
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
@pytest.mark.parametrize(
    ("name", "annotation", "value"),
    [
        ("vendor", None, "named"),
        ("vendor", str | None, "named"),
        ("vendor_options", None, {"a": 1}),
        ("vendor_options", dict[str, Any] | None, Field(default={"a": 1})),
    ],
)
def test_a_class_default_under_a_vendor_name_is_refused(tool_cls: Any, name: str, annotation: Any, value: Any) -> None:
    body: dict[str, Any] = {"__module__": __name__, name: value}
    if annotation is not None:
        body["__annotations__"] = {name: annotation}

    with pytest.raises(TypeError, match="set provider or provider_options there"):
        type(tool_cls)("Own", (tool_cls,), body)


@pytest.mark.parametrize("tool_cls", TOOLS)
def test_a_copy_is_updated_under_either_name(tool_cls: Any) -> None:
    tool = tool_cls(provider="named", provider_options={"a": 1})

    copied = tool.model_copy(update={"vendor": "other", "vendor_options": {"b": 2}})

    assert (copied.provider, copied.provider_options) == ("other", {"b": 2})
    assert (tool.provider, tool.provider_options) == ("named", {"a": 1})
    assert tool.model_copy(update={"vendor": None}).provider is None


@pytest.mark.parametrize("tool_cls", TOOLS)
def test_a_copy_refuses_both_names_of_one_option(tool_cls: Any) -> None:
    with pytest.raises(TypeError, match="pass vendor= or provider=, not both"):
        tool_cls().model_copy(update={"vendor": "named", "provider": "other"})


@pytest.mark.parametrize("tool_cls", TOOLS)
def test_a_configurable_provider_applies_to_a_tool_built_with_vendor(tool_cls: Any) -> None:
    tool = tool_cls(router=WebRouter(), vendor="unregistered")
    configurable = tool.configurable_fields(provider=ConfigurableField(id="backend"))

    message = configurable.with_config(configurable={"backend": "named"}).invoke(
        {"type": "tool_call", "name": tool.name, "args": CALLS[tool_cls], "id": "1"}
    )

    assert message.artifact.provider == "named"


@pytest.mark.parametrize("tool_cls", TOOLS)
def test_no_vendor_name_is_a_field_of_a_tool(tool_cls: Any) -> None:
    assert not {"vendor", "vendor_options"} & tool_cls.model_fields.keys()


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
