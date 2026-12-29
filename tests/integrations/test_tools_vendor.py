"""The Claude and OpenAI tools (one shared builder) take each backend by its vendor name."""

from __future__ import annotations

import pytest

from web_router import WebRouter
from web_router.integrations.openai import WebRouterTools

pytestmark = pytest.mark.usefixtures("fake_provider", "fake_extract_provider", "fake_answer_provider", "named_backends")

CALLS = {
    "provider": ("web_router_search", {"query": "q"}),
    "extract_provider": ("web_router_extract", {"urls": ["https://example.com"]}),
    "answer_provider": ("web_router_answer", {"query": "q"}),
}
"""Each provider name, and a call to the tool it picks the backend of."""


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
