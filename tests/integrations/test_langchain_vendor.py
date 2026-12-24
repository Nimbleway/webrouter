"""The LangChain tools take the vendor names, ``vendor`` and ``vendor_options``, beside the provider ones."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

pytest.importorskip("langchain_core")

from pydantic import Field

from tests.conftest import FakeExtractProvider, FakeProvider
from web_router import WebRouter
from web_router.integrations.langchain import WebRouterAnswer, WebRouterExtract, WebRouterSearch, web_router_tools
from web_router.registry import (
    register_extract_provider,
    register_provider,
    unregister_extract_provider,
    unregister_provider,
)

TOOLS = [WebRouterSearch, WebRouterExtract, WebRouterAnswer]


class Named(FakeProvider):
    name = "named"


class NamedExtract(FakeExtractProvider):
    name = "named"


@pytest.fixture(autouse=True)
def providers() -> Iterator[None]:
    register_provider("named", Named)
    register_extract_provider("named", NamedExtract)
    yield
    unregister_provider("named")
    unregister_extract_provider("named")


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
