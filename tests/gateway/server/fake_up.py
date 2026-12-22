"""``webrouter-gateway up`` in a process of its own, with the fake vendor serving ``vendor-a`` and ``vendor-b``.

``python -m tests.gateway.server.fake_up [up arguments]``. A search for :data:`SLOW` takes :data:`SLOW_SECONDS`, so
a test can stop the Gateway while it runs; :data:`GRACE_VARIABLE`, when set, shortens how long a stop waits for it, so
the call is cut off. An extract of :data:`FAILED_URL` fails with :data:`BACKEND_TEXT`, and ``docs.example`` resolves to
a public address. The vendor's keys come from the environment variables gateway.yaml names.
"""

from __future__ import annotations

import os
import socket
from typing import Any

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider.ledger import Call
from tests.fixtures.fake_provider.providers import FakeExtract
from tests.fixtures.fake_provider.vendor import Accept
from tests.gateway.api.conftest import PUBLIC_IP
from tests.gateway.isolation.accounts import CHAIN
from web_router import ExtractFailure, ExtractResponse
from web_router.types import ExtractRequest
from web_router_gateway.cli import main
from web_router_gateway.server import up

SLOW, SLOW_SECONDS = "slow", 2.0
FAILED_URL, BACKEND_TEXT = "https://docs.example/failed", "backend-text-up-5d1a"
GRACE_VARIABLE = "GW_TEST_GRACE_SECONDS"
KEYS = {name: f"test-up-{name}" for name in CHAIN}
"""The made-up key each backend holds, by the variable gateway.yaml reads it from."""


class _SlowVendor(FakeVendor):
    async def aserve(
        self, provider: str, method: str, api_key: str | None, subject: str, accept: Accept = None
    ) -> Call:
        if subject == SLOW:
            self.script(provider, method, Step.ok(delay_s=SLOW_SECONDS))
        return await super().aserve(provider, method, api_key, subject, accept)


_extract, _resolve = FakeExtract._aextract, socket.getaddrinfo


async def _failing(self: FakeExtract, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
    if urls != [FAILED_URL]:  # the library sends each URL on its own
        return await _extract(self, request, urls)
    failure = ExtractFailure(url=FAILED_URL, error=BACKEND_TEXT, kind="upstream")
    return ExtractResponse(provider=self.name, failures=[failure], raw=[{"url": FAILED_URL, "error": BACKEND_TEXT}])


def _public(host: str, port: Any, *args: Any, **kwargs: Any) -> Any:
    if host == "docs.example":
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, port or 0))]
    return _resolve(host, port, *args, **kwargs)


if __name__ == "__main__":
    FakeExtract._aextract = _failing  # type: ignore[method-assign]
    socket.getaddrinfo = _public  # type: ignore[assignment]
    if GRACE_VARIABLE in os.environ:
        up.GRACEFUL_SHUTDOWN_SECONDS = float(os.environ[GRACE_VARIABLE])  # type: ignore[assignment]
    vendor = _SlowVendor({key: "up" for key in KEYS.values()})
    with vendor.installed(*CHAIN):
        raise SystemExit(main())
