"""Credential query parameters and download links in MCP tool output."""

from __future__ import annotations

import pytest

from web_router.constants import MCP_REDACTED
from web_router.mcp.messages import error_text
from web_router.mcp.shaping import redact, shape_browse
from web_router.types import BrowseResponse


@pytest.mark.parametrize(
    "param",
    ["refresh_token", "id_token", "client_secret", "secret", "password", "passwd", "private_key", "access_key"],
)
def test_a_named_credential_in_a_query_is_redacted(param: str) -> None:
    assert redact(f"went to https://example.com/cb?{param}=s&x=1") == (f"went to {MCP_REDACTED}", 1)


@pytest.mark.parametrize("param", ["pageToken", "csrf_token", "monkey"])
def test_a_query_parameter_that_only_ends_like_a_credential_is_kept(param: str) -> None:
    text = f"next page: https://example.com/list?{param}=abc"

    assert redact(text) == (text, 0)


@pytest.mark.parametrize(
    "url",
    [
        "https://bucket.s3.amazonaws.com/jobs/b1/part-0.jsonl.gz"
        "?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires=900&X-Amz-Signature=abc123",
        "https://bucket.s3.amazonaws.com/jobs/b1/part-0.jsonl.gz?X-Amz-Security-Token=example&X-Amz-Signature=abc123",
        "https://storage.googleapis.com/bucket/jobs/b1/part-0.jsonl.gz?X-Goog-Signature=abc123",
    ],
)
def test_signed_urls_are_redacted_in_browse_results_and_tool_errors(url: str) -> None:
    result = {"status": "completed", "results": {"files": [url]}}
    browse = BrowseResponse(provider="fake", task="read", answer="done", structured=result)

    assert shape_browse(browse, "browse-1", budget=8000)["structured"]["results"]["files"] == [MCP_REDACTED]
    assert redact(result)[1] == 1
    error = error_text(ValueError(f"failed to read {url}"))
    assert MCP_REDACTED in error
    assert url not in error
