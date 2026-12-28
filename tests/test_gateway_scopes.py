"""What would run here, or hold a call back here, is refused in Gateway mode and not silently ignored."""

from __future__ import annotations

from contextlib import AbstractContextManager
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from tests.providers import local_browser_helpers
from web_router import AsyncWebRouter, Budget, SharedBudget, WebRouter
from web_router.exceptions import ConfigurationError
from web_router.providers.exa import ExaProvider
from web_router.routing import attempt_hooks

GATEWAY = {"gateway_url": "http://127.0.0.1:1", "api_key": "wr-gateway-key-0123456789"}
launch = local_browser_helpers.launch


@pytest.mark.parametrize(
    ("scope", "named"),
    [
        (SharedBudget(Budget(max_cost_usd=1)), "SharedBudget"),
        (attempt_hooks(admit=lambda attempt: True), "attempt_hooks"),
    ],
)
def test_a_block_that_limits_direct_calls_is_refused_but_for_a_local_browser(
    scope: AbstractContextManager[Any], named: str, launch: Any
) -> None:
    with WebRouter(**GATEWAY) as router, scope:
        with pytest.raises(ConfigurationError, match=named):
            router.search("q")
        assert router.open_browser("local").cdp_url.startswith("ws://127.0.0.1:")


@pytest.mark.parametrize("router", [WebRouter, AsyncWebRouter])
def test_the_environments_cache_is_not_opened(router: type, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEB_ROUTER_CACHE", str(tmp_path))  # a folder, which cannot be opened as a cache
    with pytest.raises(ConfigurationError, match="WEB_ROUTER_CACHE"):
        router()
    router(**GATEWAY)


def test_a_provider_object_is_refused_at_construction() -> None:
    with pytest.raises(ConfigurationError, match="a backend object"):
        WebRouter(ExaProvider(api_key="k"), **GATEWAY)


@pytest.mark.parametrize("fails", ["_transport", "_browsers"])
@pytest.mark.parametrize("router", [WebRouter, AsyncWebRouter])
async def test_closing_reaches_the_browsers_and_the_connections_when_one_fails(
    router: type, fails: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    gateway, closed = router(**GATEWAY), []

    def closes(name: str) -> None:
        closed.append(name)
        if name == fails:
            raise RuntimeError(name)

    async def acloses(name: str) -> None:
        closes(name)

    for name in ("_transport", "_browsers"):
        close, step = ("close", closes) if router is WebRouter else ("aclose", acloses)
        monkeypatch.setattr(getattr(gateway, name), close, partial(step, name))
    with pytest.raises(RuntimeError, match=fails):
        gateway.close() if router is WebRouter else await gateway.aclose()
    assert closed == ["_browsers", "_transport"]
