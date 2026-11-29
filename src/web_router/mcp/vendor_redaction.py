"""Redaction for data API responses, including files issued to the caller by a completed job."""

from __future__ import annotations

from typing import Any

from web_router.constants_mcp_redact import MCP_VENDOR_JOB_DOWNLOAD_ENDPOINT, MCP_VENDOR_JOB_DOWNLOAD_URL_PREFIX
from web_router.mcp.redaction import redact, redact_download_file
from web_router.vendors.types import VendorResponse


def redact_vendor_data(response: VendorResponse) -> tuple[Any, int]:
    """Keep the completed job's result files usable in both the tool answer and its raw handle."""
    data = response.data
    if (
        response.endpoint != MCP_VENDOR_JOB_DOWNLOAD_ENDPOINT
        or not response.url.startswith(MCP_VENDOR_JOB_DOWNLOAD_URL_PREFIX)
        or not 200 <= response.status_code < 300
        or not isinstance(data, dict)
    ):
        return redact(data)
    results = data.get("results")
    if data.get("status") != "completed" or not isinstance(results, dict) or not isinstance(results.get("files"), list):
        return redact(data)

    cleaned, count = redact({**data, "results": {**results, "files": []}})
    for item in results["files"]:
        file, redactions = redact_download_file(item)
        cleaned["results"]["files"].append(file)
        count += redactions
    return cleaned, count
