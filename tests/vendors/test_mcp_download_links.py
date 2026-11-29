"""The completed bulk job exposes its result files in the answer and its raw handle."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.vendors.conftest import Recorder
from tests.vendors.test_mcp_answers import _tools
from web_router.constants import MCP_REDACTED
from web_router.constants_vendors_mcp import MCP_TOOL_CALL_VENDOR
from web_router.mcp.shaping_vendors import shape_vendor_response
from web_router.vendors.types import VendorResponse

_JOB = {"endpoint": "voygr.jobs.get", "params": {"batch_id": "b1"}}
_S3 = (
    "https://bucket.s3.amazonaws.com/jobs/b1/part-0.jsonl.gz"
    "?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires=900&X-Amz-Signature=abc123"
)
_GCS = "https://storage.googleapis.com/bucket/jobs/b1/part-1.jsonl.gz?X-Goog-Signature=abc123"


@pytest.mark.parametrize(
    ("arguments", "status", "files_expected"),
    [
        (_JOB, "completed", True),
        (_JOB, "running", False),
        ({"vendor": "voygr", "method": "GET", "path": "/v1/jobs/b1"}, "completed", False),
        ({"endpoint": "datadog.monitors.list"}, "completed", False),
    ],
)
async def test_only_a_completed_catalog_jobs_files_carry_signed_download_links(
    arguments: dict[str, Any], status: str, files_expected: bool
) -> None:
    data = {
        "status": status,
        "results": {
            "files": [
                _S3,
                _GCS,
                _S3 + "&X-Amz-Security-Token=example",
                _S3 + "&password=example",
                {"echo": _GCS},
                f"debug output: {_S3}",
                "https://example.com/download?X-Amz-Signature=abc123",
                "https://bucket.s3.amazonaws.com/file?X-Amz-Security-Token=example",
            ],
            "echo": _S3,
        },
        "debug_info": _GCS,
    }
    recorder = Recorder(lambda _: httpx.Response(200, json=data, headers={"x-result": _S3}))
    credentials = {"voygr": {"api_key": "test-voygr-key"}, "datadog": {"api_key": "test-api", "app_key": "test-app"}}
    tools = await _tools(recorder, credentials)
    try:
        shown = await tools.call(MCP_TOOL_CALL_VENDOR, arguments)
        record = (await tools.call("fetch_raw", {"handle": shown["handle"]}))["raw"]
    finally:
        await tools.aclose()

    downloads = [_S3, _GCS, _S3 + "&X-Amz-Security-Token=example"] if files_expected else [MCP_REDACTED] * 3
    expected_files = [
        *downloads,
        MCP_REDACTED,
        {"echo": MCP_REDACTED},
        f"debug output: {MCP_REDACTED}",
        MCP_REDACTED,
        MCP_REDACTED,
    ]
    assert (
        shown["data"]
        == record["data"]
        == {
            "status": status,
            "results": {"files": expected_files, "echo": MCP_REDACTED},
            "debug_info": MCP_REDACTED,
        }
    )
    assert record["headers"]["x-result"] == MCP_REDACTED


def test_a_completed_job_with_only_result_files_needs_no_redaction_note() -> None:
    data = {"status": "completed", "results": {"files": [_S3, _GCS]}}
    response = VendorResponse(
        vendor="voygr",
        endpoint="voygr.jobs.get",
        method="GET",
        url="https://api.voygr.tech/v1/jobs/b1",
        status_code=200,
        data=data,
    )

    shown = shape_vendor_response(response, "h1", budget=8000)

    assert shown["data"] == data
    assert "note" not in shown
