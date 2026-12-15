"""A policy's refusal as the model reads it: the policy's reason, its kind, and no retry; no service named."""

from __future__ import annotations

from typing import Any

import pytest

from web_router import PolicyError, PolicyUnavailableError, WebRouter
from web_router.integrations._messages import KIND_REASONS
from web_router.integrations.anthropic import WebRouterTools
from web_router.integrations.errors import short_error


@pytest.mark.parametrize(
    ("name", "tool_input"),
    [("web_router_search", {"query": "q"}), ("web_router_extract", {"urls": ["https://a.example"]})],
)
def test_a_policy_block_reaches_the_model_with_its_reason(
    monkeypatch: pytest.MonkeyPatch, name: str, tool_input: Any
) -> None:
    def blocked(*args: Any, **options: Any) -> Any:
        raise PolicyError("health data")

    router = WebRouter()
    for method in ("search", "extract"):
        monkeypatch.setattr(router, method, blocked)
    result = WebRouterTools(router, provider="fake").call(name, tool_input)
    assert result.is_error and isinstance(result.error, PolicyError)
    assert (
        "failed: blocked by your organization's policy: health data (kind=policy, retryable=false)." in result.content
    )


def test_a_multiline_reason_stays_on_one_line_with_the_no_retry_advice() -> None:
    text = short_error(PolicyError("health data\nin the query"))
    assert "\n" not in text and text.endswith("health data in the query (kind=policy, retryable=false).")


def test_no_answer_from_the_policy_service_is_a_tool_error_that_says_so() -> None:
    router = WebRouter()

    def silent(*args: Any, **options: Any) -> Any:
        raise PolicyUnavailableError("timed out")

    router.search = silent  # type: ignore[method-assign]
    result = WebRouterTools(router, provider="fake").call("web_router_search", {"query": "q"})
    assert result.is_error and "Refused: the policy service did not answer (timed out)" in result.content


def test_the_policy_kind_names_no_service() -> None:
    assert KIND_REASONS["policy"] == "blocked by your organization's policy"
