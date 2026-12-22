"""``webrouter-gateway up`` in a process of its own, with the fake vendor serving ``vendor-a`` and ``vendor-b``.

``python -m tests.gateway.server.fake_up [up arguments]``. A search for :data:`SLOW` takes :data:`SLOW_SECONDS`, so
a test can stop the Gateway while it runs; :data:`GRACE_VARIABLE`, when set, shortens how long a stop waits for it, so
the call is cut off. The vendor's keys come from the environment variables gateway.yaml names.
"""

from __future__ import annotations

import os

from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider.ledger import Call
from tests.fixtures.fake_provider.vendor import Accept
from tests.gateway.isolation.accounts import CHAIN
from web_router_gateway.cli import main
from web_router_gateway.server import up

SLOW, SLOW_SECONDS = "slow", 2.0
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


if __name__ == "__main__":
    if GRACE_VARIABLE in os.environ:
        up.GRACEFUL_SHUTDOWN_SECONDS = float(os.environ[GRACE_VARIABLE])  # type: ignore[assignment]
    vendor = _SlowVendor({key: "up" for key in KEYS.values()})
    with vendor.installed(*CHAIN):
        raise SystemExit(main())
