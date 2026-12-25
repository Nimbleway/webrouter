"""A Gateway with a certificate of a private authority, over real TLS: refused until the environment names it."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

from web_router import AsyncWebRouter, GatewayError, WebRouter

pytest.importorskip("cryptography")
from tests.tls_helpers import tls_server


class _Gateway(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        body = json.dumps({"provider": "exa", "query": "q", "results": []}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


async def test_the_environment_names_a_private_authority_but_no_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:1")  # nothing listens there: a client that read it would fail
    monkeypatch.setenv("NO_PROXY", "")
    with tls_server(tmp_path, "localhost", _Gateway) as (port, ca):
        url = f"https://localhost:{port}"
        with (
            WebRouter(gateway_url=url, api_key="k") as router,
            pytest.raises(GatewayError, match=r"nothing was sent.*set SSL_CERT_FILE"),
        ):
            router.search("q")
        async with AsyncWebRouter(gateway_url=url, api_key="k") as arouter:
            with pytest.raises(GatewayError, match="nothing was sent"):
                await arouter.search("q")
        monkeypatch.setenv("SSL_CERT_FILE", str(ca))
        with WebRouter(gateway_url=url, api_key="k") as router:
            assert router.search("q").provider == "exa"
        async with AsyncWebRouter(gateway_url=url, api_key="k") as arouter:
            assert (await arouter.search("q")).provider == "exa"
