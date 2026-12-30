"""What each extract backend really answers with, trimmed to what is mapped: the stubs the contract tests feed them.

Kept apart from ``tests/test_extract_contract.py``, which is at its shape baseline, so a new backend's stub has
somewhere to go.
"""

from __future__ import annotations

from typing import Any


def body(url: str) -> str:
    return f"body of {url}"


STUB_PAYLOADS: dict[str, Any] = {
    "nimble": lambda urls: {"url": urls[0], "status": "success", "data": {"markdown": body(urls[0])}},
    "tavily": lambda urls: {"results": [{"url": url, "raw_content": body(url)} for url in urls]},
    "exa": lambda urls: {"results": [{"id": url, "url": url, "text": body(url)} for url in urls]},
    "firecrawl": lambda urls: {
        "success": True,
        "data": {"markdown": body(urls[0]), "metadata": {"sourceURL": urls[0]}},
    },
    "oxylabs": lambda urls: {
        # Asked for markdown -- the default now -- Oxylabs adds a markdown result beside the raw HTML.
        "results": [
            {"url": urls[0], "content": "<html>", "type": "raw"},
            {"url": urls[0], "content": body(urls[0]), "type": "markdown"},
        ],
    },
    "brightdata": lambda urls: {"status_code": 200, "body": body(urls[0])},
    "jina": lambda urls: {"data": {"url": urls[0], "content": body(urls[0])}},
    "linkup": lambda urls: {"markdown": body(urls[0]), "favicon": "https://favicons.linkup.so?domain=example.com"},
    "webiq": lambda urls: {"url": urls[0], "title": "", "content": body(urls[0]), "traceId": "t"},
    "keenable": lambda urls: {"url": urls[0], "title": "", "content": body(urls[0]), "description": ""},
    "deepseek": lambda urls: {"title": "", "content": body(urls[0])},
    "browserbase": lambda urls: {"statusCode": 200, "content": body(urls[0]), "contentType": "text/html"},
    "specstream": lambda urls: {"data": {"results": [{"url": u, "status": "ok", "text": body(u)} for u in urls]}},
    "apify": lambda urls: {"url": urls[0], "fetch": {"httpStatusCode": 200}, "markdown": body(urls[0])},
    "diffbot": lambda urls: {"objects": [{"pageUrl": urls[0], "type": "other", "content": body(urls[0])}]},
    "anchor": lambda urls: {"content": body(urls[0]), "content_type": "text/html"},
}
"""The shape each backend really answers with, trimmed to what is mapped.

Keyed by provider so a new backend has to be added here to pass the multi-URL guarantees in
``tests/test_extract_contract.py`` -- which is the point: they are the ones a single-URL test cannot check.
"""
